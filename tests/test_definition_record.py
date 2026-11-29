"""Phase-one digest/pin contract, including negative controls."""
import copy
import unittest
from shuttle import definition_record as dr


RAW = {'name': 'code-change', 'version': '1', 'initial': 'authored',
       'terminal': ['verified'], 'parameters': {'change': 'urn:class:PullRequest'},
       'transitions': [{'step': 'verify', 'from': 'authored', 'to': 'verified'}]}


class DefinitionRecordTests(unittest.TestCase):
    def test_canonical_digest_is_independent_of_member_order_and_format(self):
        reversed_members = dict(reversed(list(RAW.items())))
        self.assertEqual(dr.digest(RAW), dr.digest(reversed_members))
        self.assertEqual(RAW, dr.decode(dr.canonical(RAW)))
        self.assertEqual(64, len(dr.digest(RAW)))

    def test_every_content_field_changes_the_digest_including_extensions(self):
        for field, replacement in [('name', 'other'), ('version', '2'),
                                   ('terminal', ['verified', 'rejected']),
                                   ('parameters', {}), ('performer', 'reviewer')]:
            raw = {**RAW, field: replacement}
            self.assertNotEqual(dr.digest(RAW), dr.digest(raw), field)
        changed = copy.deepcopy(RAW)
        changed['transitions'][0]['step'] = 'different'
        self.assertNotEqual(dr.digest(RAW), dr.digest(changed))

    def test_run_pin_records_digest_version_and_entity_parameters(self):
        expected = dr.digest(RAW)
        pin = dr.pin(RAW, expected, {'change': 'https://example.org/pulls/1'})
        self.assertEqual(expected, pin['definition_digest'])
        self.assertEqual('1', pin['definition_version'])
        self.assertEqual({'change': 'https://example.org/pulls/1'}, pin['parameters'])

    def test_altered_definition_refuses_the_same_pinned_digest(self):
        # Red control: removing the equality check makes this test fail.
        with self.assertRaisesRegex(dr.DefinitionRefused, 'pinned digest mismatch'):
            dr.pin({**RAW, 'version': '2'}, dr.digest(RAW), {'change': 'urn:change:1'})

    def test_refuses_unknown_missing_and_non_iri_parameters(self):
        for supplied in ({}, {'change': 'not-an-iri'}, {'change': 'urn:ok', 'extra': 'urn:no'},
                         {'change': 'urn:bad|injection'}, {'change': 1}):
            with self.subTest(supplied=supplied), self.assertRaises(dr.DefinitionRefused):
                dr.pin(RAW, dr.digest(RAW), supplied)

    def test_refuses_ambiguous_nonfinite_and_oversized_json(self):
        for text in ('{"name":"one","name":"two"}', '{"a":NaN}', '[]',
                     '{"a":"' + 'x' * dr.MAX_DEFINITION_BYTES + '"}'):
            with self.subTest(text=text[:30]), self.assertRaises(dr.DefinitionRefused):
                dr.decode(text)

    def test_missing_version_unsafe_name_and_invalid_workflow_refuse(self):
        for raw in ({k:v for k,v in RAW.items() if k != 'version'}, {**RAW, 'name':'../escape'},
                    {**RAW, 'transitions':[]}, {**RAW, 'extension':float('inf')},
                    {**RAW, 'parameters': {'change': 'local-class'}}):
            with self.subTest(raw=raw), self.assertRaises(dr.DefinitionRefused):
                dr.canonical(raw)

    def test_bad_digest_refuses(self):
        for value in ('', 'A'*64, '0'*63, '../x', None):
            with self.subTest(value=value), self.assertRaises(dr.DefinitionRefused):
                dr.checked_digest(value)
