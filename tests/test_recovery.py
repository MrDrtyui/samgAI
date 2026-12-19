import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import models
from scripts import full


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.build = self.root / "build"
        self.build.mkdir()
        paths = patch.multiple(full, ROOT=self.root, BUILD=self.build)
        paths.start()
        self.addCleanup(paths.stop)

    def test_resume_before_first_report(self):
        wav = self.build / "final-in"
        wav.mkdir()
        (wav / ".samgai-synthetic").write_text(full.load_cases()[0])
        with patch.object(full, "run", side_effect=InterruptedError) as command:
            with self.assertRaises(InterruptedError):
                full.session("final", True)
        self.assertIn("--resume", command.call_args.args)
        self.assertIn("--synthesize", command.call_args.args)
        self.assertFalse((self.build / "final.json").exists())

    def test_archive_reverse_after_component_change(self):
        component = self.root / "voice_worker.py"
        component.write_text("first")
        meta = {
            "protocol": {"level": "wav"},
            "only": None,
            "reverse_components": {component.name: models.sha(component)},
        }
        reverse = self.build / "reverse-final.json"
        reverse.write_text(json.dumps({"metadata": meta, "results": {}}))
        (self.build / "final.json").write_text(json.dumps(meta["protocol"]))
        digest = models.sha(reverse)
        self.assertTrue(full.eligible_reverse_checkpoint("final", False))
        component.write_text("changed")
        self.assertFalse(full.eligible_reverse_checkpoint("final", False))
        self.assertFalse(reverse.exists())
        history = self.build / "previous-reverse" / f"reverse-final-{digest}.json"
        self.assertEqual(models.sha(history), digest)

    def test_owner_probe_separate_from_runtime(self):
        folder = self.root / "models"
        (folder / "llm").mkdir(parents=True)
        (folder / "runner").mkdir()
        (folder / "runner" / "route").write_bytes(b"native")
        models.manifest(folder, partial=True)
        first = (folder / "manifest.json").read_bytes()
        (folder / "windows-cpu").mkdir()
        probe = folder / "windows-cpu" / "route.exe"
        probe.write_bytes(b"probe")
        models.manifest(folder, partial=True)
        self.assertEqual(first, (folder / "manifest.json").read_bytes())
        self.assertEqual(probe.read_bytes(), b"probe")
        self.assertIn("runner/route", json.loads(first)["files"])
