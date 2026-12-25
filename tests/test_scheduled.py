"""Real fixture signatures/outboxes; explicitly mocked remote transport."""
import base64
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from shuttle import export, quipu_client as qc, signing, state, windows
from shuttle.scheduled import ScheduledRefused, ScheduledRunPort
from tests.graph_fixture import RDF, RECORD, parse


@dataclass(frozen=True)
class Scope:
    job: str = 'urn:example:job'
    revision: str = 'revision-1'
    host: str = 'host-a'
    manifest_sha256: str = 'a'*64
    agent: str = 'fixture-agent'
    workflow: str = 'urn:shuttle:workflow:scheduled-job-v1'


class ScheduledPortTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        env = mock.patch.dict(os.environ, {
            'SHUTTLE_KEY_DIR': str(self.base/'keys'),
            'SHUTTLE_ENTITY_NS': 'urn:shuttle:',
            'CAMAYOC_PLANE_NS': 'https://example.test/plane/'})
        env.start()
        self.addCleanup(env.stop)
        self.scope = Scope()
        self.slot = 1792022400
        self.now = self.slot + 1
        signing.load_or_generate(self.scope.agent)
        self.pk = signing.public_key_hex(self.scope.agent)
        self.raw = json.dumps({**asdict(self.scope), 'scheduled_at': self.slot, 'version': 1},
                              sort_keys=True, separators=(',', ':')).encode()
        self.run = 'scheduled-v1-' + base64.urlsafe_b64encode(self.raw).decode().rstrip('=')
        self.facts = {}
        self.posts = []
        self.registration = {'verifier': self.scope.agent, 'pk': self.pk,
                             'workflow': self.scope.workflow, 'scopeIRI': True}
        self.corrupt = False
        self.edit = lambda rows: rows
        self.truncate = False
        self.eligible = True
        self.queries = []
        self.port = ScheduledRunPort(asdict(self.scope), self.base/'runs', host='host-a',
            public_key=self.pk, registration='urn:example:registration',
            identity_graph='urn:example:identity', eligible=lambda *_: self.eligible,
            clock=lambda: self.now, query=self.query)
        patch = mock.patch.object(qc, 'post', side_effect=self.post)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(qc, 'probe_graph_kinds', return_value=[])
        patch.start()
        self.addCleanup(patch.stop)

    def post(self, path, body):
        self.posts.append((path, body))
        if path == '/datasets' and body.get('action') == 'show':
            return {'members': []}
        if path == '/knot':
            triples = sorted(parse(body['turtle']))
            events = {s for s, p, _, _ in triples if p == export.vocabulary.term('inRun')}
            for ev, p, value, iri in triples:
                if ev not in events:
                    continue
                self.assertEqual(windows.window_iri('2026-10'), body['graph'])
                row = {'ev': ev, 'p': p, 'value': value, 'iri': iri,
                       **({} if iri else {'datatype': 'http://www.w3.org/2001/XMLSchema#string'})}
                # An identical write is idempotent; a second value must not hide the first.
                self.assertEqual(row, self.facts.setdefault((ev, p), row))
        return {'ok': True}

    def query(self, query, graph):
        self.queries.append((query, graph))
        if '?verifier' in query:
            self.assertEqual('urn:example:identity', graph)
            rows = [dict(self.registration)]
        else:
            self.assertEqual(windows.window_iri('2026-10'), graph)
            # Every fact of every event in the run, never a chosen set of predicates.
            self.assertRegex(query, r'\?event \?predicate \?raw \} LIMIT 64$')
            rows = self.edit([dict(row) for row in self.facts.values()])
            if self.corrupt and rows:
                rows[-1] = {**rows[-1], 'value': 'tampered'}
        return {'rows': rows, 'count': len(rows), 'truncated': self.truncate}

    def start(self):
        self.port.admit(self.scope, self.slot)
        self.port.started(self.run, self.scope)

    def finish(self, outcome='succeeded', code=0):
        self.now += 1
        result = {'outcome': outcome, 'exit_code': code}
        self.port.finished(self.run, self.scope, result)
        return result

    def test_real_signed_lifecycle_export_exact_readback_and_idempotent_republish(self):
        self.start()
        roots = list((self.base/'runs').iterdir())
        self.assertEqual(1, len(roots))
        recs = state.records(roots[0])
        self.assertEqual(3, len(recs))
        started = recs[-1]
        self.assertTrue(signing.verify_transition(self.pk, started['signature'], export.run_iri(self.run),
            'started', 'queued', 'running', started['at'], self.scope.agent))
        outcome = self.finish()
        self.port.publish(self.run, self.scope, outcome)
        self.assertEqual(20, len(self.facts))
        before = len([x for x in self.posts if x[0] == '/knot'])
        self.port.publish(self.run, self.scope, outcome)
        self.assertEqual(before, len([x for x in self.posts if x[0] == '/knot']))
        self.assertEqual(4, len(state.records(roots[0])))

    def test_actual_cli_protocol_with_real_signing_and_mocked_remote(self):
        import io
        from contextlib import redirect_stdout
        from shuttle import cli, scheduled_cli
        config = {
            'binding': asdict(self.scope), 'host': self.scope.host, 'public_key': self.pk,
            'registration': 'urn:example:registration', 'identity_graph': 'urn:example:identity',
            'state_root': str(self.base/'cli-runs'), 'declaration_graph': 'urn:example:jobs',
            # Deliberately synthetic fixture query; never a production policy.
            'eligibility_query': 'SELECT ?eligible WHERE { ?fixture ?p ?eligible } LIMIT 2',
            'interval_s': 60, 'anchor_s': self.slot, 'effective_from_s': self.slot,
            'max_lateness_s': 90}
        path = self.base/'config.json'
        path.write_text(json.dumps(config))

        def query(text, graph):
            if graph == 'urn:example:jobs':
                return {'rows': [{'eligible': True}], 'count': 1, 'truncated': False}
            return self.query(text, graph)

        def factory(*args, **kwargs):
            return ScheduledRunPort(*args, **kwargs, clock=lambda: self.now)

        for action in ('admit', 'started', 'finished', 'publish'):
            packet = {'scope': asdict(self.scope), 'scheduled_at': self.slot}
            if action != 'admit':
                packet['run'] = self.run
            if action in ('finished', 'publish'):
                packet['outcome'] = {'outcome': 'succeeded', 'exit_code': 0}
            out = io.StringIO()
            with mock.patch.object(qc, 'query', side_effect=query), \
                    mock.patch.object(scheduled_cli, 'ScheduledRunPort', side_effect=factory), \
                    mock.patch('sys.stdin', io.StringIO(json.dumps(packet))), redirect_stdout(out):
                self.assertEqual(0, cli.main(['scheduled', action, '--config', str(path)]))
            self.assertEqual({'action': action, 'result': 'verified'}, json.loads(out.getvalue()))
        self.assertEqual(20, len(self.facts))

    def test_calendar_cli_preserves_real_signing_and_publication(self):
        from datetime import datetime, timezone
        from shuttle import scheduled_cli
        # Reuse the actual four-phase signing/publication driver with only the
        # pinned policy changed. Temporary keys and mocked graph stay explicit.
        original = scheduled_cli._json
        local = datetime.fromtimestamp(self.slot, timezone.utc)

        def calendar(raw):
            value = original(raw)
            if 'interval_s' in value:
                value.pop('interval_s')
                value.update(weekday=local.weekday(), local_time=local.strftime('%H:%M'), timezone='UTC')
            return value

        with mock.patch.object(scheduled_cli, '_json', side_effect=calendar):
            self.test_actual_cli_protocol_with_real_signing_and_mocked_remote()

    def test_cli_malformed_or_oversized_packet_cannot_touch_config_or_graph(self):
        import io
        from shuttle import cli
        for raw in ('{"scope":{},"scope":{}}', '[' + ' ' * 65536 + ']', '{}'):
            with self.subTest(size=len(raw)), mock.patch('sys.stdin', io.StringIO(raw)):
                self.assertEqual(2, cli.main(['scheduled', 'admit', '--config', '/does-not-exist']))
        self.assertEqual([], self.posts)
        self.assertEqual([], self.queries)

    def test_missing_key_never_generates_a_replacement_or_creates_run(self):
        (self.base/'keys'/f'{self.scope.agent}.pk8').unlink()
        with self.assertRaises(signing.SigningError):
            self.port.admit(self.scope, self.slot)
        self.assertFalse((self.base/'runs').exists())
        self.assertFalse(list((self.base/'keys').iterdir()))

    def test_registration_scope_key_ambiguity_and_truncation_refuse(self):
        for field, value in [('workflow', 'urn:example:other'), ('pk', '0'*64),
                             ('verifier', 'other'), ('scopeIRI', False), ('scopeIRI', 1)]:
            with self.subTest(field=field):
                original = self.registration[field]
                self.registration[field] = value
                with self.assertRaises(ScheduledRefused):
                    self.port.admit(self.scope, self.slot)
                self.registration[field] = original
        self.truncate = True
        with self.assertRaises(ScheduledRefused):
            self.port.admit(self.scope, self.slot)

    def test_no_execution_without_admission_or_outside_slot_window(self):
        with self.assertRaises(ScheduledRefused):
            self.port.started(self.run, self.scope)
        self.port.admit(self.scope, self.slot)
        self.now = self.slot + 91
        with self.assertRaises(ScheduledRefused):
            self.port.started(self.run, self.scope)
        self.assertFalse((self.base/'runs').exists())

    def test_existing_run_refuses_and_fsync_failure_is_loud(self):
        self.start()
        with self.assertRaises(FileExistsError):
            self.port.started(self.run, self.scope)

    def test_started_reports_fsync_failure_before_returning_to_executor(self):
        with mock.patch('shuttle.scheduled.os.fsync', side_effect=OSError('fixture fsync failure')):
            with self.assertRaises(OSError):
                self.start()
        root = list((self.base/'runs').iterdir())[0]
        self.assertEqual(3, len(state.records(root)))
        with self.assertRaises(FileExistsError):
            self.port.started(self.run, self.scope)

    def test_registered_key_rotation_after_admission_cannot_sign_started(self):
        self.port.admit(self.scope, self.slot)
        (self.base/'keys'/f'{self.scope.agent}.pk8').unlink()
        signing.load_or_generate(self.scope.agent)  # synthetic replacement only
        with self.assertRaises(ScheduledRefused):
            self.port.started(self.run, self.scope)

    def test_publish_requires_exact_typed_records_and_fresh_registration(self):
        self.start()
        outcome = self.finish('skipped-by-hold')
        self.corrupt = True
        with self.assertRaises(ScheduledRefused):
            self.port.publish(self.run, self.scope, outcome)
        self.corrupt = False
        self.registration['pk'] = '0'*64
        with self.assertRaises(ScheduledRefused):
            self.port.publish(self.run, self.scope, outcome)
        self.registration['pk'] = self.pk
        self.port.publish(self.run, self.scope, outcome)

    def outbox(self):
        return next((self.base/'runs').iterdir())

    def knots(self):
        return sum(path == '/knot' for path, _ in self.posts)

    def refused(self, outcome):
        with self.assertRaisesRegex(ScheduledRefused, 'exact signed transition read-back'):
            self.port.publish(self.run, self.scope, outcome)

    def test_exported_record_is_bound_to_the_outbox_line_of_its_own_event(self):
        self.start()
        self.port.publish(self.run, self.scope, self.finish())
        lines = (self.outbox()/'runs.jsonl').read_text().splitlines()
        self.assertEqual(4, len(lines))
        for seq in (2, 3):
            row = self.facts[(export.event_iri(self.run, seq), RECORD)]
            self.assertEqual((lines[seq], False), (row['value'], row['iri']))

    def test_every_missing_changed_or_unexpected_fact_refuses_then_retry_recovers(self):
        self.start()
        outcome = self.finish()
        self.port.publish(self.run, self.scope, outcome)
        sent, records = self.knots(), state.records(self.outbox())
        first, last = (export.event_iri(self.run, seq) for seq in (2, 3))
        string = self.facts[(first, RECORD)]['datatype']

        def swap(rows):
            values = {row['ev']: row['value'] for row in rows if row['p'] == RECORD}
            other = {first: last, last: first}
            return [{**row, 'value': values[other[row['ev']]]} if row['p'] == RECORD else row
                    for row in rows]

        def record(**changes):
            value = {**records[3], **changes}
            return lambda rows: [{**row, 'value': json.dumps(value, sort_keys=True)}
                if (row['ev'], row['p']) == (last, RECORD) else row for row in rows]

        def extra(ev, p, value):
            return lambda rows: [*rows, {'ev': ev, 'p': p, 'value': value, 'iri': False,
                                         'datatype': string}]

        edits = {
            'records swapped between events': swap,
            'record changed': record(to='failed'),
            'record gained a field': record(note='x'),
            'second record on an event': extra(last, RECORD, '{}'),
            'unknown predicate': extra(last, 'urn:example:unexpected', 'x'),
            'second state': extra(last, export.vocabulary.term('toState'), 'failed'),
            'extra event in the run': extra(export.event_iri(self.run, 4), RECORD, '{}'),
            'no facts': lambda rows: []}
        for ev, p in self.facts:
            def each(change, ev=ev, p=p):
                return lambda rows: [new for row in rows for new in
                                     (change(row) if (row['ev'], row['p']) == (ev, p) else [row])]
            name = f'{ev[-1]} {p}'
            edits[f'missing {name}'] = each(lambda row: [])
            edits[f'changed {name}'] = each(lambda row: [{**row, 'value': row['value'] + 'x'}])
            edits[f'duplicate {name}'] = each(lambda row: [row, row])
            edits[f'retyped {name}'] = each(lambda row: [
                {**row, 'iri': False, 'datatype': string} if row['iri'] else
                {**row, 'datatype': 'http://www.w3.org/2001/XMLSchema#integer'}])
        self.assertEqual(8 + 4 * 20, len(edits))
        for name, edit in edits.items():
            with self.subTest(name):
                self.edit = edit
                self.refused(outcome)
        self.edit = lambda rows: rows
        self.port.publish(self.run, self.scope, outcome)
        self.assertEqual((sent, 4, records),
                         (self.knots(), state.watermark(self.outbox()), state.records(self.outbox())))

    def test_first_refusal_lands_the_watermark_and_retry_only_reads(self):
        self.start()
        outcome = self.finish()
        self.edit = lambda rows: [row for row in rows if row['p'] != RECORD]
        self.assertEqual(0, state.watermark(self.outbox()))
        self.refused(outcome)
        self.assertEqual(4, state.watermark(self.outbox()))
        sent = self.knots()
        self.refused(outcome)  # an unchanged graph stays refused
        self.edit = lambda rows: rows
        self.port.publish(self.run, self.scope, outcome)
        self.assertEqual((sent, 4), (self.knots(), state.watermark(self.outbox())))

    def test_outage_before_the_terminal_event_keeps_the_watermark_and_resumes(self):
        self.start()
        outcome = self.finish()
        terminal = f'<{export.event_iri(self.run, 3)}> a '

        def outage(path, body):
            if path == '/knot' and terminal in body['turtle']:
                raise qc.QuipuUnreachable('fixture outage')
            return self.post(path, body)

        with mock.patch.object(qc, 'post', side_effect=outage), \
                self.assertRaises(qc.QuipuUnreachable):
            self.port.publish(self.run, self.scope, outcome)
        self.assertEqual((3, 10), (state.watermark(self.outbox()), len(self.facts)))
        self.port.publish(self.run, self.scope, outcome)
        self.assertEqual((4, 20), (state.watermark(self.outbox()), len(self.facts)))
        self.assertEqual(4, len(state.records(self.outbox())))

    def test_unsigned_field_in_the_local_transition_refuses_before_export(self):
        self.start()
        outcome = self.finish()
        log = self.outbox()/'runs.jsonl'
        original = log.read_text()
        for change in ({'note': 'unsigned'}, {'type': 'define'}):
            with self.subTest(change=change):
                lines = original.splitlines()
                lines[3] = json.dumps({**json.loads(lines[3]), **change}, sort_keys=True)
                log.write_text('\n'.join(lines) + '\n')
                with self.assertRaisesRegex(ScheduledRefused, 'local transition'):
                    self.port.publish(self.run, self.scope, outcome)
                self.assertEqual((0, {}), (self.knots(), self.facts))
        log.write_text(original)
        self.port.publish(self.run, self.scope, outcome)

    def test_failed_and_hold_are_real_distinct_signed_terminals(self):
        self.start()
        outcome = self.finish('failed', 7)
        root = list((self.base/'runs').iterdir())[0]
        terminal = state.records(root)[-1]
        self.assertEqual('failed', terminal['to'])
        self.assertTrue(signing.verify_transition(self.pk, terminal['signature'], export.run_iri(self.run),
            'failed', 'running', 'failed', terminal['at'], self.scope.agent))
        self.port.publish(self.run, self.scope, outcome)

    def test_real_port_caps_scope_and_run_before_execution(self):
        binding = asdict(self.scope)
        binding['job'] = 'urn:example:' + 'x'*512
        with self.assertRaises(ScheduledRefused):
            ScheduledRunPort(binding, self.base/'oversized', host='host-a',
                public_key=self.pk, registration='urn:example:registration',
                identity_graph='urn:example:identity', eligible=lambda *_: True)
        self.port.admit(self.scope, self.slot)
        with self.assertRaises(ScheduledRefused):
            self.port.started('scheduled-v1-' + 'x'*2048, self.scope)
        self.assertFalse((self.base/'runs').exists())

    def test_eligibility_and_scope_mismatch_refuse(self):
        self.eligible = None
        with self.assertRaises(ScheduledRefused):
            self.port.admit(self.scope, self.slot)
        from dataclasses import replace
        with self.assertRaises(ScheduledRefused):
            self.port.admit(replace(self.scope, host='host-b'), self.slot)
