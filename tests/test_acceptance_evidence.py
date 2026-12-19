"""Small ledger-integrity probes only. No inference, ASR, or real prompts."""
from copy import deepcopy
import unittest

from scripts import report as audit


class EvidenceChecks(unittest.TestCase):
    def setUp(self):
        self.case = {"id": "fixture", "group": "unit", "layer": "speech"}
        self.item = {"level": "text", "results": {}, "summary": {}}
        for lang in audit.LANGS:
            self.case[lang] = [
                dict(input="first", actions=["search_law"], sources=["record"], voice=lang),
                dict(input="second", actions=["repeat"], sources=["record"], voice=lang),
            ]
            steps = [
                dict(input=s["input"], transcript=s["input"], action=s["actions"][0],
                     expected=s["actions"], answer="value", source="verified", sources=s["sources"],
                     errors=[], lang=lang, llm=[] if n else [dict(action="search_law", ms=7, score=0.8)])
                for n, s in enumerate(self.case[lang])
            ]
            self.item["results"][lang] = [
                dict(id="fixture", group="unit", status="PASS", dialogue="installed", steps=steps)
            ]
            self.item["summary"][lang] = audit.stats(self.item["results"][lang])

    def test_valid_command_bypasses_llm(self):
        audit.check_rows(self.item, [self.case], "fixture")
        self.assertEqual(self.item["summary"]["kk"]["llm_calls"], 1)
        rows = self.item["results"]["kk"]
        self.assertTrue(audit.measured_router_call(rows))
        rows[0]["steps"][0]["llm"] = [{}]
        self.assertFalse(audit.measured_router_call(rows))

    def test_truncated_or_relabelled_pass(self):
        for bad in ("missing", "changed", "source", "unexpected", "error"):
            with self.subTest(bad=bad):
                run = deepcopy(self.item)
                steps = run["results"]["ru"][0]["steps"]
                if bad == "missing":
                    steps.pop()
                elif bad == "changed":
                    steps[0]["input"] = "changed"
                elif bad == "source":
                    steps[1]["sources"] = []
                elif bad == "unexpected":
                    steps[1]["action"] = "retry"
                else:
                    steps[1]["errors"] = ["action"]
                # Even a matching summary cannot repair a wrong row.
                run["summary"]["ru"] = audit.stats(run["results"]["ru"])
                with self.assertRaises(ValueError):
                    audit.check_rows(run, [self.case], "fixture")

    def test_audio_and_input_language(self):
        self.item["level"] = "wav"
        for lang, rows in self.item["results"].items():
            for step in rows[0]["steps"]:
                step.update(asr="MFCC-DTW", asr_lang="ru", tts=["voice"], duration_s=1,
                            input_sha256="0" * 64, output_sha256="1" * 64)
            self.item["summary"][lang] = audit.stats(rows)
        audit.check_rows(self.item, [self.case], "fixture")
        row = self.item["results"]["kk"][0]
        self.assertEqual(row["steps"][0]["input_lang"], "kk")
        self.assertEqual(row["steps"][0]["asr_lang"], "ru")
        del row["steps"][0]["output_sha256"]
        with self.assertRaisesRegex(ValueError, "audio"):
            audit.check_rows(self.item, [self.case], "fixture")
        # Keep the failed measurement reportable.
        row["status"] = "FAIL"
        row["steps"][0]["errors"] = ["tts_engine"]
        self.item["summary"]["kk"] = audit.stats([row])
        audit.check_rows(self.item, [self.case], "fixture")

    def test_reverse_coverage(self):
        reverse = dict(complete=True, file_hashes_verified=True, protocol_sha256="protocol",
                       metadata=dict(protocol={"level": "wav"}, only=None, reverse_components={}),
                       summary={}, results={})
        self.item["level"] = "wav"
        for lang in audit.LANGS:
            reverse["results"][lang] = {}
            for n, step in enumerate(self.item["results"][lang][0]["steps"], 1):
                step.update(asr="giga-vosk/ctc", output_sha256=str(n) * 64)
                reverse["results"][lang][f"fixture-{n}"] = dict(
                    input_engine=step["asr"], sha256=step["output_sha256"], status="PASS",
                    errors=[], reverse_engine="faster-whisper-small", reverse_text="text",
                )
            reverse["summary"][lang] = dict(PASS=2, NOT_RUN=0, FAIL=0, BLOCKED=0,
                                             independent_transcriptions=2, errors={})
        audit.check_reverse(reverse, self.item, "protocol", "fixture")
        for bad in ("coverage", "summary", "hash", "decoder", "header"):
            with self.subTest(bad=bad):
                wrong = deepcopy(reverse)
                rows = wrong["results"]["kk"]
                if bad == "coverage":
                    rows.pop("fixture-1")
                elif bad == "summary":
                    wrong["summary"]["ru"]["PASS"] = 50
                elif bad == "hash":
                    rows["fixture-1"]["sha256"] = rows["fixture-2"]["sha256"]
                elif bad == "decoder":
                    rows["fixture-2"]["reverse_engine"] = rows["fixture-2"]["input_engine"]
                else:
                    wrong["metadata"]["protocol"]["level"] = "text"
                with self.assertRaises(ValueError):
                    audit.check_reverse(wrong, self.item, "protocol", "fixture")

    def test_virtual_summary(self):
        self.case["layer"] = "interactive"
        metadata = dict(physical="NOT_RUN", origin="synthetic", level="virtual callback PCM",
                        langs=list(audit.LANGS), subset=["fixture"], sha256="sample")
        row = dict(id="fixture", status="FAIL", errors=["fixture"])
        item = dict(metadata=metadata, results={l: [row] for l in audit.LANGS},
                    summary={l: audit.numbers([row]) for l in audit.LANGS})
        audit.check_virtual(item, "sample", [self.case])
        item["summary"]["ru"]["PASS"] = 1
        with self.assertRaisesRegex(ValueError, "summary"):
            audit.check_virtual(item, "sample", [self.case])


if __name__ == "__main__":
    unittest.main()
