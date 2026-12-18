"""Export the run log into quipu — append-only episodes, signed facts.

Reads the local JSONL log past the export watermark and posts one
`/knot` per record into the run's WINDOW graph — the strict lane: the
target must already be registered committed (`ensure_window` does that),
unknown graphs refuse rather than minting, and SHACL context is
graph-aware. Quipu's write path is idempotent on identical asserts, so
at-least-once delivery re-sends harmlessly. The watermark advances only
after a record's write lands — never speculatively.

What a transition exports (the camayoc workflow slice,
`competency/workflow-and-archive.md` Q1–Q8):

- an `qp:TransitionEvent` with step, from/to states, time,
  `core:performedBy` and `core:signature` (hex ed25519 over the canonical
  `shuttle-transition-v1` message — re-derivable from these facts alone);
- a re-asserted `core:currentState` on the run — derived convenience; the
  events are the truth, nothing is mutated in place.

Pre-export, shuttle verifies its OWN signature. A record that does not
verify (key drift, an edited log, or a legacy start written before starts
were signed) is quarantined and reported, never exported as signed;
consumers re-verify from the graph via `shuttle verify`.
"""

from __future__ import annotations

import os
import json

from . import quipu_client as qc
from . import signing, state, windows, vocabulary, definitions as registry, pinned_runs


class ExportError(RuntimeError):
    """An export could not proceed. The watermark did not advance past it."""


def entity_ns() -> str:
    return os.environ.get("SHUTTLE_ENTITY_NS", "urn:shuttle:")


def run_iri(run_id: str) -> str:
    return f"{entity_ns()}run:{run_id}"


def workflow_iri(name: str) -> str:
    return f"{entity_ns()}workflow:{name}"


def event_iri(run_id: str, seq: int) -> str:
    return f"{entity_ns()}event:{run_id}:{seq}"


AEGIS = vocabulary.LEGACY  # compatibility only; new facts use exact term owners
PROV = "http://www.w3.org/ns/prov#"


def _prefixes() -> str:
    return vocabulary.prefixes() + f"@prefix prov: <{PROV}> .\n"


def record_turtle(subject: str, rec: dict) -> str:
    """Lossless JSON literal: complete definition or event evidence, no new ontology."""
    payload = json.dumps(rec, sort_keys=True, ensure_ascii=True)
    return f'<{subject}> <http://www.w3.org/1999/02/22-rdf-syntax-ns#value> {json.dumps(payload)} .'


def definition_turtle(rec: dict) -> str:
    """A WorkflowDefinition and its declared steps — durable knowledge shape,
    but exported beside the runs so the window is self-describing."""
    wf = workflow_iri(rec["name"])
    lines = [_prefixes(), f"<{wf}> a qp:WorkflowDefinition .", record_turtle(wf, rec)]
    for t in rec["transitions"]:
        step = f"{wf}/step/{t['step']}"
        lines.append(f"<{wf}> core:hasStep <{step}> .")
        lines.append(f"<{step}> a qp:WorkflowStep .")
    return "\n".join(lines) + "\n"


def start_turtle(rec: dict) -> str:
    r = run_iri(rec["run"])
    if 'definition_digest' in rec:
        return pinned_runs.start_turtle(rec, r)
    return (
        _prefixes()
        + f"<{r}> a qp:WorkflowRun ;\n"
        + f'    core:runOf <{workflow_iri(rec["definition"])}> ;\n'
        + f'    core:currentState "{rec["state"]}" ;\n'
        + f'    core:createdAt "{rec["at"]}" ;\n'
        + f'    core:sourceKind "observed" .\n'
        + (f'<{r}> core:signature "{rec["signature"]}" .\n' if rec.get("signature") else "")
        + record_turtle(r, rec) + "\n"
    )


def transition_turtle(rec: dict, seq: int) -> str:
    r = run_iri(rec["run"])
    ev = event_iri(rec["run"], seq)
    wf_step = f'{workflow_iri(rec["definition"])}/step/{rec["step"]}'
    event_type = 'qp:TransitionEvent'
    if 'definition_digest' in rec:
        wf_step = registry.content_address(rec['definition_digest']) + '/step/' + rec['step']
        event_type = '<https://w3id.org/intigraph/quechua/ns#TransitionEvent>'
    return (
        _prefixes()
        + f"<{ev}> a {event_type} ;\n"
        + f"    core:inRun <{r}> ;\n"
        + f"    core:atStep <{wf_step}> ;\n"
        + f'    core:fromState "{rec["from"]}" ;\n'
        + f'    core:toState "{rec["to"]}" ;\n'
        + f'    prov:endedAtTime "{rec["at"]}" ;\n'
        + f'    core:performedBy <{entity_ns()}agent:{rec["agent"]}> ;\n'
        + f'    core:signature "{rec["signature"]}" ;\n'
        + f'    core:sourceKind "observed" .\n'
        + record_turtle(ev, rec) + "\n"
        + f'<{r}> core:currentState "{rec["to"]}" .\n'
    )


def _definitions_by_name(recs: list[dict]) -> dict[str, dict]:
    """Every workflow definition in the log, latest wins.

    Read from the WHOLE log rather than from the unexported tail: a
    definition is recorded once, months before the runs that reference it,
    and by then it is long past the watermark.
    """
    out: dict[str, dict] = {}
    for rec in recs:
        if rec.get("type") == "define":
            out[rec["name"]] = rec
    return out


def _workflow_of(rec: dict) -> str | None:
    """The workflow a record asserts `core:runOf` against, if any."""
    kind = rec.get("type")
    if kind in ("start", "transition"):
        return rec.get("definition")
    if kind == "define":
        return rec.get("name")
    return None


def _knot_for(rec: dict, seq: int) -> dict:
    """The `/knot` body one log record earns: the record's Turtle, targeted
    at its window graph."""
    kind = rec.get("type")
    if kind == "define":
        month = windows.month_of(rec["at"])
        body = definition_turtle(rec)
    elif kind == "start":
        month = windows.month_of(rec["at"])
        body = start_turtle(rec)
    elif kind == "transition":
        month = rec["window"]
        body = transition_turtle(rec, seq)
    else:
        raise ExportError(f"record {seq} has unknown type {kind!r}")
    return {
        "turtle": body,
        "graph": windows.window_iri(month),
        "timestamp": rec["at"],
        "actor": rec.get("agent", "shuttle"),
        "_month": month,
    }


LEGACY_UNSIGNED_START = "legacy-unsigned-start"


class UnsignedLegacyStart(ExportError):
    """A start written before shuttle signed starts: it carries no signature."""


def quarantine_reason(exc: Exception, verified: bool) -> str:
    if isinstance(exc, UnsignedLegacyStart):
        return LEGACY_UNSIGNED_START
    return "export-failed" if verified else "signature-unverified"


def verify_own_signature(rec: dict) -> None:
    """Fail fast on key drift BEFORE export: the record's signature must
    verify under the agent's current local key."""
    if rec.get("type") == "start":
        if not rec.get("signature"):
            raise UnsignedLegacyStart(
                f"run '{rec.get('run')}' start at {rec.get('at')} has no signature "
                "(written before shuttle signed starts); quarantined, never "
                "exported as signed")
        if not signing.verify_start(signing.public_key_hex(rec["agent"]), rec, run_iri(rec["run"])):
            raise ExportError("run start signature missing or invalid; refusing export")
        return
    ok = signing.verify_transition(
        signing.public_key_hex(rec["agent"]),
        rec["signature"],
        run_iri(rec["run"]),
        rec["step"],
        rec["from"],
        rec["to"],
        rec["at"],
        rec["agent"],
    )
    if not ok:
        raise ExportError(
            f"transition of run '{rec['run']}' at {rec['at']} does not verify "
            f"under agent '{rec['agent']}''s current local key — the key "
            "changed since signing, or the log was edited. Refusing to export "
            "an unverifiable transition."
        )


def export(root=None, strict: bool = False) -> dict:
    """Drain the log past the watermark into quipu. Returns a summary.

    Per record: ensure the window (idempotent), ensure the window DECLARES
    the workflow the record references, post the episode, advance the
    watermark by exactly one.

    EACH WINDOW MUST DECLARE THE WORKFLOWS IT REFERENCES.
    ----------------------------------------------------
    A `define` record exports into the window of the month it was RECORDED.
    Runs export into the window of the month they RAN. Those are the same
    month exactly once — the month a workflow is introduced. Every month
    afterwards, a run asserts `core:runOf` against a workflow that the new
    window has never heard of, SHACL's class constraint refuses it, and one
    refusal stops the whole drain.

    That is not hypothetical: every shuttle definition was recorded in
    2026-08, so at 00:00 on 2026-09-01 every lane stopped exporting at once,
    and the shared record of 78 apply-lane runs a month went empty while the
    local log kept accepting advances (aegis-pll3fx). Declaring the three
    named workflows into the September graph by hand would have fixed it
    until 2026-10-01.

    So the definition is re-asserted into each window that references it.
    Quipu is idempotent on identical asserts, so a window that already has it
    pays one redundant knot per workflow per drain and changes nothing.

    ONE BAD RECORD MUST NOT COST THE WINDOW.
    ----------------------------------------
    The watermark is linear, so a record that cannot be posted used to stop
    the drain with every LATER record — including every healthy one — stuck
    behind it. By default a failed record is now quarantined and reported,
    and the drain continues; `strict=True` restores stop-on-first-failure.
    The quarantine is returned in the summary and written to the state
    directory, because a skip nobody is told about is silent loss.
    """
    recs = state.records(root)
    start = state.watermark(root)
    definitions = _definitions_by_name(recs)
    exported = 0
    months: set[str] = set()
    declared: set[tuple[str, str]] = set()
    quarantined: list[dict] = []

    for seq in range(start, len(recs)):
        rec = recs[seq]

        verified = rec.get("type") not in ("start", "transition")
        try:
            # INSIDE the quarantine. A start recorded before shuttle signed
            # starts has no signature at all; stopping on it stalled every
            # later record behind ~1800 legacy starts. An unverifiable record
            # is quarantined, counted and reported (stderr, exit 1, the
            # quarantine file), never exported as signed; strict still stops.
            if rec.get("type") in ("start", "transition"):
                verify_own_signature(rec)
                if 'definition_digest' in rec:
                    pinned_runs.checked(rec)
                verified = True
            body = _knot_for(rec, seq)
            month = body.pop("_month")
            if month not in months:
                windows.ensure_window(month, rec["at"])
                months.add(month)

            name = _workflow_of(rec)
            if 'definition_digest' in rec:
                raw = pinned_runs.checked(rec)
                key = (month, rec['definition_digest'])
                if key not in declared:
                    qc.post('/knot', {'turtle': registry.turtle(raw),
                                     'graph': windows.window_iri(month),
                                     'timestamp': rec['at'], 'actor': rec['agent']})
                    declared.add(key)
                # Its digest-addressed definition has been declared above;
                # never fall back to a same-name local definition.
                name = None
            if rec.get("type") == "define":
                # This record already carries the definition turtle; posting it
                # again below would duplicate the knot.
                declared.add((month, name))
            elif name and (month, name) not in declared:
                definition = definitions.get(name)
                if definition is None:
                    raise ExportError(
                        f"record {seq} references workflow {name!r}, which has "
                        "no definition anywhere in the log, so no window can "
                        "declare it. Record one with `shuttle define`."
                    )
                qc.post(
                    "/knot",
                    {
                        "turtle": definition_turtle(definition),
                        "graph": windows.window_iri(month),
                        "timestamp": rec["at"],
                        "actor": rec.get("agent", "shuttle"),
                    },
                )
                declared.add((month, name))

            qc.post("/knot", body)
        except signing.SigningError:
            # The key itself is unavailable: a host fault, not a bad record.
            # Quarantining would step the watermark over the whole log.
            raise
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            if strict:
                raise
            quarantined.append(
                {
                    "seq": seq,
                    "type": rec.get("type"),
                    "run": rec.get("run") or rec.get("name"),
                    "at": rec.get("at"),
                    "reason": quarantine_reason(exc, verified),
                    "error": str(exc),
                }
            )
            state.advance_watermark(seq + 1, root)
            continue

        state.advance_watermark(seq + 1, root)
        exported += 1

    if quarantined:
        state.record_quarantine(quarantined, root)
    return {
        "exported": exported,
        "total": len(recs),
        "windows": sorted(months),
        "quarantined": quarantined,
        "legacy_unsigned": sum(
            1 for q in quarantined if q["reason"] == LEGACY_UNSIGNED_START),
    }
