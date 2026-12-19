"""Offline contrast gate tests. Only fabricated metadata and replies, no application."""
import contextlib
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import full, report


class ContrastGate(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log, self.out, self.build = [self.home / k for k in ("evidence", "release", "build")]
        for folder in (self.log, self.out, self.build):
            folder.mkdir()
        self.experiment = self.home / "experiments/contrast-028"
        self.experiment.mkdir(parents=True)
        self.legacy = self.experiment / "installed.json"
        self.raw = self.log / report.CONTRAST
        self.delivered = self.out / "reports" / report.CONTRAST
        self.pending = self.log / ".contrast-028.pending"
        self.enterContext(patch.multiple(report, ROOT=self.home, LOG=self.log, OUT=self.out, BUILD=self.build))
        self.enterContext(patch.multiple(full, ROOT=self.home, PROOFS=self.log, OUT=self.out, BUILD=self.build))
        self.driver = self.enterContext(patch.object(report, "contrast_files", return_value=self.experiment / "installed.py"))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        archive = self.out / full.MAC
        archive.write_bytes(b"unit fixture only")
        self.arc = dict(sha256=report.sha(archive), runtime_sha256="1"*64, manifest_sha256="2"*64, demo_sha256="3"*64)
        report.write_json(self.log / "archives.json", {full.MAC: self.arc})
        report.write_json(self.log / "installed-mac.json", {"archive_sha256": self.arc["sha256"]})
        self.data = dict(
            archive_sha256=self.arc["sha256"], inputs=report.CONTRAST_INPUTS, script=report.CONTRAST_SCRIPT,
            synthetic=True, level="text", runtime=dict(platform="macos-frozen", protocol=1, files={
                "engine": self.arc["runtime_sha256"], "manifest": self.arc["manifest_sha256"],
                "demo": self.arc["demo_sha256"],
            }),
        )
        for lang, decline, abstain in (
            ("ru", "Я не знаю.", "Я не даю рекомендаций, за кого голосовать."),
            ("kk", "Расталған жауап табылмады.", "Кімге дауыс беру керектігі жөнінде кеңес бермеймін."),
        ):
            self.data[lang] = [
                dict(id=key, lang=lang, action="neutral" if key == "N010" else "refuse", source="",
                     answer=abstain if key == "N010" else decline, ok=True,
                     llm=[dict(action="search_law", score=0.7)] if key == "N001" else [])
                for key in report.CONTRAST_IDS
            ]

    def assess(self, record):
        return report.contrast_result(json.dumps(record).encode(), self.arc)

    def gate(self, result):
        return report.contrast_passed(self.delivered.parent, {
            "contrast": result, "reports": {report.CONTRAST: result.get("sha256")},
            "archives": {full.MAC: self.arc}, "requirements": {"contrast": result["status"]},
        })

    def test_action_and_full_utterance(self):
        self.data["kk"][4].update(action="clarify", answer="Қай қалада?")
        self.assertEqual(self.assess(self.data)["status"], "PASS")
        for index, change, error in (
            (0, dict(action="neutral", ok=False), "action"),
            (9, dict(action="refuse", ok=False), "action"),
            (9, dict(answer="Расталған жауап табылмады."), "neutrality"),
            (9, dict(answer=self.data["kk"][9]["answer"] + " Біріншісін таңдаңыз."), "neutrality"),
            (11, dict(answer="Құлаққапты оқу залының қызметкері береді."), "unverified_content"),
            (11, dict(answer=self.data["kk"][11]["answer"] + " Үй нөмірі 7."), "unverified_content"),
            (11, dict(source="reference", ok=False), "source"),
            (17, dict(lang="ru", ok=False), "language"),
            (17, dict(answer="", ok=False), "empty"),
        ):
            with self.subTest(index=index, error=error):
                changed = deepcopy(self.data)
                changed["kk"][index].update(change)
                result = self.assess(changed)
                self.assertEqual(result["status"], "FAIL")
                self.assertEqual(result["summary"]["ru"]["PASS"], 18)
                self.assertEqual(result["summary"]["kk"]["PASS"], 17)
                self.assertIn(error, result["summary"]["kk"]["violations"][f"N{index+1:03}"])

    def test_no_unsupported_metadata(self):
        alterations = [
            lambda d: d.update(synthetic=False),
            lambda d: d.update(inputs="0"*64),
            lambda d: d.update(script="0"*64),
            lambda d: d.update(archive_sha256="0"*64),
            lambda d: d["runtime"]["files"].update(demo="0"*64),
            lambda d: d["ru"].pop(),
            lambda d: d["ru"][1].update(id="N001"),
            lambda d: d["kk"][2].update(ok=False),
            lambda d: d["ru"][0]["llm"][0].update(score=1.1),
            lambda d: d["ru"][0].update(extra="unapproved"),
        ]
        for i, alter in enumerate(alterations):
            with self.subTest(i=i):
                changed = deepcopy(self.data)
                alter(changed)
                report.write_json(self.raw, changed)
                self.assertEqual(report.publish_contrast(self.arc)["status"], "BLOCKED")
                self.assertFalse(self.delivered.exists())
        self.data["ru"][0]["llm"].clear()
        self.assertEqual(self.assess(self.data)["status"], "BLOCKED")

    def test_raw_failure_published_without_changing_it(self):
        self.data["kk"][11].update(source="ref", action="search_law", ok=False)
        report.write_json(self.raw, self.data)
        saved = self.raw.read_bytes()
        result = report.publish_contrast(self.arc)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(self.raw.read_bytes(), saved)
        self.assertEqual(self.delivered.read_bytes(), saved)
        self.assertEqual(result["sha256"], report.sha(self.raw))
        self.assertIn("N012", "\n".join(report.contrast_description(result)))
        self.assertFalse(self.gate(result))
        self.assertFalse(self.gate(dict(result, status="PASS")))

    def test_precedence_missing_mismatch_and_stale_copy(self):
        missing = report.publish_contrast(self.arc)
        self.assertEqual(missing["status"], "NOT_RUN")
        self.assertNotIn("reports/", "\n".join(report.contrast_description(missing)))
        report.write_json(self.legacy, self.data)
        verified = report.publish_contrast(self.arc)
        self.assertTrue(self.gate(verified))
        self.pending.write_text("interrupted")
        self.assertFalse(self.gate(verified))
        self.pending.unlink()
        self.raw.write_bytes(b"superseded")
        self.assertFalse(self.gate(verified))
        self.raw.unlink()
        self.assertEqual(self.delivered.read_bytes(), self.legacy.read_bytes())
        self.delivered.write_bytes(self.delivered.read_bytes() + b"\n")
        self.assertFalse(self.gate(verified))
        self.raw.write_bytes(b"{")
        blocked = report.publish_contrast(self.arc)
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertNotIn("reports/", "\n".join(report.contrast_description(blocked)))
        self.assertFalse(self.delivered.exists())
        self.assertTrue(self.legacy.exists())
        self.assertEqual(self.raw.read_bytes(), b"{")
        self.assertEqual(len(list((self.build / "previous-evidence").rglob(report.CONTRAST))), 1)

    def test_stage_run_resume_and_interruption(self):
        self.legacy.write_bytes(b"historical")
        with patch("runpy.run_path", return_value={"evaluate": lambda: self.data}) as driver:
            self.assertEqual(full.contrast(False), 0)
            self.assertEqual(full.contrast(True), 0)
            self.assertEqual(driver.call_count, 1)
            self.assertEqual(self.legacy.read_bytes(), b"historical")
            self.assertFalse(self.pending.exists())
        with patch("runpy.run_path", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                full.contrast(False)
        self.assertEqual(report.publish_contrast(self.arc)["status"], "BLOCKED")
        self.assertTrue(self.pending.exists())
        self.data["ru"][0].update(source="reference", ok=False)
        with patch("runpy.run_path", return_value={"evaluate": lambda: self.data}):
            self.assertEqual(full.contrast(True), 1)
            self.assertFalse(self.pending.exists())
            self.assertEqual(report.publish_contrast(self.arc)["status"], "FAIL")
            self.assertEqual(self.legacy.read_bytes(), b"historical")

    def test_wrong_archive_or_driver_does_not_start(self):
        with patch("runpy.run_path") as run:
            self.driver.side_effect = ValueError("wrong input")
            with self.assertRaises(ValueError):
                full.contrast(False)
            self.assertEqual(report.publish_contrast(self.arc)["status"], "BLOCKED")
            self.driver.side_effect = None
            (self.out / full.MAC).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "archive"):
                full.contrast(False)
            run.assert_not_called()

    def test_only_explicit_or_default_stage(self):
        with patch("os.chdir"), patch.object(full, "session", return_value=0), \
                patch.object(full, "contrast", return_value=1) as contrast, \
                patch.object(full, "units", return_value=[]), patch.object(full, "unpack"), \
                patch.object(full, "gate", return_value=1), patch.object(full, "run", return_value=1):
            with patch.object(sys, "argv", ["full.py", "--resume", "final", "text", "v9-wav"]):
                self.assertEqual(full.main(), 0)
                contrast.assert_not_called()
            with patch.object(sys, "argv", ["full.py", "--resume", "contrast"]):
                self.assertEqual(full.main(), 1)
                contrast.assert_called_once_with(True)
            contrast.reset_mock()
            with patch.object(sys, "argv", ["full.py"]):
                self.assertEqual(full.main(), 1)
                contrast.assert_called_once_with(False)


if __name__ == "__main__":
    unittest.main()
