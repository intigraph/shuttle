"""The drain under termination, refusal and outage: no evidence lost, no skip."""
import io
import json
import signal
import subprocess
import sys
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from shuttle import cli, definition_record as dr, quipu_client as qc, state
from tests.export_fixture import AGENT, DEFINITION, OutboxCase

REPO = Path(__file__).resolve().parents[1]
DRAIN = ('--require-existing-keys', 'export')


class DrainCase(OutboxCase):
    def drain(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main([*DRAIN, *extra])
        return code, out.getvalue(), err.getvalue()

    def reset(self):
        for name in ('quarantine.jsonl', 'export-watermark.json'):
            (self.root / name).unlink(missing_ok=True)
        self.store.posts.clear()


class Termination(DrainCase):
    def terminate_during(self, run, how):
        reached, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def script(path, body):
            if path == '/knot' and f'run:{run}>' in body['turtle']:
                reached.set()
                release.wait(20)
        self.store.script = script
        child = subprocess.Popen(
            [sys.executable, '-c', 'import sys; from shuttle import cli; sys.exit(cli.main(sys.argv[1:]))',
             *DRAIN], cwd=REPO, env=self.environ, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.assertTrue(reached.wait(20), 'the drain never reached the blocking record')
        finally:
            child.send_signal(how)
            self.assertEqual(-how, child.wait(20))
        release.set()
        self.store.script = lambda path, body: None

    def test_terminated_drain_has_evidence_for_every_record_behind_the_watermark(self):
        for how in (signal.SIGTERM, signal.SIGKILL):
            with self.subTest(how=how):
                self.reset()
                self.environ['SHUTTLE_LEGACY_UNSIGNED_BEFORE'] = '4'
                self.write_log([DEFINITION, *(self.start(f'old{i}', signed=False) for i in range(3)),
                                self.start('blocked'), self.start('later')])
                self.terminate_during('blocked', how)
                self.assertEqual(4, state.watermark(self.root))
                self.assertEqual([1, 2, 3], self.seqs())
                self.store.posts.clear()
                self.assertEqual(0, self.drain()[0])
                self.assertEqual(6, state.watermark(self.root))
                self.assertEqual([1, 2, 3], self.seqs())
                self.assertEqual(['blocked', 'later'], self.store.runs())


class Outage(DrainCase):
    def test_access_refusal_and_outage_stop_without_advancing_or_resending(self):
        for reply in ((401, {'error': 'no'}), (403, {'error': 'no'}), (500, {}), (503, {}),
                      (429, {}), (408, {}), 'drop', b'<html>login</html>', b''):
            with self.subTest(reply=reply):
                self.reset()
                self.write_log([DEFINITION, self.start('good'), self.start('hit'), self.start('later')])
                self.store.script = lambda path, body: (
                    reply if path == '/knot' and 'run:hit>' in body['turtle'] else None)
                code, _, err = self.drain()
                self.assertEqual(2, code)
                self.assertEqual(2, state.watermark(self.root))
                self.assertEqual([], self.seqs())
                self.assertEqual(['good', 'hit'], self.store.runs())
                self.assertIn('record 2', err)

    def test_a_refusal_of_the_record_is_skipped_but_a_store_fault_with_the_same_status_is_not(self):
        cases = (((200, {'conforms': False, 'violations': 1}), 1, 4),
                 ((400, {'error': 'x', 'reason_code': 'invalid_value'}), 1, 4),
                 ((400, {'error': 'x', 'reason_code': 'request_failed'}), 2, 2),
                 ((400, {'error': 'x', 'reason_code': 'cannot_verify'}), 2, 2),
                 ((400, {'error': 'x', 'reason_code': 'unknown_graph'}), 2, 2),
                 ((400, {}), 2, 2),
                 ((409, {'error': 'x'}), 2, 2),
                 ((200, {'tx_id': 1}), 2, 2))
        for reply, code, mark in cases:
            with self.subTest(reply=reply):
                self.reset()
                self.write_log([DEFINITION, self.start('good'), self.start('hit'), self.start('later')])
                self.store.script = lambda path, body: (
                    reply if path == '/knot' and 'run:hit>' in body['turtle'] else None)
                self.assertEqual(code, self.drain()[0])
                self.assertEqual(mark, state.watermark(self.root))
                self.assertEqual([2] if code == 1 else [], self.seqs())
                if code == 1:
                    self.assertEqual('export-failed', state.quarantine(self.root)[0]['reason'])

    def test_an_unreadable_open_dataset_is_never_written_back_as_empty(self):
        for reply in ((401, {}), (503, {}), 'drop', b''):
            with self.subTest(reply=reply):
                self.reset()
                self.write_log([DEFINITION])
                self.store.script = lambda path, body: (
                    reply if path == '/datasets' and body['action'] == 'show' else None)
                self.assertEqual(2, self.drain()[0])
                self.assertFalse([b for p, b in self.store.posts
                                  if p == '/datasets' and b['action'] != 'show'])

    def test_a_refused_window_setup_stops_instead_of_skipping_the_month(self):
        self.write_log([DEFINITION, self.start('r')])
        self.store.script = lambda path, body: (
            (400, {'error': 'x'}) if path == '/graph/create' else None)
        self.assertEqual(2, self.drain()[0])
        self.assertEqual((0, []), (state.watermark(self.root), self.seqs()))

    def test_a_store_that_is_gone_or_refuses_the_probe_stops_the_run(self):
        self.write_log([DEFINITION])
        self.store.script = lambda path, body: (401, {})
        self.assertEqual(2, self.drain()[0])
        self.assertEqual([('/graphs', None)], self.store.posts)
        self.store.close()
        self.assertEqual(2, self.drain()[0])
        self.assertEqual(0, state.watermark(self.root))

    def test_a_missing_key_stops_and_no_key_is_minted_even_without_the_strict_flag(self):
        self.write_log([DEFINITION, self.start('r')])
        key = self.home / 'keys' / f'{AGENT}.pk8'
        key.unlink()
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(2, cli.main(['export']))
        self.assertIn('signing-key-unavailable', err.getvalue())
        self.assertFalse(key.exists())
        self.assertEqual((1, []), (state.watermark(self.root), self.seqs()))


class Evidence(DrainCase):
    def refuse(self, *runs):
        self.store.script = lambda path, body: (
            (200, {'conforms': False, 'violations': 1}) if path == '/knot' and any(
                f'run:{r}>' in body['turtle'] for r in runs) else None)

    def test_a_crash_between_evidence_and_watermark_neither_repeats_nor_resends(self):
        self.write_log([DEFINITION, self.start('bad'), self.start('later')])
        self.refuse('bad')
        advance = state.advance_watermark

        def crash(count, root=None):
            if count == 2:
                raise KeyboardInterrupt
            advance(count, root)
        with mock.patch.object(state, 'advance_watermark', crash), self.assertRaises(KeyboardInterrupt):
            self.drain()
        self.assertEqual((1, [1]), (state.watermark(self.root), self.seqs()))
        self.store.posts.clear()
        code, _, err = self.drain()
        self.assertEqual(1, code, 'the interrupted run never reported it')
        self.assertIn('seq 1 start bad', err)
        self.assertEqual((3, [1]), (state.watermark(self.root), self.seqs()))
        self.assertEqual(['later'], self.store.runs())

    def test_evidence_is_fsynced_before_the_watermark_moves(self):
        import os
        self.write_log([DEFINITION, self.start('bad')])
        self.refuse('bad')
        events, fsync, advance = [], os.fsync, state.advance_watermark

        def record_fsync(fd):
            events.append(Path(os.readlink(f'/proc/self/fd/{fd}')).name)
            fsync(fd)

        def record_advance(count, root=None):
            events.append(count)
            advance(count, root)
        with mock.patch.object(os, 'fsync', record_fsync), \
                mock.patch.object(state, 'advance_watermark', record_advance):
            self.drain()
        between = events[events.index(1) + 1:events.index(2)]
        self.assertIn('quarantine.jsonl', between)
        self.assertIn(self.root.name, between[between.index('quarantine.jsonl'):])

    def test_a_failed_evidence_write_stops_in_front_of_the_record(self):
        self.write_log([DEFINITION, self.start('bad')])
        self.refuse('bad')
        with mock.patch.object(state, '_append_durably', side_effect=OSError(28, 'no space')):
            self.assertEqual(2, self.drain()[0])
        self.assertEqual(1, state.watermark(self.root))

    def test_a_torn_last_line_is_set_aside_and_whole_entries_keep_their_bytes(self):
        whole = json.dumps({'seq': 0, 'type': 'define', 'run': 'triage', 'at': DEFINITION['at'],
                            'reason': 'export-failed', 'error': 'earlier'}) + '\n'
        path = self.root / 'quarantine.jsonl'
        for tail in ('{"seq": 1, "ru', json.dumps({'seq': 1, 'type': 'start', 'run': 'bad',
                                                 'at': DEFINITION['at'], 'reason': 'export-failed',
                                                 'error': 'whole'})):
            with self.subTest(tail=tail):
                self.reset()
                self.write_log([DEFINITION, self.start('bad')])
                state.advance_watermark(1, self.root)
                path.write_text(whole + tail)
                self.refuse('bad')
                self.assertEqual(1, self.drain()[0])
                self.assertTrue(path.read_text().startswith(whole))
                self.assertEqual([0, 1], self.seqs())
                [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual('{"seq": 1, "ru\n', (self.root / 'quarantine.jsonl.torn').read_text())

    def test_evidence_about_another_log_refuses(self):
        self.write_log([DEFINITION, self.start('r')])
        state.record_quarantine([{'seq': 1, 'type': 'start', 'run': 'other', 'at': 'x',
                                  'reason': 'export-failed', 'error': ''}], self.root)
        self.assertEqual(2, self.drain()[0])
        self.assertEqual(0, state.watermark(self.root))

    def test_a_second_drain_refuses_while_one_runs(self):
        self.write_log([DEFINITION])
        with state.drain_lock(self.root):
            self.assertEqual(2, self.drain()[0])
        self.assertEqual([], self.store.posts)


class Signatures(DrainCase):
    def reasons(self, *extra):
        self.drain(*extra)
        return {q['seq']: q['reason'] for q in state.quarantine(self.root)}

    def test_only_unsigned_starts_below_the_declared_cutoff_are_legacy(self):
        log = [DEFINITION, self.start('a', signed=False), self.start('b'),
               self.start('c', signed=False), {**self.start('d'), 'signature': 'zz'},
               {**self.start('e'), 'state': 'claimed'}]
        bad = {4: 'signature-unverified', 5: 'signature-unverified'}
        for extra, env, first, third in (
                ((), '', 'signature-unverified', 'signature-unverified'),
                (('--legacy-unsigned-before', '3'), '', 'legacy-unsigned-start', 'signature-unverified'),
                ((), '3', 'legacy-unsigned-start', 'signature-unverified'),
                (('--legacy-unsigned-before', '4'), '3', 'legacy-unsigned-start', 'legacy-unsigned-start')):
            with self.subTest(extra=extra, env=env):
                self.reset()
                self.write_log(log)
                with mock.patch.dict('os.environ', {'SHUTTLE_LEGACY_UNSIGNED_BEFORE': env}):
                    self.assertEqual({1: first, 3: third, **bad}, self.reasons(*extra))
                self.assertEqual(['b'], self.store.runs(), 'nothing unverified is posted')
                self.assertEqual(6, state.watermark(self.root))

    def test_an_invalid_cutoff_refuses_before_any_record(self):
        self.write_log([DEFINITION, self.start('a', signed=False)])
        for value in ('3', '-1', 'x', '1.0', '2026-01-01'):
            with self.subTest(value=value):
                self.assertEqual(2, self.drain(f'--legacy-unsigned-before={value}')[0])
        self.assertEqual((0, []), (state.watermark(self.root), self.seqs()))

    def test_a_transition_whose_signature_is_not_hex_is_quarantined_not_blocking(self):
        event = {'type': 'transition', 'run': 'r', 'definition': 'triage', 'window': '2026-08',
                 'step': 'claim', 'from': 'open', 'to': 'claimed', 'at': DEFINITION['at'],
                 'agent': AGENT, 'signature': 'not hex'}
        self.write_log([DEFINITION, self.start('r'), event, {**event, 'agent': '../x'},
                        {k: v for k, v in event.items() if k != 'signature'}])
        self.assertEqual({2: 'signature-unverified', 3: 'signature-unverified',
                          4: 'signature-unverified'}, self.reasons())
        self.assertEqual(5, state.watermark(self.root))

    def test_a_record_the_store_could_not_parse_is_refused_locally(self):
        self.write_log([DEFINITION, self.start('has space'), {'type': 'mystery', 'at': 'x'},
                        {**DEFINITION, 'name': 'bad name'}])
        self.assertEqual(dict.fromkeys((1, 2, 3), 'export-failed'), self.reasons())
        self.assertEqual([], self.store.runs())

    def test_a_pinned_definition_is_missing_only_when_the_registry_says_so(self):
        raw = {k: v for k, v in DEFINITION.items() if k not in ('type', 'at')} | {'version': '1'}
        rec = {**self.start('p'), 'definition': 'triage', **dr.pin(raw, dr.digest(raw), {})}
        for reply, code, mark, reasons in (
                ((200, {'rows': [], 'truncated': False}), 1, 1, {0: 'export-failed'}),
                ((200, {'rows': [], 'truncated': True}), 2, 0, {}),
                ((400, {'error': 'query'}), 2, 0, {})):
            with self.subTest(reply=reply):
                self.reset()
                self.write_log([rec])
                self.store.script = lambda path, body: reply if path == '/query' else None
                self.assertEqual(code, self.drain()[0])
                self.assertEqual(mark, state.watermark(self.root))
                self.assertEqual(reasons, {q['seq']: q['reason'] for q in state.quarantine(self.root)})


class Bounds(DrainCase):
    def test_record_bound_splits_the_log_into_runs_without_gap_or_repeat(self):
        names = [f'r{i}' for i in range(6)]
        self.write_log([DEFINITION, *map(self.start, names)])
        marks = []
        for _ in range(4):
            code, out, _ = self.drain('--max-records', '3')
            self.assertEqual(0, code)
            marks.append(state.watermark(self.root))
        self.assertEqual([3, 6, 7, 7], marks)
        self.assertNotIn('bound', out)
        self.assertEqual(names, self.store.runs())

    def test_time_bound_ends_a_slow_run_cleanly_and_the_next_one_continues(self):
        names = [f'r{i}' for i in range(12)]
        self.write_log([DEFINITION, *map(self.start, names)])
        now = [0.0]

        def slow(path, body):
            now[0] += 100
        self.store.script = slow
        with mock.patch.object(qc, 'clock', lambda: now[0]):
            code, out, err = self.drain()
            first = state.watermark(self.root)
            self.assertEqual((0, ''), (code, err))
            self.assertIn('time bound', out)
            self.assertTrue(1200 <= now[0] <= 1300, 'at most one request past the bound')
            self.assertTrue(0 < first < 13)
            self.drain()
        self.assertEqual(13, state.watermark(self.root))
        self.assertEqual(names, self.store.runs())

    def test_a_run_that_cannot_finish_one_record_in_its_time_says_so(self):
        self.write_log([DEFINITION])
        now = [0.0]

        def slow(path, body):
            now[0] += 100
        self.store.script = slow
        with mock.patch.object(qc, 'clock', lambda: now[0]):
            for extra in ((), ('--strict',)):
                now[0] = 0.0
                self.assertEqual(2, self.drain('--max-seconds', '150', *extra)[0])
        self.assertEqual(0, state.watermark(self.root))

    def test_a_request_that_drips_for_ever_is_cut_off_and_stops_the_run(self):
        self.write_log([DEFINITION, self.start('slow'), self.start('later')])
        self.store.script = lambda path, body: (
            'drip' if path == '/knot' and 'run:slow>' in body['turtle'] else None)
        before = signal.getsignal(signal.SIGALRM)
        began = time.monotonic()
        with mock.patch.object(qc, 'REQUEST_TIMEOUT_S', 0.5):
            code, _, err = self.drain()
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(2, code)
        self.assertIn('uncertain-response', err)
        self.assertEqual((1, [], ['slow']), (state.watermark(self.root), self.seqs(), self.store.runs()))
        self.assertEqual(before, signal.getsignal(signal.SIGALRM))
        self.assertEqual((0.0, 0.0), signal.getitimer(signal.ITIMER_REAL))

    def test_defaults_leave_a_margin_and_wider_bounds_refuse(self):
        from shuttle import drain
        self.assertLess(drain.MAX_SECONDS_LIMIT + qc.REQUEST_TIMEOUT_S, 26 * 60)
        self.assertLess(drain.MAX_SECONDS + qc.REQUEST_TIMEOUT_S, 21 * 60)
        self.write_log([DEFINITION])
        for flag, value in (('--max-seconds', '1501'), ('--max-seconds', '0'),
                            ('--max-seconds', 'nan'), ('--max-records', '0')):
            with self.subTest(flag=flag, value=value):
                self.assertEqual(2, self.drain(flag, value)[0])
        self.assertEqual([], self.store.posts)


if __name__ == '__main__':
    unittest.main()
