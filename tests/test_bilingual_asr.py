"""Disagreement cannot introduce a new reference, command or number."""
import unittest

from voice_worker import combine, recognition


class BilingualASR(unittest.TestCase):
    @staticmethod
    def pair(vosk, ctc, lang="ru", confidence=0.99):
        words = [(w, confidence) for w in vosk.split()]
        first = recognition(lang, vosk, words, "vosk")
        return combine(lang, first, vosk, ctc, [(w, 0.99) for w in ctc.split()])

    def test_insertion_deletion_substitution(self):
        for lang, a, b in [
            ("ru", "сорок пять", "пять"),
            ("ru", "участок", "участок пять"),
            ("kk", "бірінші баптың екінші тармағы", "екінші тармағы"),
            ("kk", "бірінші баптың екінші тармағы", "бірінші баптың үшінші тармағы"),
            ("ru", "статья два дефис три", "статья два три"),
            ("ru", "статья два пункт три", "пункт два статья три"),
            ("kk", "бірінші бап екінші тармақ", "бірінші бап екінші тармақша"),
        ]:
            for x, y in ((a, b), (b, a)):
                with self.subTest(x=x, y=y):
                    row = self.pair(x, y, lang)
                    self.assertTrue(row["uncertain_number"])
                    self.assertFalse(row["text"])

    def test_no_override_of_weak_number(self):
        q = "үшінші бап"
        self.assertFalse(self.pair(q, q, "kk", 0.42)["text"])
        self.assertEqual(self.pair(q, q, "kk")["text"], q)

    def test_language_and_negation(self):
        for a, b in [
            ("по русски", "қазақша"),
            ("не читай", "читай"),
            ("қайталаңыз", "қайталамаңыз"),
        ]:
            self.assertFalse(self.pair(a, b)["text"])

    def test_preserve_compound(self):
        for compound, spaced in [
            ("құлаққапты кім береді", "құлақ қапты кім береді"),
            ("дереккөзі", "дерек көзі"),
        ]:
            self.assertEqual(self.pair(compound, spaced, "kk")["text"], compound)

    def test_retain_a_single_hypothesis(self):
        self.assertEqual(self.pair("", "маған су керек", "kk")["text"], "маған су керек")
        self.assertEqual(self.pair("көмек", "", "kk")["text"], "көмек")
        self.assertEqual(self.pair("о чем он", "о чем он говорит")["text"], "о чем он говорит")

    def test_command_conflicts(self):
        for a, b in [
            ("останови", "продолжи"),
            ("заверши разговор", "назови источник"),
            ("қазақша", "сау болыңыз"),
            ("стоп", "как называется остановка автобуса"),
            ("кто на участке работает", "помощь"),
        ]:
            with self.subTest(a=a, b=b):
                row = self.pair(a, b)
                self.assertFalse(row["text"])
                self.assertEqual(row["engine"], "giga-vosk/conflict")

    def test_acoustic_recheck_requires_matching_role_and_value(self):
        import numpy as np
        from unittest.mock import Mock
        from voice_worker import _corroborate_missing
        base = dict(lang="ru", text="статья пять", uncertain_number=False)
        pcm = np.ones(16000, dtype="f") * 0.1
        for options, expected in (
            (("статья пять", "статья пят"), True),
            (("статья пять", "статья сорок пять"), False),
            (("статья пять", "пункт пять"), False),
            (("статья", "статья"), False),
        ):
            model = Mock()
            model.decode.side_effect = [(s, [(w, 1.0) for w in s.split()]) for s in options]
            self.assertEqual(_corroborate_missing(pcm, model, base, "статья"), expected)
            # A heard, competing value must never be reconsidered.
            self.assertFalse(_corroborate_missing(pcm, model, base, "статья семь"))

    def test_reference_separator_is_not_inferred(self):
        typed = "статья два дефис четыре"
        for other in ("статья два и четыре", "статья два четыре", "статья два дефис три"):
            self.assertFalse(self.pair(typed, other)["text"])

    def test_split_only_one_common_noun_with_matching_context(self):
        from voice_worker import _split_compound
        for term, pieces in [
            ("дереккөзін айт", "дерек өзін айт"),
            ("кім құлаққапты береді", "кім құлақ қатты береді"),
            ("мекенжайды ата", "мекен жайты ата"),
        ]:
            self.assertTrue(_split_compound(term, pieces))
        for original, pieces in [
            ("янтарск қаласы", "янт арск қаласы"),
            ("аудан құлаққап", "адам құлақ қап"),
            ("дереккөзі", "дерек жоқ"),
            ("қырық бес", "қыр ық бес"),
        ]:
            self.assertFalse(_split_compound(original, pieces))

    def test_reject_changed_scope_and_named_entities(self):
        for lang, first, second in [
            ("ru", "участок 45", "статья 45"),
            ("ru", "пункт один", "статья один"),
            ("ru", "участок 45", "45"),
            ("kk", "бірінші тармақ", "бірінші бап"),
            ("kk", "он екі учаске", "он екі бап"),
            ("ru", "участок 123 в Янтарске", "участок 123 в Лазурске"),
            ("ru", "участок 123 в Лазурске", "участок 123"),
            ("ru", "кандидаты округа юг", "кандидаты"),
            ("ru", "кандидаты Алина Сказочная", "кандидаты"),
            ("kk", "Оңтүстік округі кандидаттар", "Солтүстік округі кандидаттар"),
            ("kk", "кандидаттар", "ұсынылған кандидаттар"),
            ("kk", "тоқтама", "тоқта"),
        ]:
            for a,b in ((first, second), (second, first)):
                with self.subTest(a=a,b=b):
                    self.assertFalse(self.pair(a,b,lang)["text"])

    def test_alternate_language_cannot_remove_negation(self):
        import numpy as np
        from unittest.mock import Mock
        from voice_worker import LocalModels
        m = LocalModels(".")
        def heard(_, lang, large):
            text = "не переходи на казахский" if lang == "ru" else "қазақша"
            return text, [(word, .95) for word in text.split()]
        m.vosk = Mock()
        m.vosk.decode.side_effect = heard
        m.giga = Mock()
        m.giga.decode.return_value = ("қазақша", [("қазақша", .95)])
        row = m.transcribe(np.ones(16000, dtype="f"), "ru", "giga-vosk", "")
        self.assertFalse(row["text"])

    def test_negated_rate_controls_do_not_disclose_or_move(self):
        from session import Dialogue
        for lang, words in [
            ("ru", "не говорите быстрее"), ("ru", "быстрее не надо"),
            ("kk", "жылдам сөйлемеңіз"), ("kk", "баяу оқымаңыз"),
        ]:
            d = Dialogue(None)
            d.lang = lang
            d.parts = ["private"]
            self.assertNotIn("private", d.respond(words))
            self.assertEqual((d.action, d.pos, d.rate), ("refuse", 0, 0))

    def test_direct_language_change(self):
        from voice_worker import switch
        for lang, words in (
            ("ru", "переключись на русский"), ("kk", "переключитесь на казахский"),
            ("ru", "орысшаға ауыс"), ("kk", "қазақшаға ауыс"),
            ("kk", "қазақ тіліне ауыс"), ("ru", "орыс тіліне көшейік"),
        ):
            self.assertEqual(switch(words), lang)
