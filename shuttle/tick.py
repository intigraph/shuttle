"""Execute one reviewed command per run, step and visit on a single host."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile

from . import definition_record, model, signing, state


def register(sub):
    parser = sub.add_parser("tick", help="perform one due code step")
    parser.add_argument("run")
    parser.add_argument("--agent", required=True)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--sha256", required=True, help="reviewed command spec hash")
    parser.set_defaults(fn=execute)


def _spec(args, edge, visit):
    raw = args.spec.read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.sha256:
        raise ValueError("command spec hash mismatch")
    spec = definition_record.decode(raw.decode())
    binding = dict(run=args.run, step=edge.step, visit=visit, command=edge.code["command"])
    if (set(spec) != {*binding, "argv", "executable_sha256", "timeout_seconds"}
            or type(spec["visit"]) is not int or any(spec[k] != v for k, v in binding.items())):
        raise ValueError("command spec does not match due run, step, visit and command")
    argv = spec["argv"]
    timeout = spec["timeout_seconds"]
    if (not isinstance(argv, list) or not argv
            or not all(isinstance(a, str) and "\0" not in a for a in argv)
            or not Path(argv[0]).is_absolute()
            or type(timeout) is not int or not 1 <= timeout <= 86400):
        raise ValueError("need absolute argv and timeout_seconds in 1..86400")
    return spec


def _numbers(data):
    if len(data) > 4096:
        raise ValueError("oversized result")
    numbers = definition_record.decode(data.decode())
    for key, value in numbers.items():
        if (not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,63}", key)
                or type(value) not in (int, float) or not math.isfinite(value)):
            raise ValueError("invalid measurement")
    return numbers


def perform(spec):
    """Only structured measurements leave the executor. Never log child output."""
    try:
        with open(spec["argv"][0], "rb") as binary:
            if hashlib.file_digest(binary, "sha256").hexdigest() != spec["executable_sha256"]:
                return {"outcome": "REFUSED", "reason": "executable mismatch"}
        with tempfile.TemporaryFile() as output:
            with subprocess.Popen(spec["argv"], stdin=subprocess.DEVNULL, stdout=output,
                                  stderr=subprocess.DEVNULL, start_new_session=True) as child:
                try:
                    status = child.wait(timeout=spec["timeout_seconds"])
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    return {"outcome": "INDETERMINATE", "reason": "timeout"}
            output.seek(0)
            numbers = _numbers(output.read(4097))
        return {"outcome": {0: "PASS", 1: "FAIL", 2: "REFUSED"}.get(status, "INDETERMINATE"),
                "exit": status, "numbers": numbers}
    except (ValueError, OSError, OverflowError):
        return {"outcome": "INDETERMINATE", "reason": "command or result error"}


def _snapshot(run_id):
    from .run_log import _index, _run_state
    defn, run, current = _run_state(*_index(), run_id)
    return defn, run, current, model.due_code(defn, run["events"])


def execute(args):
    from .run_log import _advance, now_iso
    try:
        with state.locked():
            before = _snapshot(args.run)
            defn, run, current, due = before
            if due is None:
                return 0
            edge, visit = due
            spec = _spec(args, edge, visit)
            signing.load_existing(args.agent)
            key = json.dumps([args.run, edge.step, current, visit]).encode()
            claim = state.state_dir() / "ticks" / hashlib.sha256(key).hexdigest()
            try:
                claim.mkdir(parents=True, mode=0o700)
            except FileExistsError:
                raise ValueError("visit already claimed or interrupted; inspect before recovery")
        # Other runs must remain available during a long command.
        result = perform(spec)
        evidence = dict(result, command=spec["command"], visit=visit, step=edge.step,
                        spec_sha256=args.sha256, executable_sha256=spec["executable_sha256"])
        # Only read-only gates may release an unconsumed visit for redelivery.
        if edge.code.get("gate") and result.get("exit") == 75:
            with state.locked():
                if before != _snapshot(args.run):
                    raise ValueError("run changed during gate check")
                claim.rmdir()
            print(json.dumps(dict(evidence, outcome="WAIT"), sort_keys=True))
            return 0
        (claim / "result.json").write_text(json.dumps(evidence))
        outcome = result["outcome"]
        step = edge.step if outcome == "PASS" else edge.code[outcome.lower()]
        with state.locked(), signing.existing_keys_only():
            if before != _snapshot(args.run):
                raise ValueError("run changed during command; refusing stale result")
            _advance(defn, run, args.run, current, step, args.agent, now_iso(), evidence)
        print(json.dumps(evidence, sort_keys=True))
        return 0 if outcome == "PASS" else 1
    except OSError as exc:
        raise ValueError(f"tick I/O failed: {exc}") from exc
