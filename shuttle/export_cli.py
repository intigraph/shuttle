"""`shuttle export` and `shuttle recompute-quarantine`."""

from __future__ import annotations

import json
import os
import sys

from . import drain, export as export_mod, quipu_client as qc, recompute

CUTOFF_ENV = "SHUTTLE_LEGACY_UNSIGNED_BEFORE"


def _cutoff(args) -> int | None:
    raw = args.legacy_unsigned_before
    if raw is None:
        raw = os.environ.get(CUTOFF_ENV) or None
    if raw is None:
        return None
    if not (raw.isascii() and raw.isdigit()):
        raise export_mod.ExportError(f"legacy cutoff {raw!r} is not a record sequence")
    return int(raw)


def _report(summary: dict) -> None:
    print(
        f"exported {summary['exported']} of {summary['total']} records "
        f"(windows: {', '.join(summary['windows']) or 'none'})"
    )
    if summary["bound"]:
        print(f"stopped at the {summary['bound']} bound; {summary['remaining']} "
              f"record(s) wait for the next run from {summary['watermark']}")
    skipped = summary["quarantined"]
    if not skipped:
        return
    # A skip that only appears in a summary nobody reads is silent loss, and
    # silent loss in the record of what ran is the whole failure this tool
    # exists to prevent. Say it on stderr and exit nonzero.
    print(
        f"shuttle: QUARANTINED {len(skipped)} record(s) — each is logged "
        "in the state directory:",
        file=sys.stderr,
    )
    legacy = summary["legacy_unsigned"]
    if legacy:
        print(f"  {legacy} legacy unsigned start(s) quarantined, none exported "
              "as signed", file=sys.stderr)
    for entry in skipped:
        if entry["reason"] == export_mod.LEGACY_UNSIGNED_START:
            continue
        print(
            f"  seq {entry['seq']} {entry.get('type')} "
            f"{entry.get('run')} [{entry['reason']}]: {entry['error']}",
            file=sys.stderr,
        )


def cmd_export(args) -> int:
    """0: clean, perhaps with records left for the next run. 1: some records
    were quarantined. 2: refused, or stopped in front of a record."""
    try:
        summary = export_mod.export(
            strict=args.strict, max_records=args.max_records,
            max_seconds=args.max_seconds, legacy_before=_cutoff(args),
            preflight=qc.probe_graph_kinds)  # cannot-tell beats zero rows
    except drain.ExportStopped as exc:
        _report(exc.summary)
        raise
    _report(summary)
    return 1 if summary["quarantined"] else 0


def cmd_recompute(args) -> int:
    """0: evidence complete for the range. 1: an existing entry gives another
    reason (it was kept). 2: refused, nothing written."""
    summary = recompute.recompute(
        args.start, args.end, legacy_before=_cutoff(args), dry_run=args.dry_run)
    print(json.dumps(summary, sort_keys=True))
    return 1 if summary["reason_differs"] else 0


def register(sub) -> None:
    e = sub.add_parser("export", help="drain the log into quipu windows, one bounded run")
    e.add_argument(
        "--strict",
        action="store_true",
        help="stop at the first record that cannot be posted; quarantine nothing",
    )
    e.add_argument("--max-records", type=int, default=drain.MAX_RECORDS, metavar="N",
                   help="records per run (default %(default)s)")
    e.add_argument("--max-seconds", type=float, default=drain.MAX_SECONDS, metavar="S",
                   help="start no request after S seconds (default %(default)s, "
                        f"at most {drain.MAX_SECONDS_LIMIT})")
    e.set_defaults(fn=cmd_export)

    r = sub.add_parser(
        "recompute-quarantine",
        help="offline: restore missing quarantine entries for exported records",
    )
    r.add_argument("--start", type=int, required=True, help="first record (included)")
    r.add_argument("--end", type=int, required=True, help="end of the range (excluded)")
    r.add_argument("--dry-run", action="store_true", help="classify and count, write nothing")
    r.set_defaults(fn=cmd_recompute)

    for parser in (e, r):
        parser.add_argument(
            "--legacy-unsigned-before", metavar="SEQ",
            help="unsigned starts below this log record are legacy; any other "
                 f"unsigned start is signature-unverified (default: ${CUTOFF_ENV})")
