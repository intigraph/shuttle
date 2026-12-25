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

from . import signing, windows, vocabulary, definitions as registry, pinned_runs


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


def record_literal(rec: dict) -> str:
    """The exact `rdf:value` a record exports; a strict read-back expects the same."""
    return json.dumps(rec, sort_keys=True, ensure_ascii=True)


def record_turtle(subject: str, rec: dict) -> str:
    """Lossless JSON literal: complete definition or event evidence, no new ontology."""
    return (f'<{subject}> <http://www.w3.org/1999/02/22-rdf-syntax-ns#value> '
            f'{json.dumps(record_literal(rec))} .')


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
SIGNATURE_UNVERIFIED = "signature-unverified"
EXPORT_FAILED = "export-failed"


class UnsignedLegacyStart(ExportError):
    """An unsigned start below the declared legacy cutoff."""


def verify_own_signature(rec: dict, seq: int, legacy_before: int | None = None,
                         public_key=signing.public_key_hex) -> None:
    """Refuse a record that does not verify under its agent's current local key.

    An unsigned start is legacy only below `legacy_before`, the log sequence
    from which every start must be signed. That is a fact about one log, so an
    operator declares it. Without it, or at or past it, an unsigned start is
    simply unverified: a stripped signature looks exactly the same.

    `SigningError` means the KEY is unavailable, a host fault. A record whose
    own content cannot be checked is an `ExportError`.
    """
    kind, run = rec["type"], rec.get("run")
    if kind == "start" and not rec.get("signature"):
        if legacy_before is not None and seq < legacy_before:
            raise UnsignedLegacyStart(
                f"run '{run}' start at {rec.get('at')} has no signature and lies "
                f"below the legacy cutoff {legacy_before}; quarantined, never "
                "exported as signed")
        raise ExportError(
            f"run '{run}' start at {rec.get('at')} has no signature and "
            + ("no legacy cutoff is declared" if legacy_before is None else
               f"lies at or past the legacy cutoff {legacy_before}")
            + "; refusing export")
    agent = rec["agent"]
    if not isinstance(agent, str) or not agent or "/" in agent or agent.startswith("."):
        raise ExportError(f"agent name {agent!r} cannot name a key; refusing export")
    key = public_key(agent)
    if kind == "start":
        if not signing.verify_start(key, rec, run_iri(run)):
            raise ExportError("run start signature missing or invalid; refusing export")
        return
    try:
        ok = signing.verify_transition(
            key, rec["signature"], run_iri(run), rec["step"], rec["from"],
            rec["to"], rec["at"], agent)
    except signing.SigningError as exc:
        raise ExportError(f"transition of run '{run}' cannot be checked: {exc}") from exc
    if not ok:
        raise ExportError(
            f"transition of run '{run}' at {rec['at']} does not verify "
            f"under agent '{agent}''s current local key — the key "
            "changed since signing, or the log was edited. Refusing to export "
            "an unverifiable transition."
        )


def export(root=None, strict: bool = False, **bounds) -> dict:
    """Drain the log past the watermark into quipu. See `drain.drain`."""
    from . import drain
    return drain.drain(root, strict, **bounds)
