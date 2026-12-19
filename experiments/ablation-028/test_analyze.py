"""No generation or inference. Exercise the pairing logic and archived protocol checks."""

from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analyze as a


class PairedTests(unittest.TestCase):
    def test_class_not_offered_or_below_threshold(self):
        row = dict(llm=[dict(action="find_precinct", score=.649999)])
        self.assertEqual(a.route(row, "find_precinct"), "same_low")
        self.assertEqual(a.route(row, "switch"), "not_in_tools")
        row["llm"][0]["score"] = .65
        self.assertEqual(a.route(row, "find_precinct"), "same_high")
        self.assertEqual(a.route(row, "search_law"), "other_high")
        self.assertEqual(a.route({"llm": []}, "search_law"), "no_call")
        row["llm"][0]["action"] = "private"
        with self.assertRaises(ValueError):
            a.route(row, "find_precinct")

    def test_unchanged_answer_still_fails_entity(self):
        item = {"id": "U000", "ru": [
            dict(actions=["refuse"], facts=[], sources=[], voice="ru"),
            dict(actions=["repeat"], facts=["1"], sources=[], voice="ru"),
        ]}
        common = dict(answer="private", input="private", transcript="private", lang="ru",
                      source="", action="refuse", llm=[], errors=[])
        refer = dict(common, answer="1", action="repeat")
        header = dict(asr_lang="ru", tts=[a.VOICE["ru"]], input_sha256="test",
                      expected_entities={"number": ["9"], "surname": []},
                      actual_entities={"number": [], "surname": []})
        bad = dict(common, **header, errors=["asr_entity"])
        retry = dict(common, **header, errors=["asr_uncertain"], action="retry",
                     uncertain_number=True, transcript="")
        manifest = {"files": {f"ru/U000-{n}.wav": dict(sha256="test", voice="ru") for n in (1, 2)}}
        rows = list(a.pair_case(item, "ru", dict(steps=[common, refer]), dict(steps=[bad, retry]),
                                None, manifest))
        result = a.categories(rows)
        self.assertEqual(result["cells"], {"PF": 2})
        self.assertEqual(result["extra_entity_only"], 1)
        self.assertEqual(result["extra_same_output"], 1)
        self.assertEqual(result["extra_first"], 1)
        summary = a.summarize(rows, "wav")
        self.assertEqual(summary["failed_positions"], {"first": 1, "after_bad_first": 1})
        self.assertEqual(summary["missing_on_retry"], 1)
        self.assertNotIn("private", json.dumps(rows))
        self.assertNotIn("private", json.dumps(summary))

    def test_anchors_and_changes(self):
        self.assertEqual(a.missing_facts(dict(facts=["ёж|ёжик", "дом", "1"]), "Ежик дома 10"), 1)
        self.assertEqual(a.entity_change([], ["1"]), "added")
        self.assertEqual(a.entity_change(["1", "3"], ["3", "1"]), "changed")
        self.assertEqual(a.entity_change(["1"], []), "lost")
        self.assertEqual(a.entity_change(["1"], ["1"]), "same")
        self.assertEqual(a.entity_change([], []), "absent")

    def test_archive_and_reverse_integrity(self):
        base = a.ROOT / "evidence/baseline-027"
        old, fixtures, wav = a.collect(a.ROOT, base, base, 8, "027", True)
        for lang in a.LANGS:
            with self.subTest(lang=lang):
                sample = old["languages"][lang]
                self.assertEqual(sum(sample["pair"]["cells"].values()), 25)
                self.assertEqual(sum(sample["pair"]["reverse"]["states"].values()), 25)
                for side in ("text", "wav"):
                    d = sample[side]
                    self.assertEqual(sum(d["failed_routes"].values()), d["failed"])
                    self.assertEqual(sum(d["failed_positions"].values()), d["failed"])
                bad = deepcopy(wav)
                bad["results"][lang][0]["steps"][0]["input"] += "private"
                with self.assertRaises(ValueError):
                    a.validate_cases(bad, lang, fixtures)
                current = wav["results"][lang][0]
                reverse = a.load(base / "reverse-v8-wav.json")[0]["results"][lang]
                first = reverse[f"{current['id']}-1"]
                with self.assertRaises(ValueError):
                    a.pack_reverse(dict(first, sha256="mismatch"), current["steps"][0])

    def test_cross_release_not_comparable(self):
        base = a.ROOT / "evidence/baseline-027"
        archive = a.load(base / "archives.json")[0]["Samgai-macOS-arm64.zip"]
        text = a.load(base / "v8-text.json")[0]
        wav, sha = a.load(base / "v8-wav.json")
        reverse = a.load(base / "reverse-v8-wav.json")[0]
        with self.assertRaises(ValueError):
            a.validate_header(8, "028", archive, text, wav, reverse, sha)
        with self.assertRaises(ValueError):
            a.validate_header(8, "027", archive, text, wav, reverse, "stale")
        with self.assertRaises(ValueError):
            a.validate_header(8, "027", archive, text, wav, dict(reverse, complete=False), sha)

    def test_installation_receipts_cannot_be_mixed(self):
        book = {k: dict(sha256="zip-" + k, manifest_sha256="manifest-" + k, demo_sha256="demo")
                for k in (a.MAC, a.WIN)}
        app = dict(archive_sha256=book[a.MAC]["sha256"],
                   tests=[dict(test=key, code=int(key not in ("first", "restart")),
                               passed=True, audit_denials=0) for key in sorted(a.INSTALL_TESTS)])
        auto = dict(archive_sha256=book[a.MAC]["sha256"], windows_archive_sha256=book[a.WIN]["sha256"],
                    manifest_sha256=book[a.MAC]["manifest_sha256"], status="PASS", errors=[])
        files = {"engine.py": "engine", "session.py": "session", "voice_worker.py": "voice",
                 "pronunciation.json": "terms", "encoder/tokenizer.json": "tokens",
                 "encoder/model_quantized.onnx": "embedding"}
        audit = dict(version="0.2.8", mac_version="0.2.8", archive_protocol_sha256="inventory",
                     engine_sha256="engine", session_sha256="session", voice_worker_sha256="voice",
                     archives={})
        for k, meta in book.items():
            audit["archives"][k] = dict(
                zip_sha256_measured=meta["sha256"], zip_sha256_from_archives_json=meta["sha256"],
                demo_sha256="demo", manifest_sha256=meta["manifest_sha256"], pronunciation_sha256="terms",
                semantic_sha256={"semantic/tokenizer.json": "tokens", "semantic/model_quantized.onnx": "embedding"},
                zip_member_sha256={"Samgai/" + k: v for k, v in files.items()},
            )
        packets = [book, "inventory", app, auto, audit, files]
        a.validate_installation(*packets)
        for i, path in (
            (0, (a.MAC, "sha256")), (0, (a.WIN, "manifest_sha256")),
            (2, ("tests", 1, "passed")), (2, ("archive_sha256",)),
            (3, ("manifest_sha256",)), (3, ("status",)), (3, ("windows_archive_sha256",)),
            (4, ("archive_protocol_sha256",)), (4, ("mac_version",)), (4, ("engine_sha256",)),
            (4, ("archives", a.MAC, "zip_sha256_measured")),
            (4, ("archives", a.WIN, "zip_member_sha256", "Samgai/session.py")),
            (5, ("voice_worker.py",)), (5, ("encoder/model_quantized.onnx",)),
        ):
            with self.subTest(case=i, path=path):
                changed = deepcopy(packets)
                item = changed[i]
                for key in path[:-1]:
                    item = item[key]
                item[path[-1]] = "stale"
                with self.assertRaises(ValueError):
                    a.validate_installation(*changed)

    def test_failure_on_transcript_injection(self):
        base = a.ROOT / "evidence/baseline-027"
        text = a.load(base / "v8-text.json")[0]
        fixtures = a.load(a.ROOT / "tests/fresh-v8.json")[0]["cases"]
        for name, value in (("action", "private"), ("errors", ["private"]),
                            ("transcript", "private")):
            data = deepcopy(text)
            data["results"]["ru"][0]["steps"][0][name] = value
            with self.assertRaises(ValueError):
                a.validate_cases(data, "ru", fixtures)


if __name__ == "__main__":
    unittest.main(verbosity=2)
