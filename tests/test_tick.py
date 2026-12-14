import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from shuttle import cli, export, model, state, tick


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Tick(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, SHUTTLE_STATE_DIR=str(self.root)))
        self.enterContext(mock.patch("shuttle.signing.load_existing"))
        self.enterContext(mock.patch("shuttle.signing.sign_transition", return_value="sig"))
        self.workflow = json.loads((Path(__file__).parents[1] / "examples/rehearsal.json").read_text())
        state.append(dict(self.workflow, type="define"))
        state.append(dict(type="start", definition="rehearsal", run="r", at="2026-01-01T00:00:00Z"))
        self.spec = dict(run="r", step="measure", visit=1, command="disposable-rehearsal",
                         argv=[sys.executable, "-c", 'print(\'{"seconds":2.5}\')'],
                         executable_sha256=digest(sys.executable), timeout_seconds=5)

    def args(self):
        path = self.root / "spec.json"
        path.write_text(json.dumps(self.spec))
        return ["tick", "r", "--agent", "driver", "--spec", str(path), "--sha256", digest(path)]

    def test_replay_and_export(self):
        self.assertEqual(cli.main(self.args()), 0)
        self.assertEqual(cli.main(self.args()), 0)
        self.assertEqual(len(state.records()), 3)
        event = state.records()[-1]
        self.assertEqual(event["evidence"]["numbers"], {"seconds": 2.5})
        self.assertEqual(event["to"], "passed")
        self.assertIn("PASS", export.transition_turtle(event, 2))

    def test_fail(self):
        self.spec["argv"][-1] += ";exit(1)"
        self.assertEqual(cli.main(self.args()), 1)
        self.assertEqual(state.records()[-1]["step"], "reject")

    def test_refuse(self):
        self.spec["executable_sha256"] = "0" * 64
        self.assertEqual(cli.main(self.args()), 1)
        self.assertEqual(state.records()[-1]["step"], "stop")

    def test_indeterminate(self):
        self.spec["argv"][-1] = "print('not measurements')"
        self.assertEqual(cli.main(self.args()), 1)
        self.assertEqual(state.records()[-1]["step"], "inspect")

    def test_timeout(self):
        self.spec["timeout_seconds"] = 1
        self.spec["argv"][-1] = "import time;time.sleep(30)"
        self.assertEqual(tick.perform(self.spec)["reason"], "timeout")

    def test_refuse_before_execution(self):
        args = self.args()
        args[-1] = "bad"
        with mock.patch.object(tick, "perform") as perform:
            self.assertEqual(cli.main(args), 2)
            self.spec["visit"] = 2
            self.assertEqual(cli.main(self.args()), 2)
            self.assertEqual(cli.main(["advance", "r", "--step", "measure", "--agent", "a"]), 2)
            perform.assert_not_called()

    def test_interruption_never_repeats(self):
        with mock.patch.object(tick, "perform", side_effect=KeyboardInterrupt) as perform:
            with self.assertRaises(KeyboardInterrupt):
                cli.main(self.args())
            self.assertEqual(cli.main(self.args()), 2)
            self.assertEqual(perform.call_count, 1)

    def test_duplicate_while_working(self):
        def second_delivery(spec):
            self.assertEqual(cli.main(self.args()), 2)
            return {"outcome": "PASS", "numbers": {"count": 1}}

        with mock.patch.object(tick, "perform", side_effect=second_delivery) as perform:
            self.assertEqual(cli.main(self.args()), 0)
            self.assertEqual(perform.call_count, 1)
        self.assertEqual(len(state.records()), 3)

    def test_invalid_measurements(self):
        for data in (b'{"n":1,"n":2}', b'{"n":true}', b'{"n":1e999}', b' ' * 4097):
            with self.assertRaises(ValueError):
                tick._numbers(data)

    def test_ambiguous(self):
        self.workflow["transitions"][1]["seed"] = {"title": "other"}
        with self.assertRaises(model.WorkflowError):
            model.parse_definition(self.workflow)


class SerialLanding(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, SHUTTLE_STATE_DIR=str(self.root)))
        self.enterContext(mock.patch("shuttle.signing.load_existing"))
        self.enterContext(mock.patch("shuttle.signing.sign_transition", return_value="sig"))
        path = Path(__file__).parents[1] / "examples/serial-landing.json"
        state.append(dict(json.loads(path.read_text()), type="define"))
        state.append(dict(type="start", definition="serial-landing", run="batch",
                          at="2026-01-01T00:00:00Z"))

    def deliver(self, step, status=0):
        path = self.root / "spec.json"
        path.write_text(json.dumps(dict(
            run="batch", step=step, visit=1, command=step,
            argv=[sys.executable, "-c", f"print('{{}}');exit({status})"],
            executable_sha256=digest(sys.executable), timeout_seconds=5)))
        return cli.main(["tick", "batch", "--agent", "driver", "--spec", str(path),
                         "--sha256", digest(path)])

    def test_only_the_due_event_can_advance(self):
        self.assertEqual(self.deliver("submit_second"), 2)
        self.assertEqual(self.deliver("verify_first"), 0)
        self.assertEqual(self.deliver("submit_second"), 0)
        self.assertEqual(self.deliver("submit_second"), 2)
        self.assertEqual(self.deliver("submit_third"), 2)
        self.assertEqual(self.deliver("verify_second"), 0)
        self.assertEqual(self.deliver("submit_third"), 0)
        self.assertEqual(self.deliver("submit_third"), 0)
        self.assertEqual(len(state.records()), 6)
        self.assertEqual(state.records()[-1]["to"], "submitted")

    def test_pending_gate_leaves_same_visit_due(self):
        for step, submit in (("verify_first", "submit_second"), ("verify_second", "submit_third")):
            before = state.records()
            self.assertEqual(self.deliver(step, 75), 0)
            self.assertEqual(state.records(), before)
            self.assertEqual(self.deliver(submit), 2)
            self.assertEqual(self.deliver(step), 0)
            self.assertEqual(self.deliver(submit), 0)

    def test_submission_cannot_release_claim_with_wait(self):
        self.assertEqual(self.deliver("verify_first"), 0)
        self.assertEqual(self.deliver("submit_second", 75), 1)
        self.assertEqual(state.records()[-1]["to"], "unknown")

    def test_uncertain_predecessor_halts_batch(self):
        self.assertEqual(self.deliver("verify_first", 3), 1)
        with mock.patch.object(tick, "perform") as perform:
            self.assertEqual(self.deliver("submit_second"), 0)
            perform.assert_not_called()
        self.assertEqual(state.records()[-1]["to"], "unknown")
