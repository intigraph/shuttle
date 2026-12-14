import json
from pathlib import Path
import tempfile
import unittest

from examples import landing
from shuttle import tick


class LandingCommands(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bridge = root / "bridge"
        self.bridge.write_text("""#!/bin/sh
set -eu
printf '%s %s %s %s' "$@" > "$0.args"
cat "$0.receipt"
""")
        self.bridge.chmod(0o700)
        self.path = root / "batch.json"
        self.changes = [dict(number=i, head=str(i) * 40) for i in (1, 2, 3)]
        self.path.write_text(json.dumps(dict(run="batch", bridge=str(self.bridge),
            bridge_sha256=landing.digest(self.bridge), repository="example/project",
            changes=self.changes)))
        self.specs = landing.specs(self.path)

    def run_step(self, step, state, **overrides):
        change = self.changes[landing.STEPS[step]]
        receipt = dict(repository="example/project", **change, state=state,
                       checks="success", merge_sha="a"*40, git_sha="a"*40)
        receipt.update(overrides)
        self.bridge.with_suffix(".receipt").write_text(json.dumps(receipt))
        return tick.perform(self.specs[step])["exit"]

    def test_bindings(self):
        for step, action, number in (("verify_first", "observe", 1),
                                     ("submit_second", "enqueue", 2),
                                     ("verify_second", "observe", 2),
                                     ("submit_third", "enqueue", 3)):
            state = "deployed" if action == "observe" else "queued"
            self.assertEqual(self.run_step(step, state), 0)
            self.assertEqual(self.bridge.with_suffix(".args").read_text(),
                             f"{action} example/project {number} {str(number)*40}")

    def test_evidence(self):
        self.assertEqual(self.run_step("verify_first", "deploying"), 75)
        self.assertEqual(self.run_step("verify_first", "deployed", git_sha="b"*40), 2)
        self.assertEqual(self.run_step("verify_first", "deployed", checks="unknown"), 3)
        self.assertEqual(self.run_step("submit_second", "pending"), 3)
        self.assertEqual(self.run_step("submit_second", "queued", number=1), 2)

    def test_pin_mismatches_never_invoke_bridge(self):
        self.bridge.write_text("#!/bin/sh\nexit 1\n")
        self.assertEqual(self.run_step("submit_second", "queued"), 2)
        self.path.write_text("{}")
        self.assertEqual(self.run_step("verify_first", "deployed"), 2)
        self.assertFalse(self.bridge.with_suffix(".args").exists())
