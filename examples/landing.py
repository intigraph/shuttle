#!/usr/bin/env python3
"""Build reviewed tick specs and run one serial landing operation."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

STEPS = {"verify_first": 0, "submit_second": 1, "verify_second": 1, "submit_third": 2}


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def specs(path):
    """Generate once at review time. Events select a spec, never its contents."""
    script = Path(__file__).resolve()
    path = path.resolve(strict=True)
    raw = path.read_bytes()
    run = json.loads(raw)["run"]
    return {step: dict(run=run, step=step, command=step, visit=1,
                       argv=[str(script), str(path), hashlib.sha256(raw).hexdigest(), step],
                       executable_sha256=digest(script), timeout_seconds=90)
            for step in STEPS}


def operate(config, step):
    bridge = Path(config["bridge"])
    if not bridge.is_absolute() or digest(bridge) != config["bridge_sha256"]:
        return 2
    changes = config["changes"]
    repo = config["repository"]
    if (not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or len(changes) != 3
            or any(type(c["number"]) is not int or c["number"] <= 0
                   or not re.fullmatch("[a-f0-9]{40}", c["head"]) for c in changes)
            or len({c["number"] for c in changes}) != 3):
        return 2
    change = changes[STEPS[step]]
    verify = step.startswith("verify_")
    action = "observe" if verify else "enqueue"
    result = subprocess.run([bridge, action, repo, str(change["number"]), change["head"]],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    if result.returncode:
        return 3
    receipt = json.loads(result.stdout)
    if (receipt["repository"] != repo or type(receipt["number"]) is not int
            or receipt["number"] != change["number"] or receipt["head"] != change["head"]):
        return 2
    state = receipt["state"]
    if state == "refused":
        return 2
    if not verify:
        return 0 if state == "queued" else 3
    if state == "failed":
        return 1
    if state in ("queued", "pending", "deploying"):
        return 75
    if state != "deployed":
        return 3
    merged = receipt["merge_sha"]
    if not re.fullmatch("[a-f0-9]{40}", merged) or receipt["git_sha"] != merged:
        return 2
    return 0 if receipt["checks"] == "success" else 3


def main(path, expected, step):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        return 2
    return operate(json.loads(raw), step)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--specs":
        print(json.dumps(specs(Path(sys.argv[2])), indent=2))
    else:
        try:
            status = main(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
        except (OSError, LookupError, TypeError, ValueError, subprocess.SubprocessError):
            status = 3
        print("{}")
        sys.exit(status)
