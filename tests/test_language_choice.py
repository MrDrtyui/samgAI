import unittest
from session import Dialogue
from voice_worker import switch


class LanguageChoice(unittest.TestCase):
    def test_explicit_with_courtesy(self):
        d = Dialogue(None)
        for language, q in [
            ("kk", "Қазақша сөйлейікші"),
            ("ru", "Теперь, пожалуйста, говорите на русском языке."),
            ("kk", "Енді қазақ тілінде жалғастырыңызшы."),
            ("ru", "Орысша жауап беріңізші."),
            ("kk", "Перейдите на казахский язык, пожалуйста."),
            ("ru", "Продолжите по-русски"),
        ]:
            with self.subTest(q=q):
                self.assertEqual(switch(q), language)
                d.respond(q)
                self.assertEqual((d.lang, d.action), (language, "switch"))

    def test_inert_mention(self):
        for words in (
            "На казахском языке кто отвечает?",
            "Қазақша жауап бермеңіз",
            "Көшенің орысша атауы қандай?",
            "Орысша жауап беріңіз және тізімді атаңыз",
            "Не отвечайте на русском",
            "Покажите закон по-русски",
            "Давайте по-русски или на казахском",
            "На казахском участке Алматы",
        ):
            with self.subTest(words=words):
                self.assertIsNone(switch(words))
