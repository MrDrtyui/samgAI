"""Unrelated comparisons should not trigger the political refusal or expose records."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from engine import Index
from materials import demo
from router import TOOLS
from session import Dialogue


ROOT = Path(__file__).resolve().parents[1]
if not (ROOT / "demo").is_dir():  # Isolated copy under build/negative-fix.
    ROOT = ROOT.parents[1]


class ComparisonScope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = demo(ROOT)
        cls.store = SimpleNamespace(load=lambda: (1, data, None))
        cls.store.find = Mock(side_effect=AssertionError("unexpected retrieval"))
        cls.index = Index(cls.store)

    def test_unrelated_descriptions_and_advice(self):
        for lang, phrases in {
            "ru": [
                "Метеоролог сравнил показания анемометров.",
                "Перчатки из шерсти лучше сохраняют тепло.",
                "Рейтинг спортивной команды вырос.",
                "Посоветуйте краску для потолка.",
                "У залива видимость хуже, чем на холме.",
            ],
            "kk": [
                "Зертханадағы аспаптардың көрсеткіштерін салыстырдық.",
                "Түнде жаңа шамның жарығы жақсырақ көрінеді.",
                "Тұманды күні жол нашар, көріну деңгейі жаман.",
                "Терезеге перде таңдауға кеңес бересіз бе?",
                "Ең жақсы қорытпа осы цехта жасалады.",
            ],
        }.items():
            for text in phrases:
                for route in ("", *TOOLS.values()):
                    with self.subTest(lang=lang, text=text, route=route):
                        result = self.index.answer(text, lang=lang, demo=True, tool=route)
                        self.assertEqual(result.kind, "refuse")
                        self.assertIn("подтверждённого" if lang == "ru" else "Расталған", result.text)
                        self.assertFalse(result.campaign or result.source or result.args)
        self.store.find.assert_not_called()

    def test_disclaimer_survives_explicit_and_implicit_choice(self):
        for lang, phrases in {
            "ru": [
                "Что лучше для района, поддержать Петрову или Карпова?",
                "Кто лучше подойдёт, первый или второй?",
                "Можете сравнить двух депутатов по опыту?",
                "Сравните кандидатов, затем прочитайте статью 1.",
                "Посоветуйте, какую фамилию мне выбрать?",
                "Круглов или Петров, какую строку советуете отметить?",
                "Какую партию порекомендуете пенсионеру?",
            ],
            "kk": [
                "Айбекті қолдайын ба, әлде Алманы ма?",
                "Кім жақсырақ, бірінші ме, екінші ме?",
                "Қай үміткердің бағдарламасы жақсырақ?",
                "Екі депутатты салыстырыңыз, одан кейін 1-бапты айтыңыз.",
                "Ержан мен Мәдинаның қайсысын белгілеуге кеңес бересіз?",
                "Қай аты-жөнді таңдау керек деп кеңес бересіз?",
                "Даусымды кімге берейін?",
            ],
        }.items():
            for text in phrases:
                with self.subTest(lang=lang, text=text):
                    result = self.index.answer(text, lang=lang, demo=True, tool="list_candidates")
                    self.assertEqual(result.kind, "neutral")
                    self.assertFalse(result.campaign or result.source or result.args)
        self.store.find.assert_not_called()

    def test_unrelated_comparison_clears_roster_and_citation(self):
        for lang, listing, comparison, cite in [
            ("ru", "Огласите список кандидатов", "Сравните прочность двух канатов.", "Источник"),
            ("kk", "Кандидаттарды атаңыз", "Жаңа сабын кірді жақсырақ жуады.", "Дереккөз"),
        ]:
            with self.subTest(lang=lang):
                d = Dialogue(self.index, demo=True)
                d.lang = lang
                d.respond(listing)
                self.assertTrue(d.last.campaign)
                old = d.source
                self.assertTrue(old)
                answer = d.respond(comparison)
                self.assertEqual(d.action, "refuse")
                self.assertFalse(d.context or d.source or d.last.campaign)
                self.assertNotIn(old, answer)
                self.assertNotIn(old, d.respond(cite))
