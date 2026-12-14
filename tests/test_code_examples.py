import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from examples import rehearse, verdict


class Rehearsal(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        lab = root / "lab-copy"
        lab.mkdir()
        (root / "old").mkdir()
        files = {}
        for i in range(19):
            p = lab / str(i)
            p.write_text("#!/bin/sh\nexit 0\n")
            p.chmod(0o700)
            files[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
        phases = "holds restore prepare matrix before after rollback judge".split()
        self.config = dict(lab=str(lab), parent=str(root), prefix="lab-", old_lab=str(root / "old"),
                           min_free_bytes=1, old_pid=123, files=files,
                           steps={name: [str(i)] for i, name in enumerate(phases)})
        self.load = self.enterContext(mock.patch.object(rehearse.os, "getloadavg", return_value=(0, 1, 2)))
        self.host = self.enterContext(mock.patch.object(rehearse, "check_host", return_value=True))

    def test_pair_and_no_second_restore(self):
        numbers = {}
        self.assertEqual(rehearse.run(self.config, numbers), 0)
        for phase in ("before", "after", "rollback", "judge"):
            self.assertIn(phase + "_seconds", numbers)
        self.assertEqual(rehearse.run(self.config, {}), 2)

    def test_external_hold_refuses_before_restore(self):
        lab = Path(self.config["lab"])
        helper = lab.parent / "holds"
        helper.write_text("#!/bin/sh\nexit 1\n")
        helper.chmod(0o700)
        self.config["helpers"] = {str(helper): hashlib.sha256(helper.read_bytes()).hexdigest()}
        self.config["steps"]["holds"] = [str(helper)]
        self.assertEqual(rehearse.run(self.config, {}), 2)
        self.assertFalse((lab / ".log-restore").exists())

    def test_deadline(self):
        self.load.return_value = (0, 16, 1)
        with mock.patch.object(rehearse.time, "sleep") as sleep:
            self.assertEqual(rehearse.run(self.config, {}), 2)
            self.assertEqual(sleep.call_args_list, [mock.call(600)] * 12)
        self.host.assert_not_called()

    def test_tamper_or_host_gate(self):
        self.host.return_value = False
        self.assertEqual(rehearse.run(self.config, {}), 2)
        self.host.return_value = True
        self.config["files"]["1"] = "different"
        self.assertEqual(rehearse.run(self.config, {}), 2)


class Window(unittest.TestCase):
    def setUp(self):
        self.config = dict(restart=100, next_recycle=1001, url="unused", process="start_time",
                           version="build", expected_revision="test", buckets="latency_bucket",
                           count="latency_count", statuses="requests", anonymous_bytes="anon",
                           limits=dict(max_p95_seconds=8, min_rate=9, max_rate=11,
                                       max_mib_per_hour=100, max_408=0))

    def read(self, url, expr, end):
        self.assertEqual(end, 1000)
        if expr == "build":
            return [{"metric": {"revision": "test"}}]
        self.assertIn("[300s]", expr)
        if "requests" in expr:
            return [{"metric": {"status": "200"}, "value": [end, "50"]}]
        value = next(n for k, n in (("start_time", 100), ("latency_count", 50),
                                   ("latency_bucket", 7), ("anon", 1024)) if k in expr)
        return [{"value": [end, str(value)]}]

    def test_recycle(self):
        status, result = verdict.evaluate(self.config, 1100, self.read)
        self.assertEqual(status, 0)
        self.assertEqual(result["requests_per_minute"], 10)
        self.config["limits"]["max_p95_seconds"] = 6
        self.assertEqual(verdict.evaluate(self.config, 1100, self.read)[0], 1)
        self.config["expected_revision"] = "other"
        self.assertEqual(verdict.evaluate(self.config, 1100, self.read)[0], 2)

    def test_incomplete(self):
        with self.assertRaises(ValueError):
            verdict.evaluate(self.config, 999, self.read)
        with self.assertRaises(ValueError):
            verdict.evaluate(self.config, 1100, lambda *_: [])
