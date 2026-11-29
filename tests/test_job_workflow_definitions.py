"""Every published example edge and illegal move; all signatures checked."""
import json
from pathlib import Path
import unittest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from shuttle import definition_record as dr, model, signing


class JobWorkflowDefinitions(unittest.TestCase):
    def test_every_edge_legal_and_every_other_step_refused_with_signature_control(self):
        root=Path(__file__).resolve().parents[1]/'examples'
        key=Ed25519PrivateKey.generate() # private fixture, memory-only, never registered
        pk=key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw).hex()
        for path in sorted(root.glob('st-*.json')):
            raw=dr.decode(path.read_text());dr.digest(raw);definition=model.parse_definition(raw)
            reachable={definition.initial}
            for _ in range(len(definition.transitions)):
                reachable|={t.to_state for t in definition.transitions if t.from_state in reachable}
            self.assertEqual(definition.states(),reachable,path.name)
            for edge in definition.transitions:
                with self.subTest(definition=definition.name,edge=edge):
                    self.assertEqual(edge.to_state,model.validate_advance(definition,edge.from_state,edge.step))
                    fields=('urn:test:run',edge.step,edge.from_state,edge.to_state,'2026-11-29T22:00:00Z','fixture')
                    sig=key.sign(signing.transition_message(*fields)).hex()
                    self.assertTrue(signing.verify_transition(pk,sig,*fields))
                    changed=(*fields[:3],fields[3]+'-tampered',*fields[4:])
                    self.assertFalse(signing.verify_transition(pk,sig,*changed))
            steps={t.step for t in definition.transitions}|{'illegal-unknown-step'}
            for state in definition.states():
                legal={t.step for t in definition.transitions if t.from_state==state}
                for step in steps-legal:
                    with self.subTest(state=state,step=step),self.assertRaises(model.WorkflowError):
                        model.validate_advance(definition,state,step)
