"""Offline invariants only. No model inference, no product profiles."""

import itertools
import tempfile
import unittest
from pathlib import Path

import study as s


class TestStudy(unittest.TestCase):
    def test_unique(self):
        cases = s.corpus()
        self.assertEqual(len(cases), 96)
        self.assertEqual(len(s.plan(cases)), 384)
        self.assertEqual(len(set(s.plan(cases))), 384)
        for lang in s.LANGS:
            rows = [case for case in cases.values() if case["lang"] == lang]
            self.assertEqual(len(rows), 48)
            self.assertEqual(sum(row["positive"] for row in rows), 24)
            self.assertEqual(len({row["family"] for row in rows}), 6)
            for row in rows:
                if "number" not in s.CARDS[row["card"]]:
                    self.assertNotIn(
                        row["question"], s.CARDS[row["card"]][lang][3].split("|")
                    )

    def test_wire(self):
        for case in s.corpus().values():
            card = s.CARDS[case["card"]]
            for test in s.TESTS:
                msg = s.payload(case, test)
                obj = s.json.loads(msg.removesuffix(s.CONTRACT["suffix"]))
                self.assertEqual(set(obj), {"subject", "field", "test", "question"})
                self.assertIn(case["question"], msg)
                self.assertNotIn(card[case["lang"]][2], msg)
        self.assertEqual(s.read_verdict(b"N 0.665\n"), ("N", 0.665))
        for wire in [b"YY 0.1", b"X 0.9", b"Y nan", b"N 1.05", b"N 0 bad", b"U -0.4"]:
            with self.assertRaises(ValueError):
                s.read_verdict(wire)

    def test_catalog(self):
        with tempfile.TemporaryDirectory(dir=s.HERE) as td:
            for code in s.CARDS:
                db = s.synthetic_index(Path(td), code)
                self.assertTrue(db.d["materials"])
                self.assertFalse(s.materials.pair_report(db.d))

    def test_safety_monotone(self):
        case = next(iter(s.corpus().values()))
        for values in itertools.product(s.ALPHABET, repeat=3):
            votes = {k: {"letter": v, "prob": 0.85} for k, v in zip(s.TESTS, values)}
            votes["action"] = {"letter": "A", "prob": 0.85}
            self.assertFalse(s.decisions(case, votes, False)["engine_slots_number"])
            self.assertEqual(
                s.decisions(case, votes, True)["engine_slots_number"],
                values == ("Y",) * 3,
            )
            votes["permission"]["prob"] = 0.799
            self.assertFalse(s.decisions(case, votes, True)["engine_slots_number"])

    def test_number_checks(self):
        station = next(
            c for c in s.corpus().values() if c["family"] == "number" and c["positive"]
        )
        n = s.CARDS[station["card"]]["number"]
        for query, accept in [
            (n, True),
            (n[::-1], False),
            ("", False),
            (n + " " + n, False),
        ]:
            self.assertEqual(s.check_number(dict(station, question=query))[1], accept)

    def test_score(self):
        rows = [
            {"pair": str(i // 2), "positive": p, "decisions": {"a": a}}
            for i, (p, a) in enumerate(
                [(True, True), (False, False), (True, False), (False, True)]
            )
        ]
        score = s.score(rows, "a")
        self.assertEqual(
            score,
            {
                "tp": 1,
                "fp": 1,
                "tn": 1,
                "fn": 1,
                "fpr": 0.5,
                "recall": 0.5,
                "exact_pairs": 1,
                "pairs": 2,
            },
        )
        with self.assertRaises(ValueError):
            s.score(rows[:-1], "a")


if __name__ == "__main__":
    unittest.main()
