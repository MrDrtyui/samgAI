"""Releasing a full candidate list requires a verified collective request."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import engine
from materials import Store, demo
from session import Dialogue


class RosterScopeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = next(
            p for p in Path(engine.__file__).resolve().parents
            if (p / "demo" / "faq.csv").is_file()
        )
        cls.index = engine.Index(Store(Path(tmp.name) / "index.sqlite"), new=demo(root))

    def check_no_listing(self, lang, question):
        for tool in ("", "list_candidates"):
            with self.subTest(lang=lang, question=question, tool=tool):
                result = self.index.answer(question, lang=lang, tool=tool, demo=True)
                self.assertNotEqual(result.kind, "candidates")
                self.assertFalse(result.campaign)
                self.assertNotRegex(result.text, "Сказочн|Облачн|Морская")

    def test_source_or_editor_is_not_a_roster_request(self):
        for lang, questions in {
            "ru": [
                "Назовите первоисточник списка кандидатов.",
                "Кто опубликовал перечень зарегистрированных кандидатов?",
                "Список кандидатов. Откуда эти данные?",
                "Чья подпись стоит под списком кандидатов?",
                "Список кандидатов, когда он обновлялся?",
            ],
            "kk": [
                "Кандидаттар тізімі қайдан шықты?",
                "Тіркелген үміткерлердің тізімін кім бекітті?",
                "Кандидаттар тізімінің дерегі қайда?",
                "Кандидаттар тізіміне кімнің қолы қойылған?",
                "Үміткерлер тізімі қай күні шықты?",
            ],
        }.items():
            for question in questions:
                self.check_no_listing(lang, question)

    def test_no_personal_claims_counts_or_extra_fields(self):
        for lang, questions in {
            "ru": [
                "Назовите адрес кандидата из нашего округа.",
                "Какие документы представил зарегистрированный кандидат?",
                "Кто из кандидатов родился в Актау?",
                "В каком году был выдвинут Данияр Облачный?",
                "Сколько человек баллотируется?",
                "Прочтите список кандидатов с местами их работы.",
                "Перечислите кандидатов и размеры их доходов.",
            ],
            "kk": [
                "Кандидаттың туған жерін атаңыз.",
                "Қандай кандидаттар дәрігер болып жұмыс істейді?",
                "Тіркелген кандидаттың білімі қандай?",
                "Алина Сказочная қай жылы тіркелді?",
                "Қанша үміткер тіркелді?",
                "Кандидаттардың тізімін мекенжайымен бірге оқыңыз.",
                "Тіркелген үміткерлер мен олардың жалақысын атаңыз.",
            ],
        }.items():
            for question in questions:
                self.check_no_listing(lang, question)

    def test_object_of_listing_is_not_necessarily_a_person(self):
        for lang, queries in {
            "ru": [
                "Укажите список избирательных округов кандидатов.",
                "Назовите список выборов нашего округа.",
                "Перечислите округа зарегистрированных кандидатов.",
            ],
            "kk": [
                "Тіркелген үміткерлердің округтерінің тізімін атаңыз.",
                "Сайлаулардың толық тізімін оқыңыз.",
                "Кандидаттардың округтерін атаңыз.",
            ],
        }.items():
            for q in queries:
                self.check_no_listing(lang, q)

    def test_explicit_registration_or_nomination_retains_exact_active_rows(self):
        for lang, nominated, questions in (
            ("ru", False, ("Кто зарегистрирован кандидатом?", "Список кандидатов")),
            ("ru", True, ("Назовите выдвинутых кандидатов.",)),
            ("kk", False, ("Кім кандидат болып тіркелді?", "Кандидаттар тізімі")),
            ("kk", True, ("Ұсынылған үміткерлерді атаңыз.",)),
        ):
            for question in questions:
                with self.subTest(question=question):
                    result = self.index.answer(question, lang=lang, demo=True)
                    self.assertEqual(result.kind, "candidates")
                    self.assertEqual(result.args, (nominated,))
                    self.assertTrue(result.source and result.keys)
                    self.assertEqual(result.text.splitlines()[1:], [
                        "Алина Сказочная", "Данияр Облачный"
                    ])

    def test_model_cannot_turn_unrelated_attribute_into_another_list(self):
        for lang, initial, question in [
            ("ru", "Кандидаты", "Какие специальности у зарегистрированных кандидатов?"),
            ("kk", "Кандидаттар", "Тіркелген кандидаттардың мамандығы қандай?"),
        ]:
            with self.subTest(lang=lang):
                d = Dialogue(self.index, demo=True)
                d.lang = lang
                d.respond(initial)
                self.assertTrue(d.last.campaign)
                d.router = SimpleNamespace(
                    route=lambda q, l, topic, cancel: SimpleNamespace(
                        question=q, lang=l, name="list_candidates", confidence=.999
                    )
                )
                answer = d.respond(question)
                self.assertNotRegex(answer, "Сказочн|Облачн")
                self.assertFalse(d.last.campaign or d.last.source)
                self.assertNotRegex(d.respond("Повтори"), "Сказочн|Облачн")

    def test_explicit_choice_and_language_switch_still_work(self):
        d = Dialogue(self.index, demo=True)
        d.lang = "ru"
        d.respond("Кто зарегистрирован кандидатом?")
        keys = d.last.keys
        self.assertTrue(keys)
        d.respond("Қазақша")
        self.assertEqual(d.last.keys, keys)
        self.assertEqual(d.respond("Екінші кандидат"), "Данияр Облачный")
        self.assertEqual(d.respond("Дереккөзді атаңыз"), d.last.source)
        self.assertTrue(d.last.source)


if __name__ == "__main__":
    unittest.main()
