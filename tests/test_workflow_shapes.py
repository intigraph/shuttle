"""Exercise the proposed run and transition admission rules together."""
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from shuttle import export, pinned_runs, vocabulary
from test_pinned_history import RAW, start

if find_spec('pyshacl'):
    from pyshacl import validate
    from rdflib import Graph, Namespace, RDF, URIRef

    CORE = Namespace(vocabulary.CORE)


@unittest.skipUnless(find_spec('pyshacl'), 'SHACL integration requires pySHACL')
class WorkflowShapeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = Path(__file__).resolve().parents[1] / 'docs' / 'workflow-shapes'
        cls.shapes = Graph()
        for name in ('run', 'transition'):
            cls.shapes.parse(directory / f'{name}.shapes.ttl')

    def check_graph(self, graph, expected=True):
        conforms, _, report = validate(graph, shacl_graph=self.shapes)
        self.assertEqual(conforms, expected, report)

    def run_graph(self, record):
        with patch.object(pinned_runs.definitions, 'resolve', return_value=RAW):
            graph = Graph().parse(data=export.start_turtle(record), format='turtle')
        run = URIRef(export.run_iri(record['run']))
        definition = graph.value(run, CORE.runOf)
        cls = ('https://w3id.org/intigraph/quechua/ns#' if 'definition_digest' in record
               else vocabulary.QUIPU)
        graph.add((definition, RDF.type, URIRef(cls + 'WorkflowDefinition')))
        return graph

    def test_pinned_start_requires_each_piece_of_evidence(self):
        record = start()
        graph = self.run_graph(record)
        self.check_graph(graph)
        for predicate in (CORE.signature, RDF.value, CORE.sourceKind):
            with self.subTest(predicate=predicate):
                incomplete = self.run_graph(record)
                incomplete.remove((URIRef(export.run_iri(record["run"])), predicate, None))
                self.check_graph(incomplete, False)

    def test_uppercase_digest_address_is_treated_as_unpinned(self):
        record = start()
        graph = self.run_graph(record)
        run = URIRef(export.run_iri(record['run']))
        definition = graph.value(run, CORE.runOf)
        malformed = URIRef('urn:shuttle:definition:sha256:' + 'A' * 64)
        graph.add((malformed, RDF.type, graph.value(definition, RDF.type)))
        graph.set((run, CORE.runOf, malformed))
        graph.remove((run, CORE.signature, None))
        graph.remove((run, RDF.value, None))
        self.check_graph(graph)

    def test_ordinary_starts(self):
        record = start()
        plain = {k: record[k] for k in ('type', 'run', 'definition', 'state', 'at', 'agent')}
        self.check_graph(self.run_graph(plain))
        self.check_graph(self.run_graph(dict(plain, signature=record['signature'])))

    def test_camayoc_finished_run_without_signature_or_record(self):
        self.check_graph(Graph().parse(data=vocabulary.prefixes() + """
            <urn:workflow:example> a qp:WorkflowDefinition .
            <urn:run:finished> a qp:WorkflowRun ;
                core:runOf <urn:workflow:example> ;
                core:sourceKind "observed" ;
                core:createdAt "2026-01-01T00:00:00Z" ;
                core:currentState "finished" .
        """, format='turtle'))

    def test_only_pinned_transition_requires_signature(self):
        for pinned in (False, True):
            with self.subTest(pinned=pinned):
                record = start()
                if not pinned:
                    del record['definition_digest']
                graph = self.run_graph(record)
                transition = {**record, 'type': 'transition', 'step': 'verify',
                              'from': record['state'], 'to': 'verified'}
                graph.parse(data=export.transition_turtle(transition, 1), format='turtle')
                self.check_graph(graph)
                event = URIRef(export.event_iri(record['run'], 1))
                graph.remove((event, CORE.signature, None))
                self.check_graph(graph, expected=not pinned)
