"""Offline replay of optional release listening diagnostics on measured evidence."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from copy import deepcopy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.listening_review import build, priority_links
from scripts.report import FULL_SMALL, check_reverse, read, second_pass, sha
from scripts.verify_docs import read_page

EVIDENCE = ROOT / "evidence"
QUEUE = ROOT / "experiments/backcheck-028/results.json"
STRICT = False


class Listen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = read(EVIDENCE / "final.json")
        cls.extra = read(EVIDENCE / "v9-wav.json")
        cls.reverse = {}
        for key, data in (("final", cls.main), ("v9-wav", cls.extra)):
            item = read(EVIDENCE / f"reverse-{key}.json")
            check_reverse(item, data, sha(EVIDENCE / f"{key}.json"), key)
            item["engine"] = "whisper.cpp tiny" if "pywhispercpp" in item["metadata"]["reverse_components"] else "faster-whisper-small"
            cls.reverse[key] = item
        cls.small, cls.picks = cls.decode(EVIDENCE / FULL_SMALL, QUEUE)

    @classmethod
    def decode(cls, small, queue):
        return second_pass(cls.main, cls.reverse["final"], sha(EVIDENCE / "final.json"),
                           small, queue, sha(EVIDENCE / "reverse-final.json"))

    def test_audio_coverage_and_targets(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "review"
            count = build(EVIDENCE, target, self.main, self.extra, self.reverse,
                          secondary=self.small, priorities=self.picks)
            self.assertEqual(count, 636)
            path = target / "index.html"
            page = read_page(path)
            for _, ref in page.links:
                if ref.startswith("#"):
                    self.assertEqual(page.ids[ref[1:]], 1)
                if ref.endswith(".wav"):
                    self.assertTrue((target / ref).is_file())
            text = path.read_text(encoding="utf8")
            self.assertEqual(text.count("<article "), 318)
            self.assertEqual(text.count("<audio "), count)
            self.assertEqual(text.count("<aside>"), 318 + 268 * bool(self.small))
            if STRICT:
                self.assertTrue(self.picks)
                self.assertIsNotNone(self.small)
                self.assertIn("queue-ru", page.ids)
                self.assertIn("queue-kk", page.ids)
            for items in (self.picks or {}).values():
                for pick in items:
                    anchor = "#final-{lang}-{id}-{step}".format(**pick)
                    self.assertEqual(sum(link == anchor for _, link in page.links), 1)
                    rel = "final-output-{lang}-{id}-{step}.wav".format(**pick)
                    self.assertEqual(sum(link == rel for _, link in page.links), 2)
                    self.assertEqual(sha(target / rel), pick["wav_sha256"])

    def test_invalid_links(self):
        uid, result = next(iter(self.reverse["final"]["results"]["ru"].items()))
        code, index = uid.split("-")
        pick = dict(id=code, lang="ru", step=int(index), reason="control",
                    wav_sha256=result["sha256"])
        group = dict(ru=[pick], kk=[], dual=[])
        self.assertIn("#final-ru-" + uid, priority_links(group, self.reverse["final"]))
        for field, wrong in (("step", 0), ("lang", "de"), ("wav_sha256", "0" * 64),
                             ("id", code + '<img>')):
            with self.subTest(field=field), self.assertRaises(ValueError):
                priority_links(dict(group, ru=[dict(pick, **{field: wrong})]), self.reverse["final"])
        with self.assertRaises(ValueError):
            priority_links(dict(group, ru=[pick, pick]), self.reverse["final"])

    def test_different_protocol_omitted(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "stale.json"
            path.write_text(json.dumps({"protocol_sha256": "0" * 64}))
            self.assertEqual(self.decode(path, QUEUE), (None, None))

    def test_invalid_second_recording(self):
        if self.small is None:
            if STRICT:
                self.fail("missing full secondary decoding")
            self.skipTest("only primary recording supplied")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "mismatch.json"
            for key, change in (("sha256", "0" * 64), ("reverse_engine", "whisper.cpp")):
                variant = deepcopy(self.small)
                next(iter(variant["results"]["kk"].values()))[key] = change
                path.write_text(json.dumps(variant))
                with self.subTest(key=key), self.assertRaises(ValueError):
                    self.decode(path, QUEUE)
            path.write_text(json.dumps({"sha256": {"tiny": "0" * 64}, "priorities": {}}))
            second, queue = self.decode(EVIDENCE / FULL_SMALL, path)
            self.assertEqual(self.small, second)
            self.assertIsNone(queue)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--evidence", type=Path, default=EVIDENCE)
    p.add_argument("--strict", action="store_true", help="require two ASRs and hearing review queue")
    args = p.parse_args()
    EVIDENCE, STRICT = args.evidence, args.strict
    unittest.main(argv=[__file__], verbosity=2)
