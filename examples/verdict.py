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


def evaluate(config, now, read=query):
    start = config["restart"]
    recycle = config["next_recycle"]
    if type(start) is not int or (recycle is not None and type(recycle) is not int):
        raise ValueError("event times must be integer seconds")
    end = min(start + 3600, recycle - 1 if recycle is not None else start + 3600)
    duration = end - start - 600
    if duration <= 0 or now < end:
        raise ValueError("empty or unfinished window")
    span = f"[{duration}s]"

    def vector(expr):
        return read(config["url"], expr, end)

    def scalar(expr):
        row, = vector(expr)
        return number(row)

    process = config["process"]
    if (scalar(f"min_over_time({process}{span})") != start
            or scalar(f"max_over_time({process}{span})") != start):
        return 2, {"restart": start}
    version, = vector(config["version"])
    if not config["expected_revision"] or version["metric"]["revision"] != config["expected_revision"]:
        return 2, {"restart": start}
    bucket = config["buckets"]
    p95 = scalar(f"histogram_quantile(0.95,sum by (le) (increase({bucket}{span})))")
    count = scalar(f"sum(increase({config['count']}{span}))")
    slope = scalar(f"deriv({config['anonymous_bytes']}{span})") * 3600 / 2**20
    statuses = {}
    for row in vector(f"sum by (status) (increase({config['statuses']}{span}))"):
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
