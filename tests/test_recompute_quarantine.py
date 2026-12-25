"""Offline recompute: exact half-open range, no network, no watermark, no repeat."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from shuttle import cli, recompute, state
from tests.export_fixture import AGENT, DEFINITION, OutboxCase

START, END, HEAD = 2830, 21954, 21960
FORGED = (START - 1, 9000, END - 1, END)


class Recompute(OutboxCase):
    def setUp(self):
        super().setUp()
        connect = mock.patch('socket.socket.connect', side_effect=AssertionError('network used'))
        connect.start()
        self.addCleanup(connect.stop)

    def small(self, mark=6):
        self.write_log([DEFINITION, self.start('a', signed=False), self.start('b'),
                        self.start('c', signed=False), {**self.start('d'), 'state': 'claimed'},
                        self.start('e', signed=False), self.start('f', signed=False)])
        state.advance_watermark(mark, self.root)

    def run_it(self, start, end, *extra, cutoff='4'):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(['recompute-quarantine', '--start', str(start), '--end', str(end),
                             *(('--legacy-unsigned-before', cutoff) if cutoff else ()), *extra])
        return code, json.loads(out.getvalue()) if out.getvalue() else err.getvalue()

    def protected(self):
        return [(self.root / n).read_bytes() for n in ('runs.jsonl', 'export-watermark.json')]

    def test_the_exact_range_includes_its_first_and_excludes_its_end(self):
        log = [DEFINITION]
        for seq in range(1, HEAD):
            rec = self.start(f'r{seq}', signed=not START <= seq < START + 1806)
            if seq in FORGED:
                rec['signature'] = '00' * 64
            log.append(rec)
        self.write_log(log)
        state.advance_watermark(HEAD, self.root)
        before = self.protected()
        code, summary = self.run_it(START, END, cutoff=str(START + 1806))
        self.assertEqual(0, code)
        self.assertEqual([START, END], summary['range'])
        self.assertEqual(19124, summary['records'])
        self.assertEqual({'legacy-unsigned-start': 1806, 'signature-unverified': 2}, summary['reasons'])
        self.assertEqual('unknown', summary['server_outcomes'])
        seqs = self.seqs()
        self.assertEqual([*range(START, START + 1806), 9000, END - 1], seqs)
        self.assertNotIn(END, seqs)
        self.assertNotIn(START - 1, seqs)
        first = (self.root / 'quarantine.jsonl').read_bytes()
        code, again = self.run_it(START, END, cutoff=str(START + 1806))
        self.assertEqual((0, 0, 1808), (code, again['appended'], again['already_recorded']))
        self.assertEqual(first, (self.root / 'quarantine.jsonl').read_bytes())
        self.assertEqual(before, self.protected())
        self.assertEqual([], self.store.posts)

    def test_overlapping_ranges_and_earlier_entries_are_never_repeated_or_changed(self):
        self.small()
        earlier = {'seq': 2, 'type': 'start', 'run': 'b', 'at': DEFINITION['at'],
                   'reason': 'export-failed', 'error': 'the store refused it then'}
        state.record_quarantine([earlier], self.root)
        prefix = (self.root / 'quarantine.jsonl').read_bytes()
        self.assertEqual(1, self.run_it(1, 4)[1]['already_recorded'])
        self.assertEqual([2, 1, 3], self.seqs())
        self.assertEqual(2, self.run_it(3, 6)[1]['missing'])
        self.assertEqual([2, 1, 3, 4, 5], self.seqs())
        self.assertTrue((self.root / 'quarantine.jsonl').read_bytes().startswith(prefix))
        self.assertEqual(['export-failed', 'legacy-unsigned-start', 'legacy-unsigned-start',
                          'signature-unverified', 'signature-unverified'],
                         [q['reason'] for q in state.quarantine(self.root)])

    def test_another_classification_is_reported_and_the_entry_kept(self):
        self.small()
        self.assertEqual(0, self.run_it(1, 4, cutoff=None)[0])
        kept = (self.root / 'quarantine.jsonl').read_bytes()
        code, summary = self.run_it(1, 4)
        self.assertEqual((1, 2, [1, 3], 0), (code, summary['reason_differs'],
                                           summary['reason_differs_first'], summary['appended']))
        self.assertEqual(kept, (self.root / 'quarantine.jsonl').read_bytes())

    def test_invalid_ranges_refuse_and_write_nothing(self):
        self.small()
        for start, end in ((3, 3), (4, 3), (-1, 3), (0, 7), (6, 7), (0, 100)):
            with self.subTest(start=start, end=end):
                self.assertEqual(2, self.run_it(start, end)[0])
        with mock.patch.object(recompute, 'MAX_RANGE', 2):
            self.assertEqual(2, self.run_it(0, 3)[0])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(['recompute-quarantine', '--start', '1.5', '--end', '3'])
        self.assertFalse((self.root / 'quarantine.jsonl').exists())

    def test_dry_run_counts_and_writes_nothing(self):
        self.small()
        code, summary = self.run_it(0, 6, '--dry-run')
        self.assertEqual((0, 4, 0), (code, summary['missing'], summary['appended']))
        self.assertFalse((self.root / 'quarantine.jsonl').exists())

    def test_an_interrupted_write_is_completed_without_repeats(self):
        self.small()
        self.run_it(0, 6)
        path = self.root / 'quarantine.jsonl'
        whole = path.read_bytes()
        for cut in (len(whole) - 1, len(whole) - 40, whole.index(b'\n') + 1, 5):
            with self.subTest(cut=cut):
                path.write_bytes(whole[:cut])
                self.assertEqual(0, self.run_it(0, 6)[0])
                self.assertEqual(whole, path.read_bytes())

    def test_a_missing_key_refuses_before_writing_and_is_not_minted(self):
        self.small()
        key = self.home / 'keys' / f'{AGENT}.pk8'
        key.unlink()
        self.assertEqual(2, self.run_it(0, 6)[0])
        self.assertFalse(key.exists())
        self.assertFalse((self.root / 'quarantine.jsonl').exists())

    def test_a_failed_write_is_a_refusal_not_a_verdict(self):
        self.small()
        with mock.patch.object(state, '_append_durably', side_effect=OSError(28, 'no space')):
            self.assertEqual(2, self.run_it(0, 6)[0])

    def test_no_log_refuses_without_creating_state(self):
        self.root.rmdir()
        self.assertEqual(2, self.run_it(0, 1)[0])
        self.assertFalse(self.root.exists())


if __name__ == '__main__':
    unittest.main()
