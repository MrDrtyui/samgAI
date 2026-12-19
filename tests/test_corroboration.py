"""Guardrails for two-pass recognition and bounded roster lookup."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from engine import Index, normalize
from materials import Store, demo
from session import Dialogue
from voice_vosk import Vosk


class ConstrainedRecognition(unittest.TestCase):
    def setUp(self):
        self.vosk = Vosk.__new__(Vosk)
        self.vosk.decode = Mock()

    def try_decode(self, q, alt, lang="kk", confidence=1.0):
        self.vosk.decode.return_value = (alt, [(w, confidence) for w in alt.split()])
        return self.vosk.recover_legal_word([], q, lang)

    def test_preserves_every_digit(self):
        q = "төртінші батты оқыңыз"
        self.assertEqual(
            self.try_decode(q, "төртінші бапты оқыңыз"), "төртінші бапты оқыңыз"
        )
        for alt in (
            "төртінші бапты",
            "бесінші бапты оқыңыз",
            "төртінші бапты екі оқыңыз",
            "бапты оқыңыз",
        ):
            self.assertEqual(self.try_decode(q, alt), q)
        self.assertEqual(
            self.try_decode(q, "төртінші бапты оқыңыз", confidence=0.23), q
        )

    def test_no_russian_truncation(self):
        q = "озвучьте статья в двадцать пять полностью"
        self.assertEqual(
            self.try_decode(q, "озвучьте статью двадцать пять полностью", "ru"),
            "озвучьте статью двадцать пять полностью",
        )
        self.assertEqual(self.try_decode(q, "озвучьте статью пять полностью", "ru"), q)

    def test_reject_non_legal_context(self):
        q = "бірінші батты"
        self.assertEqual(self.try_decode(q, "бірінші бапты"), q)
        self.vosk.decode.assert_not_called()


class CorpusLimits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.ix = Index(
            Store(Path(tmp.name) / "s.db"),
            new=demo(Path(__file__).resolve().parents[1]),
        )

    def test_outcome_is_never_a_roster(self):
        for lang, q in [
            ("ru", "Какова явка на этих выборах по округу?"),
            ("ru", "Сколько голосов набрал кандидат?"),
            ("kk", "Сайлау нәтижесінде үміткер неше дауыс жинады?"),
            ("kk", "Округте кім жеңді?"),
            ("kk", "Сайлаудың қорытындысын айтып беріңізші"),
        ]:
            answer = self.ix.answer(q, lang=lang, demo=True, tool="list_candidates")
            self.assertFalse(answer.source, q)
            self.assertFalse(answer.campaign, q)
            self.assertNotIn("Облачный", answer.text)

    def test_recommendations(self):
        for q in ("Дауысымды кімге берейін?", "Кімді сайлаған дұрыс?"):
            self.assertEqual(self.ix.answer(q, lang="kk", demo=True).kind, "neutral")

    def test_exception_must_be_in_the_source(self):
        for lang, q in [
            ("ru", "Где расположен макет здания, есть ли исключения?"),
            ("kk", "Ғимараттың макеті кіреберістің қай жағында тұрады?"),
        ]:
            a = self.ix.answer(q, lang=lang, demo=True)
            self.assertTrue(a.source)
            self.assertIn("уборки" if lang == "ru" else "Тазалық", a.text)
        self.assertFalse(
            self.ix.answer(
                "Где начало экскурсии, есть ли исключения?", demo=True
            ).source
        )

    def test_list_reference_and_source(self):
        d = Dialogue(self.ix, True)
        d.lang = "ru"
        d.respond("Перечисли зарегистрированных кандидатов")
        self.assertIn("Облачный", d.respond("Кто под вторым номером?"))
        self.assertIn("запис", d.respond("Укажите источник последнего ответа"))

    def test_localized_city_suffix(self):
        a = self.ix.answer("Лазурскідеміз, учаске нөмірі 123", lang="kk", demo=True)
        self.assertIn("Облачная", a.text)
        self.assertNotIn("Лунная", a.text)


class NumberBoundaries(unittest.TestCase):
    def test_pronoun_is_not_a_number(self):
        self.assertEqual(
            normalize("Участок сорок пять. Где он?", "ru"), "участок 45 где он"
        )
        self.assertEqual(normalize("Он третий", "ru"), "он 3")
        self.assertEqual(normalize("он", "ru"), "он")
        self.assertEqual(normalize("он", "kk"), "10")
        self.assertEqual(normalize("Участок он үш", "ru"), "участок 13")
        self.assertEqual(normalize("он бірінші бап", "kk"), "11 бап")
        self.assertEqual(normalize("екі жүз он", "ru"), "210")

    def test_no_implicit_sum(self):
        for words, lang, expected in [
            ("четыре пять", "ru", "4 5"),
            ("екі үш", "kk", "2 3"),
            ("двадцать сорок", "ru", "20 40"),
            ("двести тридцать пятый", "ru", "235"),
            ("бір мың екі жүз тоқсан төрт", "kk", "1294"),
            ("сто одиннадцать", "ru", "111"),
            ("жиырма бесінші", "kk", "25"),
        ]:
            self.assertEqual(normalize(words, lang), expected)

    def test_low_confidence_ordinals(self):
        from voice_worker import recognition

        for lang, seq in [
            ("ru", "пятому"),
            ("kk", "төртінші"),
            ("kk", "он"),
            ("kk", "екіншісін"),
            ("ru", "сорок"),
        ]:
            self.assertTrue(
                recognition(lang, seq, [(seq, 0.3)], "vosk")["uncertain_number"]
            )
        self.assertFalse(
            recognition("ru", "Где он?", [("Где", 1), ("он", 0.3)], "vosk")[
                "uncertain_number"
            ]
        )

    def test_cardinal_round_trip(self):
        from voice_text import cardinal

        for lang in ("kk", "ru"):
            for n in [*range(0, 10001), 12945, 324816, 999999]:
                self.assertEqual(normalize(cardinal(n, lang), lang), str(n), (n, lang))
        self.assertEqual(normalize("екі мыңға", "kk"), "2000")
        self.assertEqual(normalize("две тысячи", "ru"), "2000")

    def test_unclear_fragment_next_to_a_confident_unit(self):
        from voice_worker import recognition

        for lang, words in [
            ("ru", [("фрагмент", 0.26), ("пять", 0.99)]),
            ("kk", [("бес", 0.99), ("үзінді", 0.16)]),
            (
                "ru",
                [("номер", 1.0), ("слово", 0.21), ("двадцать", 0.99), ("один", 0.98)],
            ),
        ]:
            hit = recognition(lang, " ".join(w for w, p in words), words, "vosk")
            self.assertTrue(hit["uncertain_number"])
            self.assertEqual(hit["text"], "")
        normal = recognition(
            "kk", "учаске жеті", [("учаске", 0.90), ("жеті", 0.94)], "vosk"
        )
        self.assertEqual(normal["text"], "учаске жеті")

    def test_compound_ordinal_tens(self):
        kk = "оныншы жиырмасыншы отызыншы қырқыншы елуінші алпысыншы жетпісінші сексенінші тоқсаныншы".split()
        ru = "десятый двадцатый тридцатый сороковой пятидесятый шестидесятый семидесятый восьмидесятый девяностый".split()
        for i, (k, r) in enumerate(zip(kk, ru, strict=True), 1):
            number = str(100 + i * 10)
            self.assertEqual(normalize("жүз " + k + " бап", "kk"), number + " бап")
            self.assertEqual(normalize("сто " + r + " пункт", "ru"), number + " пункт")
        self.assertEqual(normalize("жүз қырықыншы", "kk"), "140")
        self.assertEqual(normalize("в сто восемнадцатой статье", "ru"), "в 118 статье")
        self.assertEqual(normalize("сто сорокового участка", "ru"), "140 участка")
        self.assertEqual(normalize("жүз қырықығын үшба", "kk"), "100 қырықығын үшба")
