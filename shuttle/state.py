"""The append-only JSONL run log — shuttle's hot path and crash-safe outbox.

Local state is a convenience and a buffer; **quipu is the governed record**.
The log holds three record types (`define`, `start`, `transition`), each one
JSON object per line, appended and never rewritten — the NeuralAmplifier
DecisionLog precedent. `export.py` drains records past a persisted watermark
into quipu `/episode` batches; at-least-once delivery, idempotent replays
(episode names are deterministic).

Nothing here is durable by itself: a crashed export re-sends from the
watermark, and a lost state dir loses only what was never exported — which
is why `shuttle export` belongs at the end of every session that wrote.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
from pathlib import Path


class StateError(RuntimeError):
    """The state dir refused an operation. Never silently swallowed."""


def state_dir() -> Path:
    """The state directory: `$SHUTTLE_STATE_DIR` or `~/.local/state/shuttle`."""
    d = os.environ.get("SHUTTLE_STATE_DIR")
    if d:
        return Path(d)
    return Path.home() / ".local" / "state" / "shuttle"


def _log_path(root: Path) -> Path:
    return root / "runs.jsonl"


def _watermark_path(root: Path) -> Path:
    return root / "export-watermark.json"


def append(record: dict, root: Path | None = None) -> int:
    """Append one record; returns its 0-based sequence number.

    The only write primitive. `type` is mandatory so a reader never guesses;
    the file is opened in append mode and one record is one `write()` call,
    which on a local filesystem keeps concurrent appenders line-atomic for
    records under the pipe buffer size — and shuttle records are far under.
    """
    if "type" not in record:
        raise StateError("a state record needs a 'type'")
    root = root or state_dir()
    root.mkdir(parents=True, exist_ok=True)
    path = _log_path(root)
    seq = sum(1 for _ in path.open()) if path.exists() else 0
    with path.open("a") as f:
        f.write(json.dumps(record, sort_keys=True) + "\n")
    return seq


def _lines(path: Path):
    with path.open() as f:
        yield from f


def records(root: Path | None = None) -> list[dict]:
    """Every record, in append order. A malformed line is a loud error —
    the log has no schema enforcement, and one bad line silently skipped is
    a run that folds to the wrong state."""
    root = root or state_dir()
    path = _log_path(root)
    if not path.exists():
        return []
    out = []
    for i, line in enumerate(_lines(path)):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise StateError(f"{path}:{i + 1} is not JSON: {exc}") from exc
    return out


def watermark(root: Path | None = None) -> int:
    """How many records have been fully exported. 0 when never exported."""
    root = root or state_dir()
    path = _watermark_path(root)
    if not path.exists():
        return 0
    try:
        return int(json.loads(path.read_text())["exported"])
    except (OSError, ValueError, KeyError) as exc:
        raise StateError(
            f"{path} is unreadable ({exc}); refusing to guess the export "
            "position — a wrong watermark either re-sends (harmless, "
            "idempotent) or SKIPS (silent loss), and it cannot be told which."
        ) from exc


def _quarantine_path(root: Path) -> Path:
    return root / "quarantine.jsonl"


def _sync_dir(root: Path) -> None:
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _append_durably(path: Path, data: bytes) -> None:
    with path.open("ab") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    _sync_dir(path.parent)


def repair_quarantine(root: Path | None = None) -> None:
    """Finish what a killed append left behind; every whole entry is untouched.

    Only the last line can be torn. If it is a complete entry it just gets its
    newline. If not, its bytes move to `quarantine.jsonl.torn`: the watermark
    never passed that record, so the drain records it again.
    """
    path = _quarantine_path(root or state_dir())
    if not path.exists():
        return
    data = path.read_bytes()
    if not data or data.endswith(b"\n"):
        return
    keep = data.rfind(b"\n") + 1
    try:
        json.loads(data[keep:])
    except ValueError:
        _append_durably(path.with_name(path.name + ".torn"), data[keep:] + b"\n")
        with path.open("r+b") as f:
            f.truncate(keep)
            os.fsync(f.fileno())
    else:
        _append_durably(path, b"\n")


def record_quarantine(entries: list[dict], root: Path | None = None) -> Path:
    """Append records the export skipped, so a skip is never silent.

    Durable on return (file and directory fsynced): the caller may advance the
    watermark only afterwards, so a kill at any point leaves no skipped record
    without its entry.

    The watermark is linear: a record that cannot be posted either stops the
    drain — taking every healthy record behind it — or is stepped over. Only
    the second keeps a window flowing, and it is honest only if the step is
    written down somewhere a person will find it. This file is that place;
    `export` also returns the same entries in its summary.
    """
    root = root or state_dir()
    root.mkdir(parents=True, exist_ok=True)
    path = _quarantine_path(root)
    repair_quarantine(root)
    _append_durably(path, "".join(
        json.dumps(entry, sort_keys=True) + "\n" for entry in entries).encode())
    return path


def quarantine(root: Path | None = None) -> list[dict]:
    """Every record the export has ever skipped, in append order.

    A torn last line is not an entry (see `repair_quarantine`); any other line
    that is not JSON is a loud error.
    """
    root = root or state_dir()
    path = _quarantine_path(root)
    if not path.exists():
        return []
    out = []
    for i, line in enumerate(_lines(path)):
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError as exc:
            if not line.endswith("\n"):
                break
            raise StateError(f"{path}:{i + 1} is not JSON: {exc}") from exc
    return out


def advance_watermark(count: int, root: Path | None = None) -> None:
    """Move the watermark forward to `count`. Refuses to move backward —
    a shrinking watermark re-exports at best and masks loss at worst."""
    root = root or state_dir()
    current = watermark(root)
    if count < current:
        raise StateError(
            f"watermark cannot move backward ({current} -> {count})"
        )
    root.mkdir(parents=True, exist_ok=True)
    tmp = _watermark_path(root).with_suffix(".json.tmp")
    with tmp.open("w") as f:
        f.write(json.dumps({"exported": count}))
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(_watermark_path(root))
    _sync_dir(root)


@contextlib.contextmanager
def drain_lock(root: Path | None = None):
    """One export or recompute per state directory; a second one refuses.

    Not `export.lock`: a deployment may already hold that file around the whole
    process with flock(1), and taking it again here would refuse every run.
    """
    root = root or state_dir()
    root.mkdir(parents=True, exist_ok=True)
    with (root / "drain.lock").open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise StateError(
                f"another export or quarantine recompute is using {root}") from exc
        yield


@contextlib.contextmanager
def locked(root: Path | None = None):
    """Hold the state dir's exclusive lock. Two reconcilers folding the same
    run and both appending its advance would write an event whose from-state
    the fold has already left: a corrupt log. One holder at a time."""
    root = root or state_dir()
    root.mkdir(parents=True, exist_ok=True)
    with (root / "reconcile.lock").open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
