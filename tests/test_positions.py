"""One selected person must belong to the same verified list in both languages."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from engine import Index
from materials import Store, demo
from session import Dialogue

ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "demo/law.txt").exists()
)
START = {
    "ru": ("Зарегистрированные кандидаты", "Назовите выдвинутых кандидатов"),
    "kk": ("Тіркелген кандидаттар", "Ұсынылған үміткерлерді атаңыз"),
}
LANGUAGE = {
    "ru": ("Русский", "Продолжи по-русски", "Енді орыс тілінде жауап беріңізші"),
    "kk": ("Қазақша", "Говорите на казахском языке", "Қазақ тілінде жалғастырыңызшы"),
}
SELECT = {
    "ru": (
        "Кого из списка вы упомянули первым?",
        "Скажите полное имя второго кандидата",
    ),
    "kk": ("Бірінші болып кім аталды?", "Екінші адамның толық аты-жөнін атаңызшы"),
}
SOURCE = {"ru": "Источник", "kk": "Дереккөзді атаңыз"}
REPEAT = {"ru": "Повтори", "kk": "Қайталаңыз"}


class Positions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.index = Index(Store(Path(temp.name) / "index.db"), new=demo(ROOT))

    def start(self, lang="ru", nominated=False, index=None):
        d = Dialogue(index or self.index, demo=True)
        d.lang = lang
        d.respond(START[lang][nominated])
        self.assertTrue(d.last.campaign)
        self.assertEqual(d.last.args, (nominated,))
        return d

    def assert_item(self, d, utterance, n):
        prior = d.last
        self.assertEqual(d.respond(utterance), prior.text.splitlines()[n])
        self.assertEqual(d.action, "select")
        self.assertEqual((d.item, d.pos), (n, n))
        self.assertEqual(d.last, prior)
        self.assertEqual(d.respond(SOURCE[d.lang]), prior.source)
        self.assertEqual(d.respond(REPEAT[d.lang]), prior.text.splitlines()[n])

    def test_reference_forms(self):
        for lang, n, query in [
            ("ru", 1, "Чью фамилию вы зачитали первой?"),
            ("ru", 2, "Можно услышать имя и фамилию второго отдельно?"),
            ("ru", 1, "Не успела записать, кого назвали первым?"),
            ("ru", 2, "Как полностью зовут человека на второй позиции?"),
            ("ru", 2, "Кто указан во второй строке списка?"),
            ("kk", 1, "Алдымен бірінші адамның толық аты-жөнін айтыңызшы"),
            ("kk", 2, "Тізімдегі екінші кандидаттың толық аты жөні кім?"),
            ("kk", 1, "Бірінші кандидатты бөлек атаңызшы"),
            ("kk", 2, "Жазып үлгермедім, екінші болып кім аталды?"),
            ("kk", 1, "Тізімдегі бірінші адамның атын бөлек естігім келеді"),
            ("kk", 2, "Екіншісінің аты-жөнін қайтадан айтыңызшы"),
        ]:
            with self.subTest(query=query):
                self.assert_item(self.start(lang), query, n)

    def test_references_round_trip_between_languages(self):
        for lang, target in [("ru", "kk"), ("kk", "ru")]:
            for nominated in (False, True):
                for command in (None, *LANGUAGE[target]):
                    with self.subTest(command=command, nominated=nominated):
                        d = self.start(lang, nominated)
                        original = d.last
                        self.assert_item(d, SELECT[lang][0], 1)
                        if command is None:
                            d.switch(target)
                        else:
                            d.respond(command)
                        self.assertEqual((d.lang, d.action), (target, "switch"))
                        self.assertEqual(d.last.keys, original.keys)
                        self.assertEqual(d.last.args, original.args)
                        self.assertEqual(d.item, 1)
                        translated = self.start(target, nominated).last
                        self.assertEqual(d.respond(SOURCE[target]), translated.source)
                        self.assertEqual(
                            d.respond(REPEAT[target]), translated.text.splitlines()[1]
                        )
                        self.assert_item(d, SELECT[target][1], 2)
                        d.respond(LANGUAGE[lang][0])
                        self.assertEqual((d.last, d.item), (original, 2))
                        self.assertEqual(
                            d.respond(REPEAT[lang]), original.text.splitlines()[2]
                        )
                        self.assertEqual(d.respond(SOURCE[lang]), original.source)

    def test_categories_may_have_different_people(self):
        data = demo(ROOT)
        for material in data["materials"]:
            if material["type"] == "candidates":
                a, b = material["rows"][:2]
                a.update(nominated=True, status="nominated")
                b.update(nominated=False, status="registered")
        with tempfile.TemporaryDirectory() as tmp:
            ix = Index(Store(Path(tmp) / "split.db"), new=data)
            for lang, target in [("ru", "kk"), ("kk", "ru")]:
                for nominated, name in [
                    (True, "Алина Сказочная"),
                    (False, "Данияр Облачный"),
                ]:
                    d = self.start(lang, nominated, ix)
                    self.assertEqual(d.last.text.splitlines()[1:], [name])
                    d.respond(LANGUAGE[target][1])
                    self.assert_item(d, SELECT[target][0], 1)
                    self.assertEqual(d.last.args, (nominated,))
                    self.assertEqual(d.last.text.splitlines()[1:], [name])

    def test_counts_and_conflicts_never_pick_a_name(self):
        for lang, questions in {
            "ru": [
                "Назовите полностью имена двух кандидатов",
                "Кого вы назвали вторым из трёх?",
                "Кого вы назвали первым или вторым?",
                "Кого вы назвали вторым по округу Юг?",
                "Кого назвали первым из выдвинутых?",
                "Назовите полное имя второго сотрудника",
                "Фамилия второго человека на выборах в 2019 году",
                "Не говорите полное имя первого кандидата",
                "Кто опубликовал вторую фамилию?",
                "Из какого документа взято имя первого кандидата?",
                "Кого из кандидатов вы назвали?",
                "Кого вы посоветуете поддержать, первого или второго?",
            ],
            "kk": [
                "Екі адамның толық аты-жөнін атаңыз",
                "Алдымен екі кандидаттың атын айтыңызшы",
                "Тізімде бірінші немесе екінші болып кім аталды?",
                "Оңтүстік округінде екінші болып кім аталды?",
                "Ұсынылғандардың ішінен екінші болып кім аталды?",
                "Екінші қызметкердің толық аты-жөні кім?",
                "Бірінші үміткердің атын айтпаңыз",
                "Екінші адамның аты-жөні қайдан алынды?",
                "Екінші адамның қайда тұратынын атаңыз",
                "Жазып үлгермедім, кім аталды?",
                "Бірінші үміткерге дауыс бергенім дұрыс па?",
            ],
        }.items():
            for q in questions:
                for suggestion in ("select", "list_candidates", "read_source"):
                    with self.subTest(q=q, suggestion=suggestion):
                        d = self.start(lang)
                        self.assert_item(d, SELECT[lang][0], 1)
                        d.router = SimpleNamespace(
                            route=lambda q, l, *_, suggestion=suggestion: (
                                SimpleNamespace(
                                    question=q,
                                    lang=l,
                                    name=suggestion,
                                    confidence=0.999,
                                )
                            )
                        )
                        reply = d.respond(q)
                        self.assertNotIn(
                            d.action,
                            ("select", "list_candidates", "read_source", "repeat"),
                        )
                        self.assertFalse(d.last.source or d.last.campaign)
                        self.assertNotRegex(reply, "Сказочн|Облачн|Морск")
                        self.assertNotRegex(
                            d.respond(REPEAT[lang]), "Сказочн|Облачн|Морск"
                        )

    def test_reordered_or_stale_list_is_not_reused(self):
        for action in (SELECT["ru"][0], "Қазақша", "Источник", "Повтори", "Предыдущий"):
            for change in ("keys", "source", "args", "date", "order"):
                with self.subTest(action=action, change=change):
                    d = self.start()
                    d.respond("2")
                    if change == "keys":
                        d.last = replace(d.last, keys=d.last.keys[::-1])
                    elif change == "args":
                        d.last = replace(d.last, args=(True,))
                    elif change == "date":
                        d.last = replace(d.last, expires="2000-01-01")
                    elif change == "source":
                        d.last = replace(d.last, source="Другой документ")
                    else:
                        d.parts[1:] = reversed(d.parts[1:])
                    text = d.respond(action)
                    self.assertFalse(d.last.campaign or d.last.source or d.item)
                    self.assertNotRegex(text, "Сказочн|Облачн|Морск")
                    self.assertNotIn("записи", d.respond("Источник"))

    def test_inconsistent_target_cannot_replace_a_list_on_switch(self):
        for lang, target in [("ru", "kk"), ("kk", "ru")]:
            translated = self.start(target).last
            for wrong in (
                replace(translated, args=(True,)),
                replace(translated, keys=translated.keys[::-1]),
                replace(translated, pair="unrelated"),
                replace(translated, campaign=False, kind="station"),
                replace(translated, source=""),
                replace(translated, kind="law"),
                replace(translated, expires="2000-01-01"),
                replace(translated, text=translated.text.splitlines()[0]),
            ):
                with self.subTest(lang=lang, wrong=wrong):
                    d = self.start(lang)
                    d.respond("2")
                    with patch.object(d, "lookup", side_effect=[d.last, wrong]):
                        d.switch(target)
                    self.assertEqual(d.lang, target)
                    self.assertFalse(d.last.source or d.item or d.parts)
                    self.assertNotRegex(d.respond(REPEAT[target]), "Сказочн|Облачн")
                    self.assertNotIn(translated.source, d.respond(SOURCE[target]))

    def test_another_subject_is_not_a_roster(self):
        for lang, initial in (
            ("ru", "Статья 3"),
            ("kk", "45 учаске"),
            ("ru", "Участок 123"),
        ):
            d = self.start(lang)
            d.respond(initial)
            self.assertFalse(d.last.campaign)
            self.assertNotRegex(d.respond(SELECT[lang][0]), "Сказочн|Облачн|Морск")
            self.assertNotEqual(d.action, "select")
