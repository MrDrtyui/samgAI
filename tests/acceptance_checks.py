"""Метатесты. Не подменяют прогон самих сценариев."""

import json
import sys
import tempfile
import unittest
from collections import defaultdict
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(1, str(Path(__file__).resolve().parent))
import acceptance_reverse as reverse

from acceptance import (
    FRESH_V7_INPUTS,
    FRESH_V8_INPUTS,
    FRESH_V9_INPUTS,
    HASHES,
    ROOT,
    article_intact,
    clock,
    confirmed_words,
    entities,
    fact_match,
    fixture,
    hash_file,
    load_cases,
    materials,
    reference_audio,
    reuse_recording,
    source_match,
    stats,
    suite_flags,
    verified_source,
)


class AcceptanceChecks(unittest.TestCase):
    def test_structure(self):
        for options, size in (
            ({}, 100),
            ({"independent": True}, 16),
            ({"unseen": True}, 16),
            ({"fresh": True}, 16),
            ({"fresh_v3": True}, 16),
            ({"fresh_v4": True}, 16),
            ({"fresh_v5": True}, 16),
            ({"fresh_v6": True}, 16),
            ({"fresh_v7": True}, 16),
            ({"fresh_v8": True}, 16),
            ({"fresh_v9": True}, 16),
        ):
            _, cases = load_cases(**options)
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

    def test_suite_options(self):
        options = ("independent", "unseen", "fresh", "fresh_v3", "fresh_v4", "fresh_v5", "fresh_v6", "fresh_v7", "fresh_v8", "fresh_v9")
        for left, right in combinations(options, 2):
            with self.assertRaises(ValueError):
                load_cases(**{left: True, right: True})
        self.assertEqual(load_cases(False, False, True), load_cases(fresh=True))
        for selected in (None, *options):
            args = SimpleNamespace(**{name: name == selected for name in options})
            fields = suite_flags(args)
            expected = {name: name == selected for name in options[:3]}
            if selected in ("fresh_v3", "fresh_v4", "fresh_v5", "fresh_v6", "fresh_v7", "fresh_v8", "fresh_v9"):
                expected[selected] = True
            self.assertEqual(fields, expected)
            digest, cases = load_cases(**fields)
            if selected in ("fresh_v3", "fresh_v4", "fresh_v5", "fresh_v6", "fresh_v7", "fresh_v8", "fresh_v9"):
                start = (int(selected[-1]) - 1) * 100 + 1
                self.assertEqual(
                    [c["id"] for c in cases],
                    [f"U{i}" for i in range(start, start + 16)],
                )
                self.assertEqual(digest, HASHES[selected.replace("_", "-")])
                for lang in ("ru", "kk"):
                    self.assertEqual(sum(len(c[lang]) for c in cases), 25)

    def test_legacy_flags(self):
        legacy = {"independent": False, "unseen": False, "fresh": False}
        for options in (legacy, {**legacy, "fresh_v3": True}, {**legacy, "fresh_v6": True}, {**legacy, "fresh_v7": True},
                        {**legacy, "fresh_v8": True}, {**legacy, "fresh_v9": True}):
            self.assertEqual(suite_flags(SimpleNamespace(**options)), options)
        self.assertEqual(
            load_cases(False, False, False, True), load_cases(fresh_v3=True)
        )

    def test_formant_identity(self):
        self.assertEqual(reverse.FRESH_V7_SHA256, FRESH_V7_INPUTS)
        self.assertEqual(reverse.FRESH_V8_SHA256, FRESH_V8_INPUTS)
        self.assertEqual(reverse.FRESH_V9_SHA256, FRESH_V9_INPUTS)
        for flag, stem, folder, expected in [
            ("unseen", "unseen", "external", reverse.EXTERNAL_SHA256),
            ("fresh", "fresh-v2", "external-v2", reverse.FRESH_SHA256),
            ("fresh_v3", "fresh-v3", "external-v3", reverse.FRESH_V3_SHA256),
            ("fresh_v4", "fresh-v4", "external-v4", reverse.FRESH_V4_SHA256),
            ("fresh_v5", "fresh-v5", "external-v5", reverse.FRESH_V5_SHA256),
            ("fresh_v6", "fresh-v6", "external-v6", reverse.FRESH_V6_SHA256),
            ("fresh_v7", "fresh-v7", "external-v7", reverse.FRESH_V7_SHA256),
            ("fresh_v8", "fresh-v8", "external-v8", reverse.FRESH_V8_SHA256),
            ("fresh_v9", "fresh-v9", "external-v9", reverse.FRESH_V9_SHA256),
        ]:
            header = {"origin": "synthetic", "generated": False, "sha256": HASHES[stem]}
            header[flag] = True
            path, checksum = reverse.external_spec(header)
            self.assertEqual(path, ROOT / "build" / folder)
            self.assertEqual(checksum, expected)
            for bad in (
                {"origin": "human"},
                {"generated": True},
                {"sha256": HASHES["acceptance-v1"]},
                {"independent": True},
                {flag: False},
                {"fresh_v6" if flag == "fresh_v7" else "fresh_v7": True},
                {"fresh_v7" if flag == "fresh_v8" else "fresh_v8": True},
                {"fresh_v8" if flag == "fresh_v9" else "fresh_v9": True},
                {"unseen" if flag != "unseen" else "fresh": True},
            ):
                with self.assertRaises(ValueError):
                    reverse.external_spec({**header, **bad})

    def test_v9_preserves_rubric(self):
        def criteria(cases):
            return [
                {
                    **{k: v for k, v in c.items() if k not in ("ru", "kk", "id")},
                    **{lang: [{k: v for k, v in step.items() if k != "input"} for step in c[lang]]
                       for lang in ("ru", "kk")},
                }
                for c in cases
            ]

        old = load_cases(fresh_v8=True)[1]
        new = load_cases(fresh_v9=True)[1]
        self.assertEqual(criteria(old), criteria(new))
        prompts = lambda series: {s["input"].casefold() for c in series for l in ("ru", "kk") for s in c[l]}
        self.assertEqual(len(prompts(new)), 50)
        self.assertFalse(prompts(old).intersection(prompts(new)))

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

    def test_number_language(self):
        for text, lang, numbers in [
            ("Где он?", "ru", []),
            ("Участок сорок пять. На какой он улице?", "ru", ["45"]),
            ("Он третий.", "ru", ["3"]),
            ("Участок десять", "ru", ["10"]),
            ("Он", "kk", ["10"]),
            ("он үш", "ru", ["13"]),
            ("он бірінші", "kk", ["11"]),
            ("екі жүз он", "kk", ["210"]),
            ("бір мың екі жүз тоқсан төрт", "kk", ["1294"]),
        ]:
            with self.subTest(text=text, lang=lang):
                self.assertEqual(entities(text, lang)["number"], numbers)
        self.assertTrue(confirmed_words("Он здесь", "он здесь.", "ru"))
        self.assertFalse(confirmed_words("Он здесь", "10 здесь.", "ru"))
        self.assertTrue(confirmed_words("Он үш", "13.", "kk"))

    def test_reverse_no_facts(self):
        step = {"facts": [], "forbid": []}
        for expected, heard, lang, status in [
            ("Учаске нөмірін атаңыз.", "Уйчас ки нюмернатанас.", "kk", "BLOCKED"),
            ("Учаске нөмірін атаңыз.", "учаске нөмірін атаңыз", "kk", "PASS"),
            ("Ответ не найден.", "Ответ найден.", "ru", "BLOCKED"),
            ("Сначала один, потом два.", "Сначала 1, потом 2!", "ru", "PASS"),
            ("Назовите номер участка.", "участка номер назовите", "ru", "BLOCKED"),
            ("Список недоступен.", "Список недоступен. 45", "ru", "BLOCKED"),
            ("Повторите.", "...", "ru", "BLOCKED"),
        ]:
            with self.subTest(lang=lang, status=status):
                report = reverse.assess_content(expected, heard, step, lang, [])
                self.assertEqual(report["status"], status)
                self.assertEqual(
                    "unverified_words" in report["errors"], status == "BLOCKED"
                )
        for test, expected, heard, errors, tag in [
            (step, "Дом 17", "дом 7", [], "number"),
            (step, "Ирина Морская", "Ирина", [], "surname"),
            (step, "Ответ найден", "", ["uncertain"], "uncertain"),
            (step, "Адрес", "Адрес", ["voice_language"], "voice_language"),
            ({"facts": [], "forbid": ["да"]}, "нет", "да", [], "forbidden"),
            ({"facts": ["нет"], "forbid": []}, "нет", "да", [], "fact"),
        ]:
            report = reverse.assess_content(expected, heard, test, "ru", errors)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn(tag, report["errors"])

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
