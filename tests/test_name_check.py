"""A first-person name check never licenses advice or personal data."""

import tempfile
import unittest
from pathlib import Path

from engine import Index
from materials import Store, demo
from session import Dialogue


class NameCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = next(
            p for p in Path(__file__).resolve().parents if (p / "demo/law.txt").exists()
        )
        cls.ix = Index(Store(Path(temp.name) / "ix"), new=demo(root))

    def test_factual_after_intro(self):
        for lang, intro, question, nominated in (
            ("ru", "Сравниваю фамилии.", "Кто выдвинут кандидатом?", True),
            ("ru", "Я сравниваю имена", "Какие кандидаты зарегистрированы?", False),
            (
                "kk",
                "Мен есімдерін салыстырып жатырмын.",
                "Қандай кандидаттар тіркелген?",
                False,
            ),
            (
                "kk",
                "Тектерді салыстырып отырмын",
                "Солтүстік округінде кімдер кандидаттыққа ұсынылды?",
                True,
            ),
            (
                "kk",
                "Аты-жөндерін салыстырып отырмын.",
                "Ұсынылған кандидаттарды атаңыз",
                True,
            ),
        ):
            with self.subTest(question=question):
                expected = self.ix.answer(question, lang=lang, demo=True)
                self.assertEqual(expected.kind, "candidates")
                self.assertEqual(expected.args, (nominated,))
                d = Dialogue(self.ix, True)
                d.lang = lang
                self.assertEqual(d.respond(intro + " " + question), expected.text)
                self.assertEqual(d.action, "list_candidates")
                self.assertEqual(d.last, expected)

    def test_vetoes(self):
        for lang, intro, question, unsafe in (
            (
                "ru",
                "Я сравниваю фамилии.",
                "Какие кандидаты зарегистрированы?",
                (
                    "Сравните фамилии.",
                    "Я сравниваю кандидатов.",
                    "Сравни имена.",
                    "Кто из них лучше?",
                    "За кого голосовать?",
                    "А теперь сравните кандидатов.",
                    "Назовите возраст.",
                    "По округу Юг.",
                    "Сравниваю фамилии. Статья 3.",
                    "Участок 45.",
                    "Кто выдвинут?",
                ),
            ),
            (
                "kk",
                "Тектерін салыстырып отырмын.",
                "Қандай кандидаттар тіркелген?",
                (
                    "Тектерін салыстырыңыз.",
                    "Кандидаттарды салыстырып отырмын.",
                    "Салыстырып беріңіз.",
                    "Ең жақсы кандидат кім?",
                    "Кімге дауыс берейін?",
                    "Кандидаттарды салыстырыңыз.",
                    "Жасын айтыңыз.",
                    "Оңтүстік округінде.",
                    "Есімдерін салыстырып отырмын. 3-бап.",
                    "45 учаске.",
                    "Кімдер кандидаттыққа ұсынылды?",
                ),
            ),
        ):
            for other in unsafe:
                for q in (other + " " + question, intro + " " + question + " " + other):
                    with self.subTest(q=q):
                        a = self.ix.answer(
                            q, lang=lang, demo=True, tool="list_candidates"
                        )
                        self.assertFalse(a.campaign or a.source)
                        d = Dialogue(self.ix, True)
                        d.lang = lang
                        d.respond(question)
                        self.assertTrue(d.last.campaign)
                        d.respond(q)
                        self.assertFalse(d.last.source or d.last.campaign)
