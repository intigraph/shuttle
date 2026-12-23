"""Pinned run records reuse existing RDF terms; phase-two signatures deferred."""
import json
from . import definitions, definition_record as dr, model, vocabulary

RUN = vocabulary.term('WorkflowRun')
CORE = vocabulary.CORE
RDF = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#'


def checked(rec):
    if not dr._iri('urn:shuttle:run:' + rec['run']):
        raise dr.DefinitionRefused('unsafe pinned run identity')
    if len(json.dumps(rec, sort_keys=True, ensure_ascii=True).encode()) > dr.MAX_DEFINITION_BYTES:
        raise dr.DefinitionRefused('pinned run record exceeds bounded size')
    raw = definitions.resolve(rec['definition'], rec['definition_version'], rec['definition_digest'])
    if rec['type'] == 'start':
        dr.pin(raw, rec['definition_digest'], rec.get('parameters', {}))
        if rec['state'] != raw['initial']:
            raise dr.DefinitionRefused('pinned run initial state mismatch')
    return raw


def start_turtle(rec, run_iri):
    checked(rec)
    payload = json.dumps(json.dumps(rec, sort_keys=True, ensure_ascii=True))
    return (f'<{run_iri}> a <{RUN}> ; <{RDF}value> {payload} ; '
            f'<{CORE}runOf> <{definitions.content_address(rec["definition_digest"])}> ; '
            f'<{CORE}sourceKind> "observed" ; '
            f'<{CORE}createdAt> {json.dumps(rec["at"])} ; '
            f'<{CORE}currentState> {json.dumps(rec["state"])} ; '
            f'<{CORE}signature> {json.dumps(rec["signature"])} .\n')


def verify_history(start, rows):
    raw = checked(start)
    defn = model.parse_definition(raw)
    def sequence(row):
        try:
            return int(row['ev'].rsplit(':', 1)[1])
        except (ValueError, KeyError, IndexError) as exc:
            raise dr.DefinitionRefused('pinned transition sequence unproven') from exc
    events = []
    seen = set()
    for row in sorted(rows, key=sequence):
        seq = sequence(row)
        if seq in seen:
            raise dr.DefinitionRefused('duplicate pinned transition sequence')
        seen.add(seq)
        events.append(model.Event(start['run'], row['step'].rsplit('/', 1)[-1],
                                  row['from'], row['to'], row['at'], row['agent']))
    return model.fold_transitions(defn, events)
