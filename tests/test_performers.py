"""Performer metadata, immutable review versions and focus binding controls."""
import copy
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from shuttle import cli, definition_record as dr, definitions, model, state
import test_definitions
import test_published_runs

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
V1 = dr.decode((EXAMPLES / 'st-ephemeral-review-v1.json').read_text())
V2 = dr.decode((EXAMPLES / 'st-ephemeral-review-v2.json').read_text())
V1_DIGEST = 'ae7a36007fd10a06aaa344efd60e0ec3d56e4298027f9aeb88add3e390807969'


class PerformerRegistryTests(test_definitions.RegistryTests):
    def read(self, query, *, graph=None):
        if 'SELECT ?known' in query:
            return {'rows': [{'known': 'AgentType'}], 'truncated': False}
        return super().read(query, graph=graph)

    def test_review_versions_resolve_unchanged_and_performer_round_trips(self):
        self.assertEqual(V1_DIGEST, dr.digest(V1))
        for raw in (V1, V2):
            definitions.publish(raw, at='2026-12-02T21:00:00Z', actor='test')
        self.assertEqual(V1, definitions.resolve(V1['name'], '1', V1_DIGEST))
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(0, cli.main(['definition', V2['name'], '--version', '2']))
        resolved = json.loads(output.getvalue())
        self.assertEqual(V2, resolved['definition'])
        self.assertEqual(dr.digest(V2), resolved['digest'])
        edge = model.parse_definition(resolved['definition']).transitions[0]
        self.assertEqual(('review', 'st:review'), (edge.step, edge.performer))
        self.assertIsNone(model.parse_definition(V1).transitions[0].performer)
        changed = copy.deepcopy(V2)
        changed['transitions'][0]['performer'] = 'st:other'
        self.assertNotEqual(dr.digest(V2), dr.digest(changed))
        with self.assertRaises(dr.DefinitionRefused):
            dr.pin(changed, dr.digest(V2), {'focus': 'urn:pr:42'})

    def test_malformed_performers_refuse(self):
        for value in (None, '', 'review', [], {}, 42, 'urn:bad>injection', 'st:two words', 'st:a\x00'):
            raw = copy.deepcopy(V2)
            raw['transitions'][0]['performer'] = value
            with self.subTest(value=value), self.assertRaises(model.WorkflowError):
                model.parse_definition(raw)
            with self.assertRaises(dr.DefinitionRefused):
                dr.digest(raw)

    def test_unknown_incomplete_or_malformed_registry_refuses_before_write(self):
        for reply in ({'rows': [], 'truncated': False}, {},
                      {'rows': [{'known': 'AgentType'}], 'truncated': True},
                      {'rows': [{'known': 'Other'}], 'truncated': False}):
            with patch.object(definitions.qc, 'query', return_value=reply):
                with self.assertRaisesRegex(dr.DefinitionRefused, 'proven AgentType'):
                    definitions.publish(V2, at='now', actor='test')
        self.assertEqual([], self.posts)

    def test_performer_check_validates_before_querying(self):
        for value in ('urn:bad>injection', 'st:two words', None, [], {}, 42):
            raw = copy.deepcopy(V2)
            raw['transitions'][0]['performer'] = value
            with self.subTest(value=value), patch.object(definitions.qc, 'query') as query:
                with self.assertRaisesRegex(model.WorkflowError, 'absolute AgentType IRI'):
                    definitions.check_performers(raw)
                query.assert_not_called()

    def test_stored_malformed_performer_refuses_resolution_before_agent_query(self):
        raw = copy.deepcopy(V2)
        raw['transitions'][0]['performer'] = (
            'urn:bad> a <' + definitions.AGENT_TYPE
            + '> } UNION { BIND("AgentType" AS ?known) } #'
        )
        self.records[definitions.address(raw['name'], raw['version'])] = [json.dumps(raw)]
        with patch.object(definitions.qc, 'query', wraps=self.read) as query:
            with self.assertRaisesRegex(dr.DefinitionRefused, 'valid finite workflow JSON'):
                definitions.resolve(raw['name'], raw['version'])
        self.assertEqual(1, query.call_count)
        self.assertNotIn('SELECT ?known', query.call_args.args[0])

    def test_unknown_performer_refuses_resolution_and_offline_is_not_absence(self):
        definitions.publish(V2, at='now', actor='test')
        read = self.read
        def unknown(query, **kwargs):
            return {'rows': [], 'truncated': False} if 'SELECT ?known' in query else read(query, **kwargs)
        with patch.object(definitions.qc, 'query', side_effect=unknown):
            with self.assertRaisesRegex(dr.DefinitionRefused, 'proven AgentType'):
                definitions.resolve(V2['name'], '2')
        with patch.object(definitions.qc, 'query', side_effect=definitions.qc.QuipuUnreachable('offline')):
            with self.assertRaises(definitions.qc.QuipuUnreachable):
                definitions.check_performers(V2)


class PerformerRunTests(test_published_runs.PublishedRunTests):
    def test_review_focus_binding_survives_start_and_advance(self):
        with patch.object(definitions, 'resolve', return_value=V2):
            self.assertEqual(0, self.run_cli('start', V2['name'], 'review-run', '--version', '2',
                                          '--agent', 'test', '--with', 'focus=urn:pr:42'))
            start = state.records()[0]
            self.assertEqual({'focus': 'urn:pr:42'}, start['parameters'])
            self.assertEqual(dr.digest(V2), start['definition_digest'])
            self.assertEqual(0, self.run_cli('advance', 'review-run', '--step', 'review', '--agent', 'test'))
            self.assertEqual('claimed', cli._run_state(*cli._index(), 'review-run')[2])
