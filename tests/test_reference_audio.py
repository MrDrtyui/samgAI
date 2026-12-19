"""Exercise ambiguity decisions independently of the measured audio trials."""

import unittest
from unittest.mock import Mock

from voice_worker import recognition, reference_path, verify_references


class NestedSpeech(unittest.TestCase):
    def check(self, lang, said, repeats, accepted, probability=1.0):
        recognizer = Mock()
        recognizer.decode.side_effect = [
            (line, [(w, probability) for w in line.split()]) for line in repeats
        ]
        first = recognition(lang, said, [(w, 1.0) for w in said.split()], "vosk")
        actual = verify_references(first, [0.0] * 160, recognizer)
        self.assertEqual(actual["text"], said if accepted else "")
        self.assertEqual(actual["uncertain_number"], not accepted)
        self.assertEqual(actual["engine"], "vosk")
        self.assertEqual(actual["lang"], lang)
        return recognizer.decode.call_count

    def test_single_value_and_hyphen(self):
        for lang, line in [
            ("ru", "участок сто сорок пять"),
            ("kk", "жүз қырық бесінші учаске"),
            ("ru", "статья три дефис два"),
            ("kk", "үш дефис екі бап"),
            ("ru", "номер восемь в списке"),
            ("kk", "қайталаңыз"),
        ]:
            self.assertEqual(self.check(lang, line, [], True), 0)

    def test_keep_the_original_not_alternate_transcript(self):
        for lang, line, alternate in [
            ("ru", "прочти пункт два статьи четыре", "пункт 2 статья 4"),
            ("kk", "алтыншы баптың үшінші тармағы", "6 бап 3 тармақ"),
        ]:
            self.assertEqual(self.check(lang, line, [alternate, line], True), 2)

    def test_change_in_value_structure_or_omission(self):
        ru = "статья восемь пункт пять подпункт два"
        kk = "сегізінші баптың бесінші тармағының екінші тармақшасы"
        for lang, said, bad in [
            ("ru", ru, "статья 8 пункт 5 подпункт 7"),
            ("ru", ru, "статья 8 пункт 5 пункт 2"),
            ("ru", ru, "статья 8 подпункт 2"),
            ("kk", kk, "сегізінші баптың бесінші тармағының бірінші тармақшасы"),
            ("kk", kk, "бесінші тармақтың екінші тармақшасы"),
            ("kk", kk, ""),
            ("ru", "пункт 5 статьи 4-2", "пункт 5 статьи 4"),
        ]:
            for repeats in ([said, bad], [bad]):
                self.check(lang, said, repeats, False)

    def test_uncertainty_does_not_override_correct_numbers(self):
        for lang, said in [
            ("kk", "екінші бап үшінші тармақ"),
            ("ru", "статья два пункт три"),
        ]:
            self.check(lang, said, [said], False, 0.5)

    def test_preserve_order_and_role(self):
        self.assertEqual(
            reference_path("3-бап 9-тармақ 4-тармақша", "kk"),
            ("3", "article", "9", "point", "4", "subpoint"),
        )
        self.assertEqual(
            reference_path("статья 3-1 пункт 9 подпункт 4", "ru"),
            ("article", "3-1", "point", "9", "subpoint", "4"),
        )

    def test_missing_role_requires_complete_corroboration_and_no_conflict(self):
        base = "статья шесть пункт четыре подпункт семь"
        omitted = "статья шесть пункт четыре семь"
        self.check("ru", base, [omitted, base], True)
        self.check("ru", base, [omitted, omitted], False)
        self.check("ru", base, [base, "статья шесть подпункт четыре семь"], False)
        self.check("ru", base, [base, "статья шесть пункт четыре восемь"], False)
