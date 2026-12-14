#!/usr/bin/env python3
"""Evaluate a closed Prometheus window when a recycle or timer fires."""
import json
import hashlib
import math
import re
import sys
import time
from urllib.parse import urlencode
from urllib.request import urlopen


def query(url, expression, end):
    params = urlencode({"query": expression, "time": end})
    with urlopen(url.rstrip("/") + "/api/v1/query?" + params, timeout=15) as response:
        body = json.load(response)
    if (body["status"] != "success" or body.get("warnings")
            or body["data"]["resultType"] != "vector"):
        raise ValueError("incomplete query")
    return body["data"]["result"]


def number(row):
    n = float(row["value"][1])
    if not math.isfinite(n):
        raise ValueError("non-finite sample")
    return n


def episode_metrics(config):
    labels = config["client_matchers"]
    host = config["hostname"]
    if not isinstance(labels, str) or not labels.strip() or not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        raise ValueError("missing client scope or invalid host")
    client = "quipu_http_client_request_duration_seconds"
    server = "quipu_http_request_duration_seconds"
    return dict(process='process_start_time_seconds{job="quipu"}',
                buckets=client + "_bucket{" + labels + "}",
                count=client + "_count{" + labels + "}",
                server_buckets=server + '_bucket{endpoint="/episode"}',
                statuses=server + '_count{endpoint="/episode"}',
                anonymous_bytes='unit_memory_anon_bytes{hostname="' + host + '",unit="quipu.service"}')


def episode_pass(numbers, baseline):
    for key in ("5xx", "499"):
        value = baseline[key]
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("invalid error baseline")
    return (numbers["p95_seconds"] <= 7.79
            and numbers["anonymous_mib_per_hour"] <= numbers["slope_limit_mib_per_hour"]
            and numbers["status_408"] == 0
            and numbers["status_5xx"] <= baseline["5xx"]
            and numbers["status_499"] <= baseline["499"])


def evaluate(config, now, read=query):
    profile = config.get("profile", "generic")
    if profile not in ("generic", "episode"):
        raise ValueError("unknown verdict profile")
    episode = profile == "episode"
    metrics = episode_metrics(config) if episode else config
    start = config["restart"]
    recycle = config["next_recycle"]
    if type(start) is not int or (recycle is not None and type(recycle) is not int):
        raise ValueError("event times must be integer seconds")
    end = start + 3600
    if recycle is not None:
        end = min(end, recycle if episode else recycle - 1)
    duration = end - start - 600
    if duration <= 0 or now < end:
        raise ValueError("empty or unfinished window")
    span = f"[{duration}s]"

    def vector(expr):
        return read(config["url"], expr, end)

    def scalar(expr):
        row, = vector(expr)
        return number(row)

    process = metrics["process"]
    if (scalar(f"min_over_time({process}{span})") != start
            or scalar(f"max_over_time({process}{span})") != start):
        return 2, {"restart": start}
    if episode:
        # The live service may already be serving the successor at recycle.
        observed = config["version_at_restart"]
        revision = observed["git_sha"]
        if observed["restart"] != start or not re.fullmatch("[0-9a-f]{40}", revision):
            return 2, {"restart": start}
    else:
        version, = vector(config["version"])
        revision = version["metric"]["revision"]
    if not config["expected_revision"] or revision != config["expected_revision"]:
        return 2, {"restart": start}
    bucket = metrics["buckets"]
    p95 = scalar(f"histogram_quantile(0.95,sum by (le) (increase({bucket}{span})))")
    count = scalar(f"sum(increase({metrics['count']}{span}))")
    slope = scalar(f"deriv({metrics['anonymous_bytes']}{span})") * 3600 / 2**20
    statuses = {}
    for row in vector(f"sum by (status) (increase({metrics['statuses']}{span}))"):
        status = row["metric"]["status"]
        if not re.fullmatch("[1-5][0-9][0-9]", status) or status in statuses:
            raise ValueError("invalid status mix")
        statuses[status] = number(row)
    if count <= 0 or p95 < 0 or not statuses or min(statuses.values()) < 0 or not sum(statuses.values()):
        raise ValueError("insufficient traffic")
    rate = count * 60 / duration
    numbers = dict(restart=start, end=end, seconds=duration, p95_seconds=p95,
                   requests_per_minute=rate, anonymous_mib_per_hour=slope,
                   **{"status_" + k: v for k, v in statuses.items()})
    numbers.setdefault("status_408", 0)
    if episode:
        server = metrics["server_buckets"]
        server_p95 = scalar(f"histogram_quantile(0.95,sum by (le) (increase({server}{span})))")
        if server_p95 < 0:
            raise ValueError("invalid server latency")
        numbers.update(client_count=count, server_p95_seconds=server_p95,
                       status_499=statuses.get("499", 0),
                       status_5xx=sum(v for k, v in statuses.items() if k.startswith("5")))
        baseline = config["baseline"]
        previous = baseline["restart"]
        delta = baseline["max_slope_increase_mib_per_hour"]
        if (type(previous) is not int or previous <= 0 or previous + 600 + duration >= start
                or type(delta) not in (int, float) or not math.isfinite(delta) or delta < 0):
            raise ValueError("invalid baseline restart or slope allowance")
        previous_end = previous + 600 + duration

        def historical(expr):
            row, = read(config["url"], expr, previous_end)
            return number(row)

        if (historical(f"min_over_time({process}{span})") != previous
                or historical(f"max_over_time({process}{span})") != previous):
            raise ValueError("baseline window crossed a restart")
        prior = historical(f"deriv({metrics['anonymous_bytes']}{span})") * 3600 / 2**20
        numbers.update(baseline_restart=previous, baseline_end=previous_end,
                       baseline_mib_per_hour=prior, slope_limit_mib_per_hour=prior + delta)
        return int(not episode_pass(numbers, config["baseline"])), numbers
    limits = config["limits"]
    passed = (p95 <= limits["max_p95_seconds"]
              and limits["min_rate"] <= rate <= limits["max_rate"]
              and slope <= limits["max_mib_per_hour"]
              and numbers["status_408"] <= limits["max_408"])
    return int(not passed), numbers


if __name__ == "__main__":
    try:
        with open(sys.argv[1], "rb") as handle:
            raw = handle.read()
        if hashlib.sha256(raw).hexdigest() != sys.argv[2]:
            print("{}")
            sys.exit(2)
        status, result = evaluate(json.loads(raw), time.time())
        print(json.dumps(result, allow_nan=False))
    except (OSError, LookupError, TypeError, ValueError, ArithmeticError):
        print("{}")
        sys.exit(3)
    sys.exit(status)
