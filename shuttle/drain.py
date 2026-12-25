"""The export loop: bounded, crash-safe, and unable to skip an outage.

FOUR RULES
----------
1. Evidence before progress. A skipped record's quarantine entry is on disk
   (fsynced) before the watermark passes it. A kill between the two is
   repaired by the next run, which finds the entry, does not send the record
   again and does not write it twice.
2. Only a verdict on the record skips the record: it fails its own local
   checks, or the store judged it and refused. One bad record must not cost
   the window every record behind it.
3. Everything else stops the run with the watermark still in front of the
   record: 401/403, an outage, a timeout, an answer that cannot be trusted, a
   missing key, a full disk. Stepping over those would skip the whole log.
   Nothing is sent again within a run; the next run starts at that record, and
   identical writes are idempotent in quipu.
4. A run ends in bounded time. It starts no record past `max_records` and no
   request past `max_seconds`, and one request takes at most
   `quipu_client.REQUEST_TIMEOUT_S`. The remainder waits for the next run.

EACH WINDOW MUST DECLARE THE WORKFLOWS IT REFERENCES
----------------------------------------------------
A `define` record exports into the window of the month it was RECORDED; runs
export into the window of the month they RAN. Those are the same month exactly
once. Every month afterwards a run asserts `core:runOf` against a workflow the
new window has never heard of, SHACL's class constraint refuses it, and at the
turn of a month every lane stops exporting at once. So the definition is
re-asserted into each window that references it; a window that already has it
pays one redundant knot per workflow per run and changes nothing.
"""

from __future__ import annotations

import contextlib

from . import definition_record as dr
from . import definitions as registry
from . import export as ex
from . import pinned_runs, quipu_client as qc, signing, state, windows

#: Defaults for one run under a 30-minute service timeout.
MAX_RECORDS = 10_000
MAX_SECONDS = 1200
#: The largest time budget accepted: with one last request it stays well under 30 min.
MAX_SECONDS_LIMIT = 1500


class ExportStopped(ex.ExportError):
    """The run stopped in front of a record. `summary` holds what it did."""

    def __init__(self, message: str, summary: dict):
        super().__init__(message)
        self.summary = summary


def checked_cutoff(value: int | None, total: int) -> int | None:
    """A cutoff past the log's end would excuse unsigned starts not yet written."""
    if value is not None and (type(value) is not int or not 0 <= value <= total):
        raise ex.ExportError(
            f"legacy cutoff {value!r} must be a record sequence from 0 to {total}")
    return value


def _describe(exc: Exception) -> str:
    return str(exc) if isinstance(exc, (RuntimeError, dr.DefinitionRefused)) \
        else f"{type(exc).__name__}: {exc}"


class LocalCheck:
    """What can be decided about a record from the log and local keys alone.

    No request is made, so the drain and an offline recompute give the same
    answer for the same log, keys and cutoff.
    """

    def __init__(self, recs: list[dict], legacy_before: int | None):
        self.legacy_before = checked_cutoff(legacy_before, len(recs))
        self.definitions = ex._definitions_by_name(recs)
        self._keys: dict[str, str] = {}
        self._renderable: set[str] = set()

    def _public_key(self, agent: str) -> str:
        if agent not in self._keys:
            # Checking a signature never justifies minting a key: a new one
            # would fail every record its agent ever signed.
            with signing.existing_keys_only():
                self._keys[agent] = signing.public_key_hex(agent)
        return self._keys[agent]

    def refusal(self, rec: dict, seq: int) -> tuple[str, str] | None:
        """(reason, error) when the record must not be posted, else None.
        Raises only for a host fault: an unavailable key or a failed read."""
        verified = rec.get("type") not in ("start", "transition")
        try:
            if not verified:
                ex.verify_own_signature(rec, seq, self.legacy_before, self._public_key)
                verified = True
            self._render(rec, seq)
        except (signing.SigningError, OSError):
            raise
        except ex.UnsignedLegacyStart as exc:
            return ex.LEGACY_UNSIGNED_START, str(exc)
        except Exception as exc:  # noqa: BLE001 - returned, not swallowed
            return (ex.EXPORT_FAILED if verified else ex.SIGNATURE_UNVERIFIED,
                    _describe(exc))
        return None

    def _render(self, rec: dict, seq: int) -> None:
        """Refuse here what the store could only answer with a parse error,
        which it does not distinguish from a fault of its own."""
        kind = rec.get("type")
        if kind in ("start", "transition"):
            _iri(ex.run_iri(rec["run"]))
            if "definition_digest" in rec:
                registry.address(rec["definition"], rec["definition_version"])
                registry.content_address(rec["definition_digest"])
                if kind == "start":
                    windows.month_of(rec["at"])
                    return  # rendering it needs the published definition
            else:
                self._definition(rec["definition"], seq)
            _iri(ex.workflow_iri(rec["definition"]))
            _iri(f"{ex.entity_ns()}agent:{rec['agent']}")
            for key in ("state", "at") if kind == "start" else ("from", "to", "at"):
                _literal(rec[key])
        if kind == "transition":
            _iri(f"urn:shuttle:step/{rec['step']}")
        if kind == "define":
            _definition_terms(rec)
        ex._knot_for(rec, seq)

    def _definition(self, name: str, seq: int) -> None:
        if name in self._renderable:
            return
        definition = self.definitions.get(name)
        if definition is None:
            raise ex.ExportError(
                f"record {seq} references workflow {name!r}, which has "
                "no definition anywhere in the log, so no window can "
                "declare it. Record one with `shuttle define`.")
        _definition_terms(definition)
        self._renderable.add(name)


def _iri(value: str) -> None:
    if not dr._iri(value):
        raise ex.ExportError(f"{value!r} is not a safe IRI; refusing export")


def _literal(value: str) -> None:
    if not isinstance(value, str) or any(c in value for c in '"\\\n\r'):
        raise ex.ExportError(f"{value!r} is not a safe literal; refusing export")


def _definition_terms(definition: dict) -> None:
    for step in ("", *(f"/step/{t['step']}" for t in definition["transitions"])):
        _iri(ex.workflow_iri(definition["name"]) + step)


def quarantine_entry(rec: dict, seq: int, reason: str, error: str) -> dict:
    return {"seq": seq, "type": rec.get("type"), "run": rec.get("run") or rec.get("name"),
            "at": rec.get("at"), "reason": reason, "error": error}


def recorded(entries: list[dict], recs: list[dict], start: int, end: int) -> dict[int, dict]:
    """The first entry per record in [start, end), proven to be about THIS log."""
    out: dict[int, dict] = {}
    for entry in entries:
        seq = entry.get("seq") if isinstance(entry, dict) else None
        if type(seq) is not int or not 0 <= seq < len(recs):
            raise state.StateError(f"quarantine entry names record {seq!r}, which is not in the log")
        if not start <= seq < end:
            continue
        own = quarantine_entry(recs[seq], seq, "", "")
        if any(entry.get(key) != own[key] for key in ("type", "run", "at")):
            raise state.StateError(
                f"quarantine entry for record {seq} describes a different record; "
                "the log and the quarantine do not belong together")
        out.setdefault(seq, entry)
    return out


@contextlib.contextmanager
def _not_about_the_record(what: str):
    """A refused registry read or window setup would refuse every record alike."""
    try:
        yield
    except qc.QuipuAccessRefused:
        raise
    except qc.QuipuWriteRejected as exc:
        raise qc.QuipuUncertain(f"{what} refused: {exc}") from exc


class _Sender:
    """Posts records, declaring each window and workflow once per run."""

    def __init__(self, definitions: dict[str, dict]):
        self.definitions = definitions
        self.months: set[str] = set()
        self.declared: set[tuple[str, str]] = set()

    def send(self, rec: dict, seq: int) -> None:
        raw = None
        with _not_about_the_record("definition registry"):
            if "definition_digest" in rec:
                raw = pinned_runs.checked(rec)
            body = ex._knot_for(rec, seq)
        month = body.pop("_month")
        if month not in self.months:
            with _not_about_the_record("window setup"):
                windows.ensure_window(month, rec["at"])
            self.months.add(month)
        if rec.get("type") == "define":
            # This record already carries the definition turtle.
            qc.post("/knot", body)
            self.declared.add((month, rec["name"]))
            return
        # A pinned run declares its digest-addressed definition; never fall
        # back to a same-name local one.
        name = rec["definition"] if raw is None else rec["definition_digest"]
        if (month, name) not in self.declared:
            qc.post("/knot", {
                "turtle": (ex.definition_turtle(self.definitions[name]) if raw is None
                           else registry.turtle(raw)),
                "graph": windows.window_iri(month),
                "timestamp": rec["at"],
                "actor": rec.get("agent", "shuttle"),
            })
            self.declared.add((month, name))
        qc.post("/knot", body)


def _stop_class(exc: Exception) -> str:
    for kind, name in ((qc.RequestBudgetSpent, "time-budget-spent"),
                       (qc.QuipuAccessRefused, "access-refused"),
                       (qc.QuipuUncertain, "uncertain-response"),
                       (dr.DefinitionUnknown, "uncertain-response"),
                       (qc.QuipuUnreachable, "store-unreachable"),
                       (qc.QuipuCapabilityMissing, "capability-missing"),
                       (signing.SigningError, "signing-key-unavailable")):
        if isinstance(exc, kind):
            return name
    return "local-failure"


def _is_verdict(exc: Exception) -> bool:
    """Did the store (or a complete registry answer) refuse this very record?"""
    return (isinstance(exc, (qc.QuipuWriteRejected, dr.DefinitionRefused))
            and not isinstance(exc, (qc.QuipuAccessRefused, dr.DefinitionUnknown)))


def drain(root=None, strict: bool = False, *, max_records: int = MAX_RECORDS,
          max_seconds: float = MAX_SECONDS, legacy_before: int | None = None,
          preflight=None) -> dict:
    """Drain the log past the watermark. Returns a summary, or raises
    `ExportStopped` carrying one. `strict` raises at the first record that
    cannot be posted, for whatever reason, and quarantines nothing.
    `preflight` runs once inside the time budget, before the log is read."""
    deadline = qc.clock() + max_seconds
    if type(max_records) is not int or max_records < 1:
        raise ex.ExportError("max records must be a positive integer")
    if not 0 < max_seconds <= MAX_SECONDS_LIMIT:
        raise ex.ExportError(f"max seconds must be above 0 and at most {MAX_SECONDS_LIMIT}")
    root = root or state.state_dir()
    with state.drain_lock(root), qc.request_budget(deadline):
        if preflight is not None:
            preflight()
        state.repair_quarantine(root)
        recs = state.records(root)
        start = state.watermark(root)
        check = LocalCheck(recs, legacy_before)
        sender = _Sender(check.definitions)
        known = {} if strict else recorded(state.quarantine(root), recs, start, len(recs))
        exported, quarantined, bound = 0, [], None

        def summary() -> dict:
            mark = state.watermark(root)
            return {
                "exported": exported, "total": len(recs), "windows": sorted(sender.months),
                "quarantined": quarantined, "watermark": mark, "bound": bound,
                "remaining": max(0, len(recs) - mark),
                "legacy_unsigned": sum(
                    q["reason"] == ex.LEGACY_UNSIGNED_START for q in quarantined)}

        for seq in range(start, len(recs)):
            if seq - start >= max_records or qc.clock() >= deadline:
                bound = "records" if seq - start >= max_records else "time"
                break
            rec = recs[seq]
            try:
                entry = known.get(seq)
                if entry is None:
                    refusal = check.refusal(rec, seq)
                    if refusal is None:
                        try:
                            sender.send(rec, seq)
                        except Exception as exc:
                            if strict or not _is_verdict(exc):
                                raise
                            refusal = ex.EXPORT_FAILED, _describe(exc)
                    elif strict:
                        raise ex.ExportError(refusal[1])
                    if refusal is not None:
                        entry = quarantine_entry(rec, seq, *refusal)
                        state.record_quarantine([entry], root)
                state.advance_watermark(seq + 1, root)
            except Exception as exc:  # noqa: BLE001 - re-raised or a named bound
                if isinstance(exc, qc.RequestBudgetSpent) and seq > start:
                    bound = "time"
                    break
                if strict:
                    raise
                raise ExportStopped(
                    f"export stopped at record {seq} ({_stop_class(exc)}): "
                    f"{_describe(exc)}. The watermark stays at {state.watermark(root)}; "
                    "nothing was sent again and no later record was tried",
                    summary()) from exc
            if entry is None:
                exported += 1
            else:
                quarantined.append(entry)
        return summary()
