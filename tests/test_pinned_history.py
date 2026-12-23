"""Pin-aware verification and export never substitute local same-name content."""
import json
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch
from shuttle import pinned_runs, definition_record as dr, export
from test_definition_record import RAW


def start():
    return {'type':'start','run':'r1','state':RAW['initial'],'at':'2026-11-29T22:00:00Z',
            'agent':'test','signature':'a'*128,**dr.pin(RAW,dr.digest(RAW),{'change':'urn:change:1'})}


def event():
    return {'ev':'urn:shuttle:event:r1:2','step':'urn:def/step/verify','from':'authored',
            'to':'verified','at':'2026-11-29T22:00:01Z','agent':'test'}


class PinnedHistoryTests(unittest.TestCase):
    def setUp(self):
        self.p=patch.object(pinned_runs.definitions,'resolve',return_value=RAW)
        self.p.start();self.addCleanup(self.p.stop)

    def test_verification_folds_legal_history(self):
        self.assertEqual('verified',pinned_runs.verify_history(start(),[event()]))

    def test_illegal_or_duplicate_transition_and_changed_pin_refuse(self):
        for rows in ([{**event(),'to':'other'}],[event(),event()]):
            with self.assertRaises(ValueError): pinned_runs.verify_history(start(),rows)
        with patch.object(pinned_runs.definitions,'resolve',return_value={**RAW,'version':'2'}):
            with self.assertRaisesRegex(dr.DefinitionRefused,'digest mismatch'):
                pinned_runs.verify_history(start(),[event()])

    def test_exported_run_pins_digest_iri_and_complete_record_without_legacy_types(self):
        ttl=export.start_turtle(start())
        self.assertIn('a <https://w3id.org/intigraph/quipu/ns#WorkflowRun>', ttl)
        self.assertNotIn('quechua/ns#WorkflowRun', ttl)
        self.assertIn('<https://w3id.org/intigraph/camayoc/core/ns#sourceKind> "observed"', ttl)
        self.assertIn(pinned_runs.definitions.content_address(dr.digest(RAW)),ttl)
        self.assertIn('definition_digest',ttl)
        self.assertNotIn('http://aegis.gastown.local/ontology/',ttl)

    @unittest.skipUnless(find_spec('rdflib'), 'SPARQL integration requires RDFLib 7')
    def test_one_query_reads_both_start_kinds(self):
        from rdflib import Graph, RDF, URIRef, Literal

        pinned = start()
        plain = {key: pinned[key] for key in ('type', 'state', 'at', 'agent', 'signature', 'definition')}
        plain['run'] = 'r2'
        graph = Graph()
        for record in (plain, pinned):
            graph.parse(data=export.start_turtle(record), format='turtle')
            run = URIRef(export.run_iri(record['run']))
            self.assertEqual(list(graph.objects(run, RDF.type)),
                             [URIRef('https://w3id.org/intigraph/quipu/ns#WorkflowRun')])
            source = URIRef('https://w3id.org/intigraph/camayoc/core/ns#sourceKind')
            self.assertEqual(list(graph.objects(run, source)), [Literal('observed')])
            self.assertEqual(json.loads(graph.value(run, RDF.value, any=False)), record)

        query = Path(__file__).resolve().parents[1] / 'queries' / 'observed-runs.rq'
        rows = [(str(run), str(workflow)) for run, workflow in graph.query(query.read_text())]
        self.assertCountEqual(rows, [
            (export.run_iri('r1'), pinned_runs.definitions.content_address(dr.digest(RAW))),
            (export.run_iri('r2'), export.workflow_iri(plain['definition'])),
        ])

    def test_unsafe_run_identity_refuses(self):
        with self.assertRaisesRegex(dr.DefinitionRefused,'unsafe'):
            pinned_runs.checked({**start(),'run':'bad> <urn:injected'})
