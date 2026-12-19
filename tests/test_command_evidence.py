"""A constrained decode cannot fill gaps in a spoken article reference."""

from unittest import TestCase
from unittest.mock import Mock

from voice_vosk import Vosk


class CommandEvidence(TestCase):
    def proof(self, text, score=1.0):
        return text, [(word, score) for word in text.split()]

    def run_case(self, lang, spoken, slot, candidate, alternate, level=0.55, second=1.0):
        obj = Vosk.__new__(Vosk)
        raw, words = self.proof(spoken)
        words[slot] = (words[slot][0], level)
        obj.decode = Mock(side_effect=[
            (raw, words), self.proof(candidate), self.proof(alternate, second),
        ])
        return obj.recover_legal_word([0.1] * 40, spoken, lang)

    def test_single_token_needs_two_complete_confirmations(self):
        pairs = [
            ("ru", "прочитали статью семь полностью", 0, "прочитай статью семь полностью", [
                "прочитай статью восемь полностью", "прочитай статью полностью",
                "не прочитай статью семь полностью", "прочитай статью семьдесят семь полностью",
                "прочитайте статью семь полностью", "посчитали статью семь полностью",
            ]),
            ("kk", "сегізінші батты не жазылған", 1, "сегізінші бапта не жазылған", [
                "екінші бапта не жазылған", "сегізінші бапта жазылған",
                "сегізінші бапта не жазылмаған", "сегізінші бапта не айтылған",
                "сегізінші бапты не жазылған",
            ]),
        ]
        for lang, original, index, fixed, alternatives in pairs:
            args = lang, original, index, fixed
            self.assertEqual(self.run_case(*args, fixed), fixed)
            self.assertEqual(self.run_case(*args, fixed, level=1), original)
            self.assertEqual(self.run_case(*args, fixed, level=.25), original)
            self.assertEqual(self.run_case(*args, fixed, second=.89), original)
            for bad in alternatives:
                with self.subTest(hypothesis=bad):
                    self.assertEqual(self.run_case(*args, bad), original)

    def test_no_russian_guess_for_mixed_requests_or_another_verb(self):
        obj = Vosk.__new__(Vosk)
        obj.decode = Mock()
        for q in (
            "не прочитали статью девять целиком",
            "обсудили статью девять целиком",
            "прочитали статью девять и статью четыре",
            "прочитали статью девять целиком и сообщили цену",
            "прочитали статью целиком",
        ):
            self.assertEqual(obj.recover_legal_word([0.1] * 40, q, "ru"), q)
        obj.decode.assert_not_called()
