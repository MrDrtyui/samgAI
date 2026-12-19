"""Resolve a name in an introduction independently of the final object."""

from pathlib import Path
import tempfile
import unittest
import engine
from materials import Store, demo
from session import Dialogue


class RosterClausesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        root = next(
            p for p in Path(engine.__file__).resolve().parents
            if (p / "demo" / "faq.csv").is_file()
        )

        def make(variant):
            data = demo(root)
            data.update(district="Восток", district_kk="Шығыс")
            for material in data["materials"]:
                if material["type"] != "candidates":
                    continue
                first, second, other = material["rows"][:3]
                area = "Восток" if material["lang"] == "ru" else "Шығыс"
                first.update(name="Мадина Майская", district=area)
                second.update(name="Қанат Жазғы", district=area)
                other["name"] = "Марат Южный"
                if variant == "duplicate":
                    second["name"] = "София Майская"
                if variant == "status":
                    first.update(nominated=True, status="nominated")
                    second.update(nominated=False, status="registered")
            db = Store(Path(folder.name) / (variant + ".sqlite"))
            return engine.Index(db, new=data)

        cls.index = make("main")
        cls.duplicate = make("duplicate")
        cls.status = make("status")

    def check_denied(self, lang, request, index=None):
        selected = index or self.index
        for hint in ("", "list_candidates"):
            with self.subTest(lang=lang, query=request, hint=hint):
                response = selected.answer(request, lang=lang, demo=True, tool=hint)
                self.assertFalse(response.source or response.campaign or response.keys)
                self.assertNotRegex(response.text, "Майская|Жазғы|Южный")

    def test_intro_does_not_govern_the_final_list(self):
        for lang, request in (
            ("ru", "В списке Мадина Майская? Прочтите список кандидатов."),
            ("ru", "Я слышал фамилию Жазғы. Назовите всех кандидатов."),
            ("ru", "Есть ли в списке Қанат Жазғы? Кто зарегистрирован кандидатом?"),
            ("kk", "Тізімде Қанат Жазғы бар ма? Кандидаттар тізімін оқыңыз."),
            ("kk", "Мадина Майская деген есім маған таныс. Кандидаттарды атаңыз."),
        ):
            with self.subTest(request=request):
                d = Dialogue(self.index, demo=True)
                d.lang = lang
                answer = d.respond(request)
                self.assertEqual(d.action, "list_candidates", answer)
                self.assertEqual(answer.splitlines()[1:], ["Мадина Майская", "Қанат Жазғы"])
                self.assertEqual(len(d.last.keys), 2)
                source = d.last.source
                self.assertTrue(source)
                self.assertEqual(
                    d.respond("Назовите источник" if lang == "ru" else "Дереккөзді атаңыз"),
                    source,
                )

    def test_no_cross_district_or_unverified_name(self):
        for lang, prefix, suffix in (
            ("ru", "Есть ли в списке ", "? Назовите всех кандидатов."),
            ("kk", "Тізімде ", " бар ма? Кандидаттар тізімін оқыңыз."),
        ):
            for name in (
                "Марат Южный", "Диана Майская", "Мадина Жазғы", "Мадина",
                "Мадина Майская-Южная", "Мадина Майская из города Астана",
            ):
                self.check_denied(lang, prefix + name + suffix)
        self.check_denied(
            "ru", "Я слышал фамилию Майская. Назовите кандидатов.", self.duplicate
        )
        self.check_denied(
            "kk", "Майская деген текті естідім. Кандидаттарды атаңыз.", self.duplicate
        )

    def test_verified_person_does_not_authorize_a_different_object(self):
        for lang, first, endings in (
            ("ru", "В списке Мадина Майская? ", [
                "Назовите список округов кандидатов.",
                "Укажите список выборов в нашем округе.",
                "Назовите адреса всех кандидатов.",
                "Огласите список кандидатов и размер доходов.",
                "Кем подписан список кандидатов?",
            ]),
            ("kk", "Тізімде Мадина Майская бар ма? ", [
                "Кандидаттардың округтерінің тізімін атаңыз.",
                "Сайлаулардың толық тізімін оқыңыз.",
                "Кандидаттардың телефонын атаңыз.",
                "Тізімнің дереккөзін айтыңыз.",
                "Кандидаттардың тізімін және мекенжайын оқыңыз.",
            ]),
        ):
            for ending in endings:
                self.check_denied(lang, first + ending)

    def test_decline_clears_old_citation_and_identity(self):
        for lang, intro, unsafe, source in (
            ("ru", "Кандидаты", "В списке Марат Южный? Назовите кандидатов.", "Источник"),
            ("kk", "Кандидаттар", "Тізімде Марат Южный бар ма? Кандидаттарды атаңыз.", "Дереккөз"),
        ):
            with self.subTest(lang=lang):
                d = Dialogue(self.index, demo=True)
                d.lang = lang
                d.respond(intro)
                original = d.last.source
                self.assertTrue(original)
                d.respond(unsafe)
                self.assertFalse(d.last.source or d.last.campaign or d.last.keys)
                self.assertNotIn(original, d.respond(source))
                self.assertNotRegex(d.respond("Повтори"), "Майская|Жазғы|Южный")

    def test_district_and_nomination_must_agree_across_clauses(self):
        for lang, valid, invalid in (
            ("ru", "Округ Восток. Кто в этом округе выдвинут кандидатом?", [
                "Округ Юг. Кто в этом округе выдвинут кандидатом?",
                "Округ Восток. Кто в этом округе Юг выдвинут кандидатом?",
                "Округ Восток. Кто в нашем округе Выдвинутов выдвинут кандидатом?",
                "В списке Қанат Жазғы? Кто выдвинут кандидатом?",
                "В списке Мадина Майская? Назовите зарегистрированных кандидатов.",
            ]),
            ("kk", "Шығыс округі. Кімдер кандидат болып ұсынылды?", [
                "Оңтүстік округі. Кімдер кандидат болып ұсынылды?",
                "Шығыс округі. Оңтүстік округінде кімдер кандидат болып ұсынылды?",
                "Тізімде Қанат Жазғы бар ма? Ұсынылған кандидаттарды атаңыз.",
                "Тізімде Мадина Майская бар ма? Тіркелген кандидаттарды атаңыз.",
            ]),
        ):
            with self.subTest(query=valid):
                response = self.status.answer(valid, lang=lang, demo=True)
                self.assertEqual(response.text.splitlines()[1:], ["Мадина Майская"])
                self.assertEqual(response.args, (True,))
            for query in invalid:
                self.check_denied(lang, query, self.status)


if __name__ == "__main__":
    unittest.main()
