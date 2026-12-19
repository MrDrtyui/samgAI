"""Independent scoring tests, no product imports or model access."""

import unittest

import audit


class AuditTest(unittest.TestCase):
    def setUp(self):
        self.rules = audit.read("contract.json")
        self.card = {"station": {"number": "42"}}
        self.case = {"id": "x", "family": "sample", "card": "station"}
        self.row = {
            "id": "x.kk.yes",
            "pair": "x.kk",
            "lang": "kk",
            "positive": True,
            "family": "sample",
            "engine": {"sourced": True},
            "numbers": ["42"],
            "numeric": True,
            "decisions": dict.fromkeys(self.rules["baselines"], True),
        }
        self.raw = {t: {"letter": "Y", "prob": 1.0} for t in self.rules["tests"]}
        self.raw["action"] = {"letter": "B", "prob": 1.0}

    def verify(self):
        audit.recover(self.row, self.case, self.raw, self.card, self.rules)

    def test_missing_model_evidence(self):
        self.verify()
        self.raw["property"]["letter"] = "U"
        with self.assertRaisesRegex(ValueError, "decisions"):
            self.verify()

    def test_numeric_substitution(self):
        self.verify()
        self.row["numbers"] = ["24"]
        with self.assertRaisesRegex(ValueError, "number"):
            self.verify()

    def test_false_admission_and_pair(self):
        self.verify()
        denied = dict(self.row, positive=False)
        count = audit.counts([self.row, denied], "engine_slots_number")
        self.assertEqual((count["tp"], count["fp"], count["exact_pairs"]), (1, 1, 0))
        self.assertEqual(count["fpr"], 1)
        with self.assertRaisesRegex(ValueError, "pair"):
            audit.counts([denied], "engine")


if __name__ == "__main__":
    unittest.main()
