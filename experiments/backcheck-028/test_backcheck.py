"""Offline controls. Tiny PCM buffers and invented words only, no external inference."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backcheck as b

RU = "ru_RU-denis-medium"
KK = "kk_KZ-issai-high"


def pcm(gap=0, voices=(RU,), lang="ru"):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setframerate(16000)
        out.setsampwidth(2)
        out.setnchannels(1)
        out.writeframes((gap.to_bytes(2, "little") * 2240).join([b"\xc0\x04" * 64] * len(voices)))
    raw = buf.getvalue()
    return raw, {"output_sha256": b.sha(raw), "tts": voices, "tts_gap_frames": 2240,
                 "tts_chunk_frames": [64] * len(voices), "lang": lang}


def episode(first="волна", second="лес", original=None):
    orig = "лес волна"
    source = dict(input="private", answer=orig, action="search_law", source="test",
                  output_sha256="a" * 64, asr="giga-vosk/agreement", errors=[])
    spec = dict(facts=["лес", "волна"], forbid=[], voice="ru")
    def reverse(text, tiny):
        return dict(sha256=source["output_sha256"], input_engine=source["asr"],
                    reverse_engine="whisper.cpp" if tiny else "faster-whisper-small",
                    expected_entities=b.oracle.entities(orig, "ru"),
                    actual_entities=b.oracle.entities(text, "ru"), reverse_text=text,
                    status="PASS" if text == orig else "FAIL", errors=[] if text == orig else ["fact"])
    reverse_rows = dict(tiny=reverse(first, True), small=reverse(second, False))
    if original is not None:
        reverse_rows["selected"] = reverse(original, False)
    return b.analyze_turn(source, spec, "ru", "S001", 1, "b" * 64, 64, "ru", reverse_rows)


class BackCheckTests(unittest.TestCase):
    def test_audio_integrity_and_real_voice(self):
        raw, row = pcm(voices=(KK, RU), lang=None)
        self.assertEqual(b.audio(raw, row)[1:], (2368, "dual"))
        with self.assertRaises(ValueError):
            b.audio(raw + b"x", row)
        with self.assertRaises(ValueError):
            b.audio(*pcm(gap=1, voices=(KK, RU), lang=None))
        with self.assertRaises(ValueError):
            b.audio(*pcm(voices=(RU, KK), lang=None))
        with self.assertRaises(ValueError):
            b.audio(*pcm(voices=(KK,)))
        self.assertEqual(b.audio(*pcm(voices=(KK,), lang="kk"))[2], "kk")

    def test_two_different_anchor_omissions(self):
        row = episode()
        self.assertEqual(row["shared_flags"], ["fact"])
        self.assertEqual(row["tiny_only"], [2])
        self.assertEqual(row["small_only"], [1])
        self.assertFalse(row["both_missed"])
        self.assertEqual(b.overlap([row])["both_fact_no_common_issued_gap"], 1)
        self.assertNotIn("волна", json.dumps(row, ensure_ascii=False))
        self.assertNotIn("private", json.dumps(row))

    def test_same_omissions_and_no_preexisting_credit(self):
        row = episode(second="волна")
        self.assertEqual(row["both_missed"], [1])
        self.assertEqual(row["both_found"], [2])
        result = b.overlap([row, dict(row, clean=False, missing_before=[1], both_missed=[])])
        self.assertEqual(result["prior_missing"], 1)
        self.assertEqual(result["clean_anchors"], 2)
        self.assertEqual(result["clean_anchors_by_support"]["both_missed"], 1)

    def test_selected_and_all_small_repetition(self):
        changed = episode(original="лес волна")
        self.assertEqual(changed["small_repeat"], dict(transcript=False, status=False, flags=False))
        repeated = episode(original="лес")
        self.assertEqual(b.overlap([changed, repeated])["repeated_small"],
                         dict(transcript=1, status=1, flags=1))

    def test_dual_uncertainty_is_per_segment(self):
        rec = dict(sha256="test", input_engine="a", reverse_engine="faster-whisper-small",
                   expected_entities=b.oracle.entities("слово", None),
                   actual_entities=b.oracle.entities(" ", None), reverse_text=" ", status="FAIL",
                   errors=["uncertain", "uncertain", "unverified_words"])
        row = dict(output_sha256="test", asr="a", answer="слово")
        spec = dict(voice="ru", facts=[], forbid=[])
        self.assertEqual(b.audit_reverse(row, rec, spec, "dual", False)["uncertain_parts"], 2)
        for bad in [dict(rec, sha256="changed"), dict(rec, errors=["unverified_words"]),
                    dict(rec, input_engine="b"), dict(rec, status="PASS")]:
            with self.assertRaises(ValueError):
                b.audit_reverse(row, bad, spec, "dual", False)

    def test_specific_wrong_sequences(self):
        def entry(seq):
            return dict(expected_entities={"number": ["7"]}, actual_entities={"number": seq})
        for x, y, expected in [([], [], "both_empty"), (["2"], ["2"], "same_wrong"),
                                (["2"], ["1"], "different_wrong"), (["7"], ["2"], "tiny_only"),
                                (["2"], ["7"], "small_only"), (["7"], ["7"], "both")]:
            self.assertEqual(b.compare_entity(entry(x), entry(y), "number"), expected)

    def test_diverse_playlist_with_duplicates_and_switch(self):
        r = episode()
        switched = dict(r, lang="kk", action="select", step=2, pcm_sha256="c", text_sha256="w")
        duplicate_text = dict(r, action="read_source", pcm_sha256="d")
        duplicate_pcm = dict(r, action="find_precinct", text_sha256="x")
        items = b.priorities([r, switched, duplicate_text], "ru")
        self.assertEqual([x["reason"] for x in items], ["law", "member"])
        self.assertEqual(items[1]["lang"], "kk")
        self.assertEqual(items[1]["step"], 2)
        self.assertEqual(set(items[1]), {"id", "lang", "step", "reason", "wav_sha256"})
        self.assertEqual(len(b.priorities([r, duplicate_pcm], "ru")), 1)
        self.assertEqual(b.priorities([switched], "kk"), [])

    def test_variability_requires_distinct_signals_and_same_check(self):
        x = episode()
        y = dict(episode(first="лес волна"), pcm_sha256="different")
        for invalid in [dict(y, pcm_sha256=x["pcm_sha256"]), dict(y, voice="kk"),
                        dict(y, criteria_sha256="other")]:
            self.assertEqual(b.variability([x, invalid])["comparable_repeated_groups"], 0)
        stats = b.variability([x, y])
        self.assertEqual(stats["tiny"]["status_changed"], 1)
        self.assertEqual(stats["small"]["status_changed"], 0)

    def test_full_format_has_independent_outcomes(self):
        rows = [episode(), episode("лес волна", "лес волна", "лес волна")]
        with patch.object(b, "validate_source", return_value=([], {}, {}, {})), \
             patch.object(b, "read_turns", return_value=rows):
            with self.assertRaisesRegex(ValueError, "paired count"):
                b.calculate(Path.cwd(), False)
        with self.assertRaises(ValueError):
            b.overlap([{"voice": "ru"}])


    def test_full_formatter_in_memory_with_no_saved_measurements(self):
        # Synthetic unit controls exercise serialization only. Never touch the real logs.
        rows = []
        for lang in b.LANGS:
            for step in range(1, 135):
                selected = step <= 35
                row = episode(original="лес" if selected else None)
                row.update(voice=lang, lang=lang, step=step)
                rows.append(row)
        writes = {}
        read = Path.read_bytes

        def memory_read(path):
            return writes[path] if path in writes else read(path)

        def memory_write(path, raw):
            self.assertEqual(path.parent, b.HERE)
            writes[path] = raw
            return len(raw)

        with patch.object(b, "validate_source", return_value=([], {}, {}, {})), \
             patch.object(b, "read_turns", return_value=rows), \
             patch.object(Path, "read_bytes", memory_read), \
             patch.object(Path, "write_bytes", memory_write), redirect_stdout(io.StringIO()):
            with patch.object(sys, "argv", ["backcheck.py", "--write"]):
                b.main()
            with patch.object(sys, "argv", ["backcheck.py"]):
                b.main()
        self.assertEqual({k.name for k in writes}, {"results.json", "REPORT.md", "SHA256SUMS"})
        report = json.loads(writes[b.HERE / "results.json"])
        self.assertEqual(report["scope"], "full")
        self.assertEqual(len(report["rows"]), 268)
        self.assertEqual(set(report["priorities"]), {"ru", "kk", "dual"})
        self.assertEqual(report["languages"]["kk"]["paired"]["n"], 134)
        self.assertNotIn("волна", writes[b.HERE / "results.json"].decode("utf8"))


if __name__ == "__main__":
    unittest.main()
