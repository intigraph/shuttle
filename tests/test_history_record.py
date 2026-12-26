"""Both history readers against the complete export of real signed runs."""
import json
import unittest

from shuttle import export
from shuttle.scheduled_history import ScheduledHistory
from tests import test_calendar_history, test_scheduled_history
from tests.graph_fixture import RECORD

STRING = 'http://www.w3.org/2001/XMLSchema#string'


class _CompleteExport:
    """Shared cases. `publish_target` and `verdict` hide the reader's own shape."""

    def event(self, seq, *, control=False):
        return export.event_iri(self.control_run if control else self.target_run, seq)

    def edit_record(self, seq, change, *, control=False):
        key = (self.event(seq, control=control), RECORD)
        row = self.graph.facts[key]
        self.graph.facts[key] = {**row, 'value': change(row['value'])}

    def test_complete_export_is_ten_facts_an_event_and_reads_each_outcome(self):
        control = dict(self.graph.facts)
        self.assertEqual(20, len(control))
        for outcome, offset, expected in (('succeeded', 2, 'SUCCEEDED'), ('failed', 2, 'FAILED'),
                                          ('skipped-by-hold', 2, 'HELD'), ('succeeded', 21, 'LATE')):
            with self.subTest(expected):
                self.graph.facts = dict(control)
                self.publish_target(outcome, offset)
                self.assertEqual(40, len(self.graph.facts))
                self.assertEqual(expected, self.verdict())

    def test_missed_deadline_needs_a_complete_control(self):
        self.assertEqual('MISSED', self.verdict())  # nothing published for the target
        self.publish_target('succeeded', 2)
        self.assertEqual('SUCCEEDED', self.verdict())
        end = self.event(3)
        self.graph.facts = {k: r for k, r in self.graph.facts.items() if r['ev'] != end}
        self.assertEqual('MISSED', self.verdict())  # started, never completed
        del self.graph.facts[(self.event(3, control=True), RECORD)]
        self.assertEqual('UNKNOWN', self.verdict())  # no control, so no missed claim

    def test_legacy_nine_fact_control_cannot_prove_a_missed_deadline(self):
        self.assertEqual('MISSED', self.verdict())
        for seq in (2, 3):
            del self.graph.facts[(self.event(seq, control=True), RECORD)]
        self.assertEqual(18, len(self.graph.facts))
        self.assertEqual('UNKNOWN', self.verdict())

    def test_every_record_is_required_exact_and_typed(self):
        self.publish_target('succeeded', 2)
        complete = {k: dict(r) for k, r in self.graph.facts.items()}

        def field(name, value):
            return lambda text: json.dumps({**json.loads(text), name: value}, sort_keys=True)

        changed = {name: field(name, 'changed') for name in json.loads(
            complete[(self.event(3), RECORD)]['value'])}
        self.assertEqual(10, len(changed))
        changed.update({
            'extra field': field('note', 'x'),
            'other spacing': lambda text: json.dumps(json.loads(text), sort_keys=True, indent=1),
            'other key order': lambda text: json.dumps(
                dict(reversed(json.loads(text).items()))),
            'not JSON': lambda text: 'x', 'empty': lambda text: ''})
        for control in (True, False):
            for seq in (2, 3):
                key = (self.event(seq, control=control), RECORD)
                for name, change in changed.items():
                    with self.subTest(name, control=control, seq=seq):
                        self.graph.facts = dict(complete)
                        self.edit_record(seq, change, control=control)
                        self.assertNotEqual(complete[key], self.graph.facts[key])
                        self.assertEqual('UNKNOWN', self.verdict())
                for name, row in {
                        'missing': None,
                        'IRI': {**complete[key], 'iri': True},
                        'untyped flag': {**complete[key], 'iri': 0},
                        'no datatype': {k: v for k, v in complete[key].items() if k != 'datatype'},
                        'JSON datatype': {**complete[key], 'datatype': RECORD[:-5] + 'JSON'},
                        'non-string value': {**complete[key], 'value': 1}}.items():
                    with self.subTest(name, control=control, seq=seq):
                        self.graph.facts = dict(complete)
                        del self.graph.facts[key]
                        if row:
                            self.graph.facts[key] = row
                        self.assertEqual('UNKNOWN', self.verdict())
        self.graph.facts = complete
        self.assertEqual('SUCCEEDED', self.verdict())

    def test_swapped_repeated_and_unexpected_facts_stay_unknown(self):
        self.publish_target('succeeded', 2)
        complete = dict(self.graph.facts)
        first, last = (self.event(2), RECORD), (self.event(3), RECORD)
        self.graph.facts = {**complete,
                            first: {**complete[first], 'value': complete[last]['value']},
                            last: {**complete[last], 'value': complete[first]['value']}}
        self.assertEqual('UNKNOWN', self.verdict())
        self.graph.facts = complete
        literal = {'ev': last[0], 'iri': False, 'datatype': STRING}
        for name, row in {'record twice': complete[last],
                          'second record': {**literal, 'p': RECORD, 'value': '{}'},
                          'unknown predicate': {**literal, 'p': 'urn:example:other', 'value': 'x'},
                          'other event': {**literal, 'ev': self.event(4), 'p': RECORD,
                                          'value': '{}'}}.items():
            with self.subTest(name):
                self.transport.extra = [dict(row)]
                self.assertEqual('UNKNOWN', self.verdict())
        # An unknown predicate in place of the record keeps the count at ten.
        self.transport.extra = [{**literal, 'p': 'urn:example:other', 'value': 'x'}]
        self.graph.facts = {k: r for k, r in complete.items() if k != last}
        self.assertEqual('UNKNOWN', self.verdict())
        self.transport.extra, self.graph.facts = [], complete
        self.assertEqual('SUCCEEDED', self.verdict())


class FixedReader(_CompleteExport, unittest.TestCase):
    def setUp(self):
        t = self.transport = test_scheduled_history.HistoryTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        self.graph = t.fixture
        self.control_run, self.target_run = (t.history._run(s) for s in (t.control, t.control+60))

    def publish_target(self, outcome, offset):
        self.graph.port.root = self.graph.base/f'target-{outcome}-{offset}'
        self.transport.due(outcome, end_offset=offset)

    def verdict(self):
        t = self.transport
        return t.history.measure(now=t.control+82, positive_slot=t.control)['verdict']

    def test_completion_in_the_next_month_keeps_the_start_month_in_its_record(self):
        t, f = self.transport, self.graph
        control = 1793491080  # 2026-10-31T23:58:00Z, so the target starts at 23:59
        t.control = control
        t.history = ScheduledHistory(
            t.history.binding, public_key=f.pk, registration='urn:example:registration',
            identity_graph='urn:example:identity', anchor_s=control, interval_s=60,
            effective_from_s=control, deadline_s=120, max_lateness_s=10,
            eligible=lambda *_: True, query=t.query)
        for slot, end_offset in ((control, 2), (control+60, 75)):
            f.slot, f.run, f.now = slot, t.history._run(slot), slot+1
            f.port.root = f.base/f'month-end-{slot}'
            f.start()
            f.now = slot+end_offset-1
            f.port.publish(f.run, f.scope, f.finish())
        end = export.event_iri(f.run, 3)
        self.assertEqual('2026-11-01T00:00:15Z', f.facts[(end, export.PROV+'endedAtTime')]['value'])
        self.assertEqual('2026-10', json.loads(f.facts[(end, RECORD)]['value'])['window'])
        result = t.history.measure(now=control+180, positive_slot=control)
        self.assertEqual(('SUCCEEDED', control+60), (result['verdict'], result['slot']))


class CalendarReader(_CompleteExport, unittest.TestCase):
    def setUp(self):
        t = self.transport = test_calendar_history.CalendarHistoryTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        self.graph = t.f
        self.control_run, self.target_run = (t.reader.verifier._run(s) for s in (t.control, t.slot))

    def publish_target(self, outcome, offset):
        self.transport.publish(self.transport.slot, outcome, offset)

    def verdict(self):
        return self.transport.measure(now=self.transport.slot+22)['verdict']


if __name__ == '__main__':
    unittest.main()
