"""Pin-aware verification and export never substitute local same-name content."""
import unittest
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
        self.assertIn(pinned_runs.RUN,ttl)
        self.assertIn(pinned_runs.definitions.content_address(dr.digest(RAW)),ttl)
        self.assertIn('definition_digest',ttl)
        self.assertNotIn('http://aegis.gastown.local/ontology/',ttl)

    def test_unsafe_run_identity_refuses(self):
        with self.assertRaisesRegex(dr.DefinitionRefused,'unsafe'):
            pinned_runs.checked({**start(),'run':'bad> <urn:injected'})
