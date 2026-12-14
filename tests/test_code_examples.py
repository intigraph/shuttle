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


class EpisodeWindow(unittest.TestCase):
    def setUp(self):
        self.config = dict(profile="episode", restart=10100, next_recycle=11000, url="unused",
                           hostname="example", client_matchers='job="client"',
                           expected_revision="a" * 40,
                           version_at_restart=dict(restart=10100, git_sha="a" * 40),
                           baseline={"499": 1, "5xx": 2, "restart": 100,
                                     "max_slope_increase_mib_per_hour": 50})
        self.statuses = {"200": 50, "499": 1, "500": 1, "503": 1}
        self.end = 11000
        self.p95 = 7.79
        self.slope = 150
        self.previous_slope = 100
        self.previous_start = 100

    def read(self, url, expr, end):
        if end < 10100:
            self.assertEqual(end, self.end - 10000)
            self.assertIn(f"[{end - 700}s]", expr)
            value = self.previous_start if "process_start" in expr else self.previous_slope * 2**20 / 3600
            return [{"value": [end, str(value)]}]
        self.assertEqual(end, self.end)
        self.assertIn(f"[{end - 10700}s]", expr)
        if "by (status)" in expr:
            self.assertIn('quipu_http_request_duration_seconds_count{endpoint="/episode"}', expr)
            return [{"metric": {"status": k}, "value": [end, str(v)]}
                    for k, v in self.statuses.items()]
        samples = {
            'process_start_time_seconds{job="quipu"}': 10100,
            'quipu_http_client_request_duration_seconds_count{job="client"}': 55,
            'quipu_http_client_request_duration_seconds_bucket{job="client"}': self.p95,
            'quipu_http_request_duration_seconds_bucket{endpoint="/episode"}': 3,
            'unit_memory_anon_bytes{hostname="example",unit="quipu.service"}': self.slope * 2**20 / 3600,
        }
        value, = [v for k, v in samples.items() if k in expr]
        return [{"value": [end, str(value)]}]

    def test_closed_window_and_timer(self):
        status, result = verdict.evaluate(self.config, 11100, self.read)
        self.assertEqual(status, 0)
        self.assertEqual(result["client_count"], 55)
        self.assertEqual(result["server_p95_seconds"], 3)
        self.assertEqual(result["status_5xx"], 2)
        self.config["next_recycle"] = None
        self.end = 13700
        self.assertEqual(verdict.evaluate(self.config, 13700, self.read)[1]["seconds"], 3000)

    def test_same_age_slope_and_restart(self):
        self.previous_slope = 75
        status, numbers = verdict.evaluate(self.config, 11100, self.read)
        self.assertEqual(status, 1)
        self.assertEqual(numbers["slope_limit_mib_per_hour"], 125)
        self.previous_start += 1
        with self.assertRaisesRegex(ValueError, "crossed a restart"):
            verdict.evaluate(self.config, 11100, self.read)

    def test_limits(self):
        for code in ("408", "499", "502"):
            old = self.statuses.get(code, 0)
            self.statuses[code] = old + 1
            self.assertEqual(verdict.evaluate(self.config, 11100, self.read)[0], 1)
            self.statuses[code] = old
        self.p95 = 7.8
        self.assertEqual(verdict.evaluate(self.config, 11100, self.read)[0], 1)
        self.p95, self.slope = 7, 151
        self.assertEqual(verdict.evaluate(self.config, 11100, self.read)[0], 1)

    def test_missing_baseline_or_wrong_restart(self):
        del self.config["baseline"]["499"]
        with self.assertRaises(KeyError):
            verdict.evaluate(self.config, 11100, self.read)
        self.config["version_at_restart"]["restart"] = 90
        self.assertEqual(verdict.evaluate(self.config, 11100, self.read)[0], 2)
