"""Offline recovery tests. No application, model inference or real collection."""
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import full


class RecoveryChecks(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.build = path / "build"
        self.proofs = path / "evidence"
        self.build.mkdir()
        self.proofs.mkdir()
        self.enterContext(patch.multiple(full, BUILD=self.build, PROOFS=self.proofs))
        self.enterContext(patch("os.chdir"))
        self.suite = ("fixture", [{"id": "U101", "ru": [1], "kk": [1, 2]}])
        self.enterContext(redirect_stdout(io.StringIO()))

    def inputs(self, destination):
        files = {}
        for rel in ("ru/U101-1.wav", "kk/U101-1.wav", "kk/U101-2.wav"):
            path = destination / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(rel.encode())
            files[rel] = {"sha256": full.sha(path)}
        manifest = destination / "manifest.json"
        manifest.write_text(json.dumps({"cases_sha256": "fixture", "files": files}))
        return full.sha(manifest)

    def test_interrupted_copy_is_never_published(self):
        def stop(source, target, **kwargs):
            target.mkdir()
            (target / "manifest.json").write_bytes((source / "manifest.json").read_bytes())
            self.assertFalse(directory.exists())
            raise KeyboardInterrupt

        for name in ("external", "external-v5", "alternate-voices"):
            with self.subTest(name=name):
                directory = self.build / name
                pinned = self.inputs(self.proofs / name)
                with patch.object(full.shutil, "copytree", stop):
                    with self.assertRaises(KeyboardInterrupt):
                        full.ensure_inputs(directory, self.suite, pinned=pinned)
                self.assertFalse(directory.exists())
                full.ensure_inputs(directory, self.suite, pinned=pinned)
                self.assertEqual(full.sha(directory / "manifest.json"), pinned)
                with patch.object(full.shutil, "copytree", side_effect=AssertionError):
                    full.ensure_inputs(directory, self.suite, pinned=pinned)

    def test_incomplete_previous_copy_is_preserved(self):
        for name in ("external-v2", "alternate-voices"):
            with self.subTest(name=name):
                directory = self.build / name
                pinned = self.inputs(self.proofs / name)
                if name == "alternate-voices":
                    self.inputs(directory)
                    (directory / "kk/U101-2.wav").unlink()
                else:
                    directory.mkdir()
                (directory / "old").write_bytes(b"keep")
                full.ensure_inputs(directory, self.suite, pinned=pinned)
                self.assertTrue((directory / "kk/U101-2.wav").is_file())
                saved, = (self.build / "previous-inputs").glob(f"*/{name}/old")
                self.assertEqual(saved.read_bytes(), b"keep")

    def test_corrupt_replacement_keeps_original(self):
        directory = self.build / "external-v3"
        directory.mkdir()
        (directory / "old").write_bytes(b"keep")
        shipped = self.proofs / directory.name
        self.inputs(shipped)
        (shipped / "ru/U101-1.wav").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            full.ensure_inputs(directory, self.suite)
        self.assertEqual((directory / "old").read_bytes(), b"keep")
        self.assertFalse((self.build / "previous-inputs").exists())

    def test_reject_unpinned_or_incomplete_manifest(self):
        directory = self.build / "alternate-voices"
        manifest = self.proofs / directory.name / "manifest.json"
        pinned = self.inputs(manifest.parent)
        data = json.loads(manifest.read_bytes())
        data["files"].pop("kk/U101-2.wav")
        manifest.write_text(json.dumps(data))
        for identity in (pinned, None):
            with self.assertRaises(ValueError):
                full.ensure_inputs(directory, self.suite, pinned=identity)
            self.assertFalse(directory.exists())

    def test_generator_stages_before_publish(self):
        directory = self.build / "external-v4"

        def generate(script, flag, path, **kwargs):
            self.assertFalse(directory.exists())
            self.assertNotEqual(path, directory)
            self.inputs(path)
            return status

        with patch.object(full, "run", generate):
            status = 1
            with self.assertRaises(ValueError):
                full.ensure_inputs(directory, self.suite, generator="mock")
            self.assertFalse(directory.exists())
            status = 0
            full.ensure_inputs(directory, self.suite, generator="mock")
            self.assertTrue((directory / "kk/U101-2.wav").is_file())

    def test_resume_after_first_marker(self):
        directory = self.build / "final-in"
        directory.mkdir()
        (directory / ".samgai-synthetic").write_text("fixture")
        with patch.object(full, "trial", return_value=1) as trial:
            full.session("final", True)
        self.assertIn("--resume", trial.call_args.args[1])

    def test_external_and_alternate_mapping(self):
        for stage, directory, suite in (
            ("unseen-wav", "external", "unseen"),
            ("fresh-wav", "external-v2", "fresh"),
            ("v3-wav", "external-v3", "fresh_v3"),
            ("v4-wav", "external-v4", "fresh_v4"),
            ("v5-wav", "external-v5", "fresh_v5"),
            ("alternate", "alternate-voices", "fresh"),
        ):
            with self.subTest(stage=stage), patch.object(full, "load_cases") as load, \
                    patch.object(full, "ensure_inputs") as stage_inputs, \
                    patch.object(full, "trial", return_value=2) as run:
                self.assertEqual(full.session(stage, True), 2)
                load.assert_called_once_with(**{suite: True})
                call = stage_inputs.call_args
                self.assertEqual(call.args[0], self.build / directory)
                if stage == "alternate":
                    self.assertEqual(len(call.kwargs["pinned"]), 64)
                else:
                    self.assertEqual(
                        call.kwargs["generator"],
                        "scripts/voice_" + directory.replace("-", "_") + ".py",
                    )
                self.assertIn("--quick", run.call_args.args[1])

    def process(self, *args, log):
        name = Path(log).stem
        quick = "--quick" in args
        simple = name in ("text", "final")
        summary = {
            "PASS": 84 if simple else 16,
            "NOT_RUN": 16 if simple else 0,
            "llm_calls": 1,
            "FAIL": 0,
            "BLOCKED": 0,
        }
        report = {
            "llm": True, "quick": quick, "partial": quick,
            "summary": {"ru": summary, "kk": summary},
        }
        Path(args[args.index("--output") + 1]).write_text(json.dumps(report))
        (self.proofs / log).write_text(
            "".join(f"{lang} {json.dumps(summary)}\n" for lang in report["summary"])
        )
        return 2

    def execute(self, *stages):
        stream = io.StringIO()
        with patch.object(sys, "argv", ["full.py", "--resume", *stages]), redirect_stdout(stream):
            rc = full.main()
        return rc, stream.getvalue()

    def test_partial_remains_nonzero_and_distinct_from_failure(self):
        with patch.object(full, "run", self.process), patch.object(full, "ensure_inputs"), \
                patch.object(full, "load_cases"), patch.object(full, "gate", return_value=1):
            rc, output = self.execute("text", "final", "alternate", "v5-wav")
            self.assertEqual(rc, 1)
            self.assertIn("PARTIAL (completed subset, exit 2) ['text', 'final', 'alternate', 'v5-wav']", output)
            self.assertNotIn("INCOMPLETE", output)
            rc, output = self.execute("text", "gate")
            self.assertEqual(rc, 1)
            self.assertIn("PARTIAL (completed subset, exit 2) ['text']", output)
            self.assertIn("INCOMPLETE (failed or blocked) ['gate']", output)

    def test_usage_error_with_stale_report_is_a_failure(self):
        with patch.object(full, "run", self.process):
            self.execute("text")
        (self.proofs / "text.log").write_text("usage: acceptance.py ...\n")
        with patch.object(full, "run", return_value=2):
            rc, output = self.execute("text")
        self.assertEqual(rc, 1)
        self.assertIn("INCOMPLETE (failed or blocked) ['text']", output)
        self.assertNotIn("PARTIAL", output)


if __name__ == "__main__":
    unittest.main()
