"""Offline checks for the CTC experiment and its numeric error accounting."""
import unittest
from run import DIR, ROOT, LOCK, fetch, counters, sha, edits, choose, numbers, normalize
from report import path, BASE, MODENAMES


class Validation(unittest.TestCase):
    def test_preserve_order(self):
        for code, query in [
            ("ru", "Статья два дефис один пункт три"),
            ("kk", "Екі сызықша бір бап, үшінші тармақ"),
        ]:
            text = normalize(query, code)
            self.assertEqual(numbers(text), ["2-1", "3"])
            self.assertIn("article", path(text))
            self.assertIn("point", path(text))
            self.assertEqual(counters(text, "2 1 3")['wrong'], 1)
            self.assertEqual(counters(text, "3 2-1")['wrong'], 1)

    def test_numeric_errors(self):
        self.assertEqual(counters("123","")['missing'], 1)
        self.assertEqual(counters("123","120")['wrong'], 1)
        self.assertEqual(counters("123","120")['missing'], 0)
        self.assertEqual(counters("","123")['inserted'], 1)
        self.assertEqual(counters("","")['match'], 0)
        self.assertEqual(counters("город 123","регион 123")['match'], 1)
        self.assertNotEqual(path("статья 1 пункт 2"), path("статья 1 подпункт 2"))

    def test_edit_distance(self):
        self.assertEqual(edits("а б в".split(), "б в а".split()), 2)
        self.assertEqual(edits([], ["а", "б"]), 2)
        self.assertEqual(edits(list("abc"), list("abc")), 0)
        self.assertEqual(edits(list("abcd"), list("abef")), 2)

    def test_guarded_excludes_false_number_even_if_wer_decreases(self):
        row = {name:counters("а б в 123","123") for name in MODENAMES}
        self.assertEqual(choose([row])["best_wer"], BASE)
        row[MODENAMES[1]] = counters("а б в 123", "а б в 23")
        self.assertEqual(choose([row])["best_wer"], MODENAMES[1])
        self.assertEqual(choose([row])["guarded"], BASE)

    def test_v6_same_baseline_in_independent_previous_run(self):
        p = ROOT/"experiments/giga-026/compare/summary.json"
        self.assertEqual(sha(p), "d600ba2842c288033e64c745c3864b67c34e711717afec5dc8e5fc33c680ead9")
        prev = fetch(p)
        self.assertEqual(LOCK[6], prev["binding"]["sha256"]["evidence/external-v6/manifest.json"])
        before = prev["by_recording_language"]["v6"]
        now = fetch(DIR/"metrics.json")["metrics"]["v6"]
        for lang in ("ru","kk"):
            row = before[lang]["metrics"]["giga_raw"]
            for key,old in (
                ("words","words"),("edits","edits"),("exact","exact"),("empty","empty"),
                ("numbers","number"),("match","number_match"),("wrong","number_wrong_nonempty"),
                ("inserted","number_inserted"),
            ):
                self.assertEqual(row[old], now[lang][BASE][key], (lang,key))

    def test_shared_pilot_trials_if_present(self):
        path = DIR/"pilot/v5.json"
        if not path.exists():
            self.skipTest("timing pilot not part of portable run")
        before, after = fetch(path), fetch(DIR/"v5.json")
        self.assertTrue(before)
        for key in before:
            for mode in MODENAMES:
                self.assertEqual(before[key][mode], after[key][mode],(key,mode))

    def test_resolution_and_split(self):
        inputs = fetch(DIR/"binding.json")
        self.assertEqual(inputs["dev"],[5,6])
        self.assertEqual(inputs["control"],[4,7])
        self.assertEqual(len(MODENAMES),20)
        results = fetch(DIR/"metrics.json")
        for name in ("dev","control"):
            for lang in ("ru","kk"):
                table = results["metrics"][name][lang]
                self.assertEqual(set(table),set(MODENAMES))
                for row in table.values():
                    self.assertEqual(row["numbers"],row["wrong"]+row["missing"]+row["match"])
                    self.assertGreater(row["numbers"],0)
                    self.assertLessEqual(row["path_match"],row["match"])


if __name__=="__main__":
    unittest.main()
