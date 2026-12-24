"""Rebuild quarantine evidence for records the watermark has already passed.

Offline by construction: it reads the retained log and existing local keys,
makes no request, never moves the watermark and never edits an entry. It can
restore only what a record's own content decides (an unsigned start, a
signature that does not verify, a record that cannot be rendered). What the
store answered at the time is not in the log, so it is reported as unknown,
never inferred from a clean local check.
"""

from __future__ import annotations

from collections import Counter

from . import signing, state
from .drain import LocalCheck, quarantine_entry, recorded
from .export import ExportError

#: One call classifies at most this many records; split a longer range.
MAX_RANGE = 100_000


def recompute(start: int, end: int, *, root=None, legacy_before: int | None = None,
              dry_run: bool = False) -> dict:
    """Append the missing entries for records `start <= seq < end`."""
    if type(start) is not int or type(end) is not int or not 0 <= start < end:
        raise ExportError(f"invalid range [{start}, {end}): need 0 <= start < end")
    if end - start > MAX_RANGE:
        raise ExportError(f"range [{start}, {end}) exceeds {MAX_RANGE} records; split it")
    root = root or state.state_dir()
    if not (root / "runs.jsonl").is_file():
        raise state.StateError(f"no run log in {root}")
    with state.drain_lock(root), signing.existing_keys_only():
        recs, mark = state.records(root), state.watermark(root)
        if end > min(mark, len(recs)):
            raise ExportError(
                f"range [{start}, {end}) reaches past the watermark {mark} of a "
                f"{len(recs)}-record log; records from {mark} on belong to `shuttle export`")
        if not dry_run:
            state.repair_quarantine(root)
        check = LocalCheck(recs, legacy_before)
        known = recorded(state.quarantine(root), recs, start, end)
        reasons: Counter[str] = Counter()
        missing, differs, pinned = [], [], 0
        for seq in range(start, end):
            rec = recs[seq]
            refusal = check.refusal(rec, seq)
            if refusal is None:
                pinned += "definition_digest" in rec
                continue
            reasons[refusal[0]] += 1
            if seq not in known:
                missing.append({**quarantine_entry(rec, seq, *refusal), "origin": "recompute"})
            elif known[seq].get("reason") != refusal[0]:
                differs.append(seq)
        # Classified in full first: a missing key above leaves nothing half done.
        if missing and not dry_run:
            state.record_quarantine(missing, root)
    return {
        "range": [start, end], "records": end - start, "watermark": mark,
        "legacy_unsigned_before": legacy_before, "dry_run": dry_run,
        "reasons": dict(sorted(reasons.items())),
        "already_recorded": len(known), "missing": len(missing),
        "appended": 0 if dry_run else len(missing),
        "reason_differs": len(differs), "reason_differs_first": differs[:20],
        "pinned_definitions_not_resolved": pinned,
        "server_outcomes": "unknown",
    }
