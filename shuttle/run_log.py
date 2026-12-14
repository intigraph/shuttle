"""Shared run replay and signed transitions for CLI drivers."""
import datetime

from . import definition_record, definitions, export as export_mod, model, signing, state, windows


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class CliError(RuntimeError):
    pass


def _index(root=None, *, records=None) -> tuple[dict[str, model.Definition], dict[str, dict]]:
    """Fold the log: definitions by name, runs by id (definition, start
    month, events). The fold IS the read model; corruption is loud."""
    defs: dict[str, model.Definition] = {}
    runs: dict[str, dict] = {}
    for rec in state.records(root) if records is None else records:
        t = rec.get("type")
        if t == "define":
            defs[rec["name"]] = model.parse_definition(rec)
        elif t == "start":
            runs[rec["run"]] = {
                "definition": rec["definition"],
                "window": windows.month_of(rec["at"]),
                "events": [],
                **{k: rec[k] for k in ('definition_digest', 'definition_version', 'parameters') if k in rec},
            }
        elif t == "transition":
            if rec["run"] not in runs:
                raise CliError(f"log corrupt: transition for unknown run '{rec['run']}'")
            runs[rec["run"]]["events"].append(
                model.Event(
                    run=rec["run"],
                    step=rec["step"],
                    from_state=rec["from"],
                    to_state=rec["to"],
                    at=rec["at"],
                    agent=rec["agent"],
                    signature=rec["signature"],
                )
            )
    return defs, runs


def _run_state(defs, runs, run_id: str) -> tuple[model.Definition, dict, str]:
    if run_id not in runs:
        raise CliError(f"unknown run '{run_id}'")
    run = runs[run_id]
    if 'definition_digest' in run:
        raw = definitions.resolve(run['definition'], run['definition_version'], run['definition_digest'])
        definition_record.pin(raw, run['definition_digest'], run.get('parameters', {}))
        defn = model.parse_definition(raw)
        return defn, run, model.fold_transitions(defn, run['events'])
    if run["definition"] not in defs:
        raise CliError(f"run '{run_id}' references undefined workflow '{run['definition']}'")
    defn = defs[run["definition"]]
    return defn, run, model.fold_transitions(defn, run["events"])


def _advance(defn, run, run_id, current, step, agent, at, evidence=None) -> str:
    """Validate, sign and append one transition; returns the to-state."""
    to_state = model.validate_advance(defn, current, step)
    sig = signing.sign_transition(
        agent, export_mod.run_iri(run_id), step, current, to_state, at
    )
    rec = {
        "type": "transition",
        "run": run_id,
        "definition": run["definition"],
        "window": run["window"],
        "step": step,
        "from": current,
        "to": to_state,
        "at": at,
        "agent": agent,
        "signature": sig,
        **{k: run[k] for k in ('definition_digest', 'definition_version') if k in run},
    }
    if evidence:
        rec["evidence"] = evidence
    state.append(rec)
    terminal = " (terminal)" if to_state in defn.terminal else ""
    print(f"run '{run_id}': {current} -[{step}]-> {to_state}{terminal}")
    return to_state
