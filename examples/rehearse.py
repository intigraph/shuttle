#!/usr/bin/env python3
"""Run a pinned disposable lab bundle inside a restricted transient service."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


def check_host(config, lab, numbers):
    group, = Path("/proc/self/cgroup").read_text().splitlines()
    root = Path("/sys/fs/cgroup") / group.removeprefix("0::/").lstrip("/")
    numbers.update(memory=int((root / "memory.max").read_text()),
                   swap=int((root / "memory.swap.max").read_text()),
                   free=shutil.disk_usage(lab).free, load5=os.getloadavg()[1])
    if (numbers["memory"] != 16 * 2**30 or numbers["swap"] != 0
            or numbers["free"] < config["min_free_bytes"] or numbers["load5"] >= 16):
        return False
    try:
        os.kill(config["old_pid"], 0)
    except ProcessLookupError:
        pass
    else:
        return False
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if (proc / "comm").read_text().strip() in {"cargo", "rustc", "quipu-server"}:
                return False
        except FileNotFoundError:
            continue
    return True


def gate(config, numbers):
    lab = Path(config["lab"])
    old = Path(config["old_lab"]).resolve(strict=True)
    if (not lab.is_absolute() or lab.resolve(strict=True) != lab
            or lab.parent != Path(config["parent"]) or not lab.name.startswith(config["prefix"])
            or not config["prefix"] or lab.is_relative_to(old) or old.is_relative_to(lab)
            or config["min_free_bytes"] <= 0 or config["old_pid"] <= 0):
        return False
    for attempt in range(13):
        numbers.update(load5=os.getloadavg()[1], retries=attempt)
        if numbers["load5"] < 16:
            break
        if attempt == 12:
            return False
        time.sleep(600)
    manifest = config["files"]
    if len(manifest) != 19:
        return False
    for name, expected in config.get("helpers", {}).items():
        path = Path(name)
        if (not path.is_absolute() or path.resolve(strict=True) != path
                or path.is_relative_to(lab) or path.is_relative_to(old) or not path.is_file()):
            return False
        with path.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                return False
    for name, expected in manifest.items():
        path = lab / name
        if (Path(name).is_absolute() or not path.is_relative_to(lab) or path.resolve(strict=True) != path
                or not path.is_file() or path.stat().st_nlink != 1):
            return False
        with path.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                return False
    actual = {str(p.relative_to(lab)) for p in lab.rglob("*") if p.is_symlink() or not p.is_dir()}
    return actual == set(manifest) and check_host(config, lab, numbers)


def run(config, numbers):
    lab = Path(config["lab"])
    phases = ("holds", "restore", "prepare", "matrix", "before", "after", "rollback", "judge")
    commands = config["steps"]
    allowed = set(config["files"]) | set(config.get("helpers", {}))
    for phase in phases:
        argv = commands[phase]
        if (not isinstance(argv, list) or not argv or argv[0] not in allowed
                or not all(isinstance(a, str) and "\0" not in a for a in argv)):
            return 2
    if not gate(config, numbers):
        return 2
    # Keep this marker across process failures and across new workflow runs.
    (lab / ".restore-claimed").mkdir()
    for index, phase in enumerate(phases):
        numbers["phase"] = index
        exe, *args = commands[phase]
        start = time.monotonic()
        with (lab / (".log-" + phase)).open("xb") as log:
            status = subprocess.run([lab / exe, *args], cwd=lab, stdout=log,
                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL).returncode
        numbers[phase + "_seconds"] = time.monotonic() - start
        if status:
            if phase == "holds":
                return 2
            return 1 if phase == "judge" and status == 1 else 3
    return 0


if __name__ == "__main__":
    result = {}
    try:
        with open(sys.argv[1], "rb") as handle:
            raw = handle.read()
        if hashlib.sha256(raw).hexdigest() != sys.argv[2]:
            print("{}")
            sys.exit(2)
        status = run(json.loads(raw), result)
    except (OSError, LookupError, TypeError, ValueError, ArithmeticError):
        status = 3 if "phase" in result else 2
    print(json.dumps(result))
    sys.exit(status)
