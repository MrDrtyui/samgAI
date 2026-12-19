"""A request to consult one text cannot authorize reading an unrelated one."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import engine
from materials import Store, demo
from session import Dialogue


class ReadingScopeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.index = engine.Index(
            Store(Path(folder.name) / "fixture.sqlite"),
            new=demo(
                next(
                    root
                    for root in Path(engine.__file__).resolve().parents
                    if (root / "demo" / "faq.csv").is_file()
                )
            ),
        )

    def start(self, lang, action, score, prior=True):
        d = Dialogue(self.index, demo=True)
        d.lang = lang
        if prior:
            d.respond("Статья 3 пункт 2" if lang == "ru" else "3-баптың 2-тармағы")
            self.assertEqual(d.last.args, ("3", "2", ""))
            self.assertTrue(d.last.source and d.last.full)
        if action:

            def route(q, language, topic, cancel):
                return SimpleNamespace(
                    question=q, lang=language, name=action, confidence=score
                )

            d.router = SimpleNamespace(route=route)
        return d

    def assert_declines(self, lang, question, prior=True):
        # Exercise the direct grammar, normal search, and an erroneous model
        # hint. No routing score may override a scope mismatch.
        for action, score in [
            (None, 0),
            ("search_law", 0.99),
            ("full", 0.89),
            ("full", 0.99),
            ("repeat", 0.99),
        ]:
            with self.subTest(lang=lang, q=question, action=action, prior=prior):
                d = self.start(lang, action, score, prior)
                result = d.respond(question)
                self.assertIn(d.action, ("refuse", "clarify"), result)
                self.assertFalse(d.last.source or d.last.full or d.last.keys or d.whole)
                self.assertNotRegex(result.lower(), "шкаф|макет|кіреберіс|уборк")
                d.router = None
                answer = d.respond("Повтори" if lang == "ru" else "Қайтала")
                self.assertNotRegex(answer.lower(), "шкаф|макет|кіреберіс|уборк")

    def roster(self, lang, proposal, selected=False):
        d = self.start(lang, proposal, 0.99, prior=False)
        router, d.router = d.router, None
        d.respond("Кандидаты" if lang == "ru" else "Кандидаттар")
        self.assertTrue(d.last.campaign)
        if selected:
            self.assertIn("Облачный", d.respond("2"))
        d.router = router
        return d

    def test_lost_position_cannot_authorize_list_member_or_source(self):
        for lang, questions in {
            "ru": [
                "Ещё раз, кто стоит под номером?",
                "Прочтите только фамилию кандидата.",
                "Назовите человека на месте в списке.",
                "Какой источник у записи под номером?",
                "Источник записи №",
                "Назовите кандидата.",
                "Только номер, пожалуйста.",
            ],
            "kk": [
                "Нөмірдегі адамның атын қайталаңыз.",
                "Тек кандидаттың аты-жөнін атаңыз.",
                "Тізімдегі үміткерді атаңыз.",
                "Нөмірі бар жазбаның дереккөзі қандай?",
                "№ жазбаның дереккөзі",
                "Үміткерді көрсетіңізші.",
                "Тек нөмірді айтыңыз.",
            ],
        }.items():
            for q in questions:
                for route in (
                    None,
                    "select",
                    "list_candidates",
                    "full",
                    "repeat",
                    "read_source",
                ):
                    for selected in (False, True):
                        with self.subTest(q=q, route=route, selected=selected):
                            d = self.roster(lang, route, selected)
                            prior = d.last
                            reply = d.respond(q)
                            self.assertIn(d.action, ("clarify", "refuse"), reply)
                            self.assertFalse(d.last.source or d.last.campaign or d.item)
                            self.assertNotIn(prior.source, reply)
                            self.assertNotRegex(reply, "Сказочн|Облачн")
                            d.router = None
                            self.assertNotIn(prior.source, d.respond("Назови источник"))

    def test_missing_number_cannot_replay_a_previous_document_link(self):
        for lang, question in [
            ("ru", "А что за запись под номером?"),
            ("kk", "Нөмірі бойынша қай жазба?"),
        ]:
            for previous in ("Участок 45", "Статья 3"):
                with self.subTest(q=question, previous=previous):
                    d = self.start(lang, "read_source", 0.99, prior=False)
                    d.respond(previous)
                    prior = d.last
                    self.assertTrue(prior.source)
                    self.assertNotIn(prior.source, d.respond(question))
                    self.assertFalse(d.last.source)

    def test_verified_member_full_roster_source_and_new_topic(self):
        for lang, select, repeat, whole, source, address in [
            (
                "ru",
                "Кандидат под вторым номером",
                "Повтори",
                "Повторите весь список",
                "Назовите источник",
                "Где участок 45?",
            ),
            (
                "kk",
                "Екінші кандидат",
                "Қайталаңыз",
                "Тізімді қайта оқыңыз",
                "Дереккөзді атаңыз",
                "45 учаске қайда?",
            ),
        ]:
            for route in (None, "repeat", "read_source", "list_candidates"):
                with self.subTest(lang=lang, route=route):
                    d = self.roster(lang, route)
                    roster = d.last
                    self.assertEqual(d.respond(repeat), roster.text)
                    self.assertEqual(d.respond(select), roster.text.splitlines()[2])
                    self.assertEqual(d.respond(repeat), roster.text.splitlines()[2])
                    self.assertEqual(d.respond(whole), roster.text)
                    again = (
                        "Повторите, пожалуйста, всех кандидатов"
                        if lang == "ru"
                        else "Кандидаттар тізімін қайталап беріңізші"
                    )
                    self.assertEqual(d.respond(again), roster.text)
                    self.assertEqual(d.respond(source), roster.source)
                    self.assertIn("Кораблей", d.respond(address))
                    self.assertEqual(d.action, "find_precinct")

    def test_mixed_or_negative_number_and_title(self):
        for lang, queries in {
            "ru": [
                "Озвучьте целиком статью 3 и устав школы.",
                "Не читайте статью 3 целиком.",
                "Прочитайте статью 3 полностью и найдите кафе.",
                "Озвучьте статью 3 и назовите прогноз погоды.",
                "Какова стоимость билета согласно статье 3?",
                "Статья 3 о налогах.",
                "Что сказано в статье 3 о макете и налогах?",
                "Прочтите пункт 2 статьи 3. Кто кандидат?",
                "Не читайте пункт 2 статьи 3.",
                "Прочитайте полностью статью о макете и билетах.",
            ],
            "kk": [
                "3-бапты және мектеп жарғысын түгел оқыңыз.",
                "3-бапты толық оқымаңыз.",
                "3-бапты толық оқып, кафе тауып беріңіз.",
                "3-бапты және ауа райын айтыңыз.",
                "3-бап бойынша билет бағасы қанша?",
                "3-бап салық туралы.",
                "3-бапта макет және салық туралы не жазылған?",
                "3-баптың 2-тармағын оқыңыз. Үміткер кім?",
                "3-баптың 2-тармағын оқымаңыз.",
                "Макет және билеттер туралы бапты толық оқыңыз.",
            ],
        }.items():
            for q in queries:
                for prior in (False, True):
                    self.assert_declines(lang, q, prior)

    def test_direct_and_routed_replay_require_a_single_request(self):
        for lang, queries in {
            "ru": [
                "Прочитайте всю статью и цену билета.",
                "Статью полностью читать не нужно.",
                "Озвучьте полностью и найдите билет.",
                "Не читайте медленнее.",
                "Читайте статью быстрее и расскажите о погоде.",
                "Во сколько прибывает поезд?",
            ],
            "kk": [
                "Бапты толық оқыңыз және билет бағасын айтыңыз.",
                "Бапты толық оқымау керек.",
                "Толық оқып, билет тауып беріңіз.",
                "Бапты баяу оқымаңыз.",
                "Баяу оқымаңыз.",
                "Бапты жылдамырақ оқып, ауа райын айтыңыз.",
                "Пойыз қашан келеді?",
            ],
        }.items():
            for q in queries:
                self.assert_declines(lang, q)

    def test_valid_expansion_keeps_source_exact_and_repeat_is_allowed(self):
        for lang, queries in {
            "ru": [
                "Озвучьте целиком эту статью про макет.",
                "Прочитайте всю статью.",
                "Прочитайте эту статью от начала до конца.",
                "Полностью.",
            ],
            "kk": [
                "Макет туралы бапты түгел оқыңыз.",
                "Осы бапты басынан аяғына дейін оқып беріңізші.",
                "Енді осы бапты түгел оқып шығыңызшы.",
                "Бапты толық оқып беріңізші.",
            ],
        }.items():
            for q in queries:
                with self.subTest(q=q):
                    d = self.start(lang, "search_law", 0.99)
                    previous = d.last
                    self.assertEqual(d.respond(q).split(), previous.full.split())
                    self.assertEqual(d.action, "full")
                    self.assertEqual(previous, d.last)
                    d.respond("Повтори" if lang == "ru" else "Қайтала")
                    self.assertEqual(d.action, "repeat")
                    self.assertEqual(previous, d.last)

    def test_legal_numbered_queries_resolve_independently_of_prior_and_route(self):
        for lang, q, key in [
            ("ru", "Прочитайте статью 3 полностью.", ("3", "", "")),
            ("kk", "3-бапты толық оқыңыз.", ("3", "", "")),
            ("ru", "В третьей статье что сказано?", ("3", "", "")),
            ("kk", "Үшінші бапта не айтылған?", ("3", "", "")),
            ("ru", "Что записано в пункте 1 статьи 2-1?", ("2-1", "1", "")),
            ("kk", "2-1-баптың 1-тармағында не жазылған?", ("2-1", "1", "")),
            ("ru", "Подпункт три пункта два статьи один", ("1", "2", "3")),
            (
                "kk",
                "1-баптың 2-тармағының 3-тармақшасын оқып беріңізші.",
                ("1", "2", "3"),
            ),
        ]:
            with self.subTest(q=q):
                d = self.start(lang, "full", 0.99)
                expected = d.lookup(q)
                answer = d.respond(q)
                self.assertEqual(d.action, "search_law")
                self.assertEqual(d.last.args, key)
                self.assertEqual(d.last, expected)
                self.assertEqual(answer.split(), expected.text.split())

    def test_new_topic_does_not_replay_article_despite_router_guess(self):
        for lang, q in [("ru", "Где участок 45?"), ("kk", "45 учаске қайда?")]:
            with self.subTest(q=q):
                d = self.start(lang, "full", 0.99)
                self.assertIn("Кораблей", d.respond(q))
                self.assertEqual(d.action, "find_precinct")
                self.assertFalse(d.last.full)

    def test_inflected_heading_and_speed_controls(self):
        for lang, start, follow, speed in [
            (
                "ru",
                "Статья 1 пункт 2",
                "Озвучьте статью о знакомстве целиком.",
                "Чуть медленнее.",
            ),
            (
                "ru",
                "Статья 2-1 пункт 1",
                "Прочитайте всю статью об оборудовании.",
                "Повторите медленнее.",
            ),
            ("kk", "3-бап", "Макет туралы бапты түгел оқыңыз.", "Сәл баяуырақ оқыңыз."),
        ]:
            with self.subTest(q=follow):
                d = self.start(lang, None, 0, False)
                d.respond(start)
                previous = d.last
                self.assertTrue(previous.full)
                self.assertEqual(d.respond(follow).split(), previous.full.split())
                self.assertEqual(d.action, "full")
                d.respond(speed)
                self.assertEqual(d.action, "slower")
                self.assertEqual(d.rate, -1)
                self.assertEqual(d.last, previous)

    def test_model_cannot_authorize_unrelated_recall(self):
        for lang, address, question in [
            ("ru", "Назовите адрес участка 45", "Сколько стоит проезд?"),
            ("ru", "Адрес участка 45", "Где открылась новая выставка?"),
            ("kk", "45 учаскенің мекенжайы қандай?", "Жол ақысы қанша?"),
            ("kk", "45 учаскенің мекенжайы қандай?", "Көрме қайда ашылды?"),
        ]:
            for action in ("read_source", "repeat", "full"):
                with self.subTest(lang=lang, question=question, action=action):
                    d = self.start(lang, None, 0, prior=False)
                    d.respond(address)
                    self.assertEqual(d.last.kind, "station")
                    previous = d.last
                    d.router = SimpleNamespace(
                        route=lambda q, language, *_: SimpleNamespace(
                            question=q, lang=language, name=action, confidence=0.99
                        )
                    )
                    text = d.respond(question)
                    self.assertNotIn(previous.source, text)
                    self.assertNotIn("Кораблей", text)
                    self.assertNotIn(d.action, ("read_source", "repeat", "full"))


if __name__ == "__main__":
    unittest.main()
