# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml==6.0.2"]
# ///
"""Exercise publication boundaries with a private fake transport."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parent.parent


class ReleaseWorkflowTests(unittest.TestCase):
    def test_release_pr_calls_publisher_only_after_tag_creation(self):
        producer = yaml.load(
            (ROOT / ".github/workflows/release-pr.yml").read_text(),
            Loader=yaml.BaseLoader,
        )
        publisher = yaml.load(
            (ROOT / ".github/workflows/release.yml").read_text(),
            Loader=yaml.BaseLoader,
        )
        self.assertIn("main", producer["on"]["push"]["branches"])
        call = producer["jobs"]["publish"]
        self.assertEqual(call["if"], "needs.release-please.outputs.release_created == 'true'")
        self.assertEqual(call["uses"], "./.github/workflows/release.yml")
        self.assertEqual(publisher["on"]["workflow_call"]["inputs"]["tag"]["required"], "true")
        self.assertEqual(
            publisher["jobs"]["release"]["steps"][0]["with"]["ref"],
            "${{ inputs.tag || github.ref_name }}",
        )

    def test_uses_the_existing_workflow_token_route(self):
        producer = yaml.load((ROOT / ".github/workflows/release-pr.yml").read_text(), Loader=yaml.BaseLoader)
        steps = producer["jobs"]["release-please"]["steps"]
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["id"], "release")
        self.assertEqual(steps[0]["with"]["token"], "${{ github.token }}")
        self.assertNotIn("RELEASE_PLZ_TOKEN", json.dumps(producer))

    def test_release_pr_updates_the_declared_version_files(self):
        config = json.loads((ROOT / "release-please-config.json").read_text())
        manifest = json.loads((ROOT / ".release-please-manifest.json").read_text())
        self.assertEqual(config["release-type"], "simple")
        self.assertTrue(config["draft"])
        self.assertTrue(config["force-tag-creation"])
        self.assertIn({"type": "generic", "path": "shuttle/__init__.py"}, config["packages"]["."]["extra-files"])
        version = (ROOT / "version.txt").read_text().strip()
        self.assertEqual(manifest["."], version)
        target = (ROOT / "shuttle/__init__.py").read_text()
        self.assertIn("x-release-please-version", target)
        self.assertIn(version, target)

    def test_draft_publication_and_failures(self):
        workflow = yaml.load(
            (ROOT / ".github/workflows/release.yml").read_text(),
            Loader=yaml.BaseLoader,
        )
        body = next(
            step["run"]
            for step in workflow["jobs"]["release"]["steps"]
            if step.get("name") == "Publish the release"
        )
        stub = r"""#!/usr/bin/python3
import json, os, sys
with open(os.environ["CALL_LOG"], "a") as output:
    output.write(json.dumps(sys.argv[1:]) + "\n")
command = sys.argv[2]
if command == "view":
    print("false" if os.environ["CONTROL"] == "published" else "true")
    if os.environ["CONTROL"] == "view-failed":
        sys.exit(1)
if command == "upload" and os.environ["CONTROL"] == "upload-failed":
    sys.exit(1)
"""
        cases = [
            ("draft", ["view", "upload", "edit"], True),
            ("published", ["view"], False),
            ("view-failed", ["view"], False),
            ("upload-failed", ["view", "upload"], False),
            ("tag", ["create"], True),
        ]
        for control, expected, succeeds in cases:
            with self.subTest(control=control), tempfile.TemporaryDirectory() as scratch:
                root = Path(scratch)
                (root / "bin").mkdir()
                transport = root / "bin" / "gh"
                transport.write_text(stub)
                transport.chmod(0o700)
                (root / "dist").mkdir()
                (root / "dist" / "shuttle-v0.3.1.whl").write_text("fixture")
                (root / "dist" / "checksums.txt").write_text("fixture")
                shell = root / "publish.sh"
                shell.write_text(body)
                env = {
                    "HOME": scratch,
                    "PATH": f"{root / 'bin'}:/usr/bin:/bin",
                    "CONTROL": control,
                    "CALL_LOG": str(root / "calls"),
                    "RELEASE_TAG": "v0.3.1",
                    "RELEASE_FROM_PR": "" if control == "tag" else "v0.3.1",
                    "GITHUB_REPOSITORY": "example/shuttle",
                    "RUNNER_TEMP": scratch,
                }
                result = subprocess.run(
                    ["/bin/bash", str(shell)],
                    cwd=root,
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                calls = [json.loads(line) for line in (root / "calls").read_text().splitlines()]
                self.assertEqual([call[1] for call in calls], expected)
                self.assertEqual(result.returncode == 0, succeeds)
                self.assertTrue(all("--clobber" not in call for call in calls))


class ProvenanceTests(unittest.TestCase):
    def load(self, name):
        return yaml.load((ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader)

    def test_only_a_job_without_shuttle_code_can_sign(self):
        workflow = self.load("release.yml")
        signers = [name for name, job in workflow["jobs"].items()
                   if "id-token" in job.get("permissions", workflow["permissions"])]
        self.assertEqual(signers, ["attest"])
        job = workflow["jobs"]["attest"]
        self.assertEqual(job["needs"], "release")
        self.assertEqual(job["permissions"], {
            "contents": "write", "id-token": "write", "attestations": "write"})
        self.assertEqual(len(job["steps"]), 2)
        self.assertRegex(job["steps"][0]["uses"], r"^actions/attest@[0-9a-f]{40}$")
        self.assertEqual(job["steps"][0]["with"], {
            "subject-name": "${{ needs.release.outputs.wheel }}",
            "subject-digest": "${{ needs.release.outputs.digest }}",
        })
        self.assertNotIn("uses", job["steps"][1])

    def test_bundle_is_attached_under_the_wheel_name(self):
        step = self.load("release.yml")["jobs"]["attest"]["steps"][1]
        self.assertEqual(step["env"]["BUNDLE"], "${{ steps.attest.outputs.bundle-path }}")
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            (root / "bin").mkdir()
            transport = root / "bin/gh"
            transport.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$CALL_LOG"\ncat "$4" > "$CALL_LOG.sent"\n')
            transport.chmod(0o700)
            (root / "attestation.json").write_text("signed")
            env = {"PATH": f"{root / 'bin'}:/usr/bin:/bin", "BUNDLE": str(root / "attestation.json"),
                   "WHEEL": "shuttle-0.3.1-py3-none-any.whl", "TAG": "v0.3.1", "RUNNER_TEMP": scratch,
                   "GITHUB_REPOSITORY": "example/shuttle", "CALL_LOG": str(root / "calls")}
            subprocess.run(["/bin/bash", "-c", step["run"]], env=env, check=True, timeout=5)
            self.assertEqual((root / "calls").read_text().splitlines(), [
                "release", "upload", "v0.3.1", f"{scratch}/shuttle-0.3.1-py3-none-any.whl.sigstore.json",
                "--repo", "example/shuttle"])
            self.assertEqual((root / "calls.sent").read_text(), "signed")

    def test_caller_grants_every_permission_the_release_jobs_need(self):
        workflow = self.load("release.yml")
        granted = self.load("release-pr.yml")["jobs"]["publish"]["permissions"]
        for name, job in workflow["jobs"].items():
            for scope, level in job.get("permissions", workflow["permissions"]).items():
                with self.subTest(job=name, scope=scope):
                    self.assertIn(granted.get(scope), {level, "write"})

    def test_digest_is_of_the_one_wheel_in_checksums(self):
        steps = self.load("release.yml")["jobs"]["release"]["steps"]
        body = next(step["run"] for step in steps if step.get("id") == "checksums")
        for wheels, succeeds in ((["shuttle-0.3.1-py3-none-any.whl"], True), ([], False),
                                 (["shuttle-0.3.1-a.whl", "shuttle-0.3.1-b.whl"], False)):
            with self.subTest(wheels=wheels), tempfile.TemporaryDirectory() as scratch:
                dist = Path(scratch) / "dist"
                dist.mkdir()
                (dist / "shuttle-0.3.1.tar.gz").write_text("sdist")
                for wheel in wheels:
                    (dist / wheel).write_text(wheel)
                output = Path(scratch) / "output"
                output.touch()
                result = subprocess.run(["/bin/bash", "-c", body], cwd=scratch, capture_output=True, text=True,
                                        env={"PATH": "/usr/bin:/bin", "GITHUB_OUTPUT": str(output)}, timeout=5)
                self.assertEqual(result.returncode == 0, succeeds, result.stderr)
                if succeeds:
                    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
                    self.assertEqual(values["wheel"], wheels[0])
                    self.assertIn(values["digest"].removeprefix("sha256:") + "  " + wheels[0],
                                  (dist / "checksums.txt").read_text().splitlines())


class PendantAdmissionTests(unittest.TestCase):
    def test_verification_requires_explicit_publisher_admission(self):
        workflow = yaml.load((ROOT / ".github/workflows/release.yml").read_text(), Loader=yaml.BaseLoader)
        verify = workflow["jobs"]["repository-pendant"]
        self.assertEqual(verify["if"], "vars.SHUTTLE_PENDANT_PUBLICATION == 'enabled'")
        self.assertEqual(verify["needs"], "release")
        self.assertEqual(verify["permissions"], {"contents": "read"})
        self.assertIn("scripts/verify-repository-share.py", verify["steps"][-1]["run"])
        self.assertEqual(verify["timeout-minutes"], "45")

    def test_actual_recorded_state_is_truthful_without_publishing(self):
        workflow = yaml.load((ROOT / ".github/workflows/release.yml").read_text(), Loader=yaml.BaseLoader)
        job = workflow["jobs"]["repository-pendant-admission"]
        self.assertEqual(job["env"]["PENDANT_PUBLICATION"], "${{ vars.SHUTTLE_PENDANT_PUBLICATION }}")
        self.assertEqual(job["needs"], "release")
        for value in ("", "disabled", "enabled", "true", "ENABLED", " enabled"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as scratch:
                summary = Path(scratch) / "summary"
                result = subprocess.run(["/bin/bash", "-c", job["steps"][0]["run"]],
                    env={"PATH": "/usr/bin:/bin", "PENDANT_PUBLICATION": value,
                         "GITHUB_STEP_SUMMARY": str(summary)},
                    capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 0, result.stderr)
                expected = "ADMITTED:" if value == "enabled" else "NOT ADMITTED:"
                self.assertTrue(result.stdout.startswith(expected), result.stdout)
                self.assertEqual(summary.read_text(), result.stdout)


if __name__ == "__main__":
    unittest.main()
