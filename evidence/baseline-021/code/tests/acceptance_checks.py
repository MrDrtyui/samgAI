"""Метатесты. Не подменяют прогон самих сценариев."""

import json
import sys
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acceptance import (
    ROOT,
    article_intact,
    clock,
    fact_match,
    fixture,
    hash_file,
    load_cases,
    materials,
    reference_audio,
    reuse_recording,
    source_match,
    stats,
    verified_source,
)


class AcceptanceChecks(unittest.TestCase):
    def test_structure(self):
        for independent, size in ((False, 100), (True, 16)):
            _, cases = load_cases(independent)
            self.assertEqual(len(cases), size)
            self.assertEqual(len({c["id"] for c in cases}), size)
            for c in cases:
                self.assertTrue(c["check"] and c["precondition"])
                self.assertEqual(len(c["ru"]), len(c["kk"]))
                self.assertEqual(
                    [s["actions"] for s in c["ru"]], [s["actions"] for s in c["kk"]]
                )
                for lang in ("ru", "kk"):
                    for step in c[lang]:
                        self.assertTrue(step["input"] and step["actions"])
                        self.assertEqual(step["voice"] + "-KZ", step["locale"])
                        self.assertIn("forbid", step)
                        self.assertIn("facts", step)
                        self.assertIn("sources", step)

    def test_splits(self):
        families = defaultdict(set)
        lines = {}
        for split in ("train", "dev", "test"):
            samples = (
                (ROOT / "datasets" / f"{split}.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            )
            for line in samples:
                sample = json.loads(line)
                self.assertTrue(sample["synthetic"])
                self.assertEqual(sample["split"], split)
                families[sample["family"]].add((sample["lang"], split))
                for turn in sample["turns"]:
                    self.assertTrue(
                        turn["source"] and turn["expected_action"] and turn["lang"]
                    )
                    text = turn["input"].casefold()
                    self.assertEqual(lines.setdefault(text, split), split)
        for group in families.values():
            self.assertEqual(len({s for _, s in group}), 1)
            self.assertEqual({l for l, _ in group}, {"ru", "kk"})

    def test_bounds(self):
        before = clock("midnight-rollover", 0)
        after = clock("midnight-rollover", 1)
        self.assertEqual((after - before).total_seconds(), 60)
        self.assertEqual(after, clock("campaign-after", 0))

    def test_clean_snapshot(self):
        snapshots = {}
        with (
            tempfile.TemporaryDirectory() as first,
            tempfile.TemporaryDirectory() as second,
        ):
            old = fixture("demo", Path(first), None, snapshots)
            old.store.publish(materials.empty(), [], None)
            new = fixture("campaign-after", Path(second), None, snapshots)
            self.assertEqual(new.d, materials.demo(ROOT))
            self.assertEqual(old.store.load()[1], materials.empty())
            self.assertEqual(len(snapshots), 1)

    def test_recordings(self):
        digest, _ = load_cases()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".samgai-synthetic").write_text(digest)
            audio = Path("ru/S001-1.wav")
            source = root / audio
            source.parent.mkdir()
            # Контроль целостности байтов без имитации воспроизведения.
            source.write_bytes(b"integrity test")
            target = root / "copy"
            protocol = root / "run.json"
            step = {
                "input": "q",
                "input_tts": "engine",
                "input_speaker": 0,
                "input_sha256": hash_file(source),
            }
            files = {
                f"models/tts-{l}/voice{ext}": "abc"
                for l in ("ru", "kk")
                for ext in (".onnx", ".onnx.json")
            }
            files["pronunciation.json"] = "abc"
            report = {
                "level": "wav",
                "origin": "synthetic",
                "generated": True,
                "sha256": digest,
                "files": files,
                "results": {"ru": [{"id": "S001", "steps": [step]}]},
            }
            protocol.write_text(json.dumps(report))
            ref = reference_audio(protocol, root, digest, files)[audio]
            self.assertFalse(reuse_recording(ref, target, "other", "engine", 0))
            self.assertFalse(reuse_recording(ref, target, "q", "other", 0))
            self.assertFalse(reuse_recording(ref, target, "q", "engine", 1))
            self.assertTrue(reuse_recording(ref, target, "q", "engine", 0))
            self.assertEqual(source.read_bytes(), target.read_bytes())
            source.write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                reuse_recording(ref, target, "q", "engine", 0)
            files["models/tts-kk/voice.onnx"] = "wrong weights"
            with self.assertRaises(ValueError):
                reference_audio(protocol, root, digest, files)

    def test_reverse_statistics(self):
        item = {
            "action": "read_source",
            "expected": ["read_source"],
            "sources": ["law:1"],
            "source": "test",
            "reverse_text": "",
            "errors": ["reverse_transcription"],
        }
        result = stats([{"status": "FAIL", "steps": [item]}])
        self.assertEqual(result["FAIL"], 1)
        self.assertEqual(result["confident_text_wrong"], 0)
        self.assertEqual(result["reverse_mismatch"], 1)

    def test_values(self):
        self.assertTrue(fact_match("возврат|вернит", "Верните гарнитуру"))
        self.assertFalse(fact_match("7", "Дом 17"))
        self.assertFalse(fact_match("кулак", "құлақ"))
        self.assertFalse(source_match("law:2", "статья 2-1"))
        self.assertFalse(source_match("law:1.2", "1-бап, 2-тармақша"))
        self.assertTrue(source_match("law:1.2.3", "1-бап, 2-тармақ, 3-тармақша"))
        self.assertFalse(source_match("candidates:1,2", "записи 1, 23"))
        self.assertFalse(source_match("station:1", "запись 10"))

    def test_edition_and_language(self):
        d = materials.demo(ROOT)
        step = {"sources": ["law:3"], "voice": "ru"}
        self.assertTrue(
            verified_source(step, "Учебная памятка, редакция 2026-01-01, статья 3", d)
        )
        self.assertFalse(
            verified_source(step, "Учебная памятка, редакция 2026-02-01, статья 3", d)
        )
        self.assertFalse(verified_source(step, "Оқу жадынамасы, 2026-01-01, 3-бап", d))

    def test_omitted_condition(self):
        d = materials.demo(ROOT)
        for lang in ["ru", "kk"]:
            material = next(
                m for m in d["materials"] if m["type"] == "law" and m["lang"] == lang
            )
            rows = [
                r["text"] for r in material["rows"] if r["article"] == "3" and r["text"]
            ]
            step = {"voice": lang, "sources": ["law:3"]}
            self.assertTrue(article_intact(step, " ".join(rows), d, "search_law"))
            self.assertFalse(article_intact(step, " ".join(rows[:1]), d, "search_law"))
            self.assertFalse(
                article_intact(step, " ".join(rows[::-1]), d, "search_law")
            )
            self.assertFalse(
                article_intact(
                    step,
                    " ".join(rows).replace("кроме", "").replace("қоспағанда", ""),
                    d,
                    "search_law",
                )
            )


if __name__ == "__main__":
    unittest.main()
