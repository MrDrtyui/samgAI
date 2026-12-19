"""A recognized place is evidence about an address, not other voter facts."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from engine import Index
from materials import Store, demo
from session import Dialogue
from voice_worker import switch


class ForcedAddress:
    def route(self, q, lang, *args):
        return SimpleNamespace(question=q, lang=lang, name="find_precinct", confidence=1)


class InformationScope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.catalog = Index(Store(Path(work.name) / "scope.sqlite"),
                            new=demo(Path(__file__).resolve().parents[1]))

    def conversation(self, lang, router=None):
        d = Dialogue(self.catalog, demo=True, router=router)
        d.lang = lang
        return d

    def test_totals_including_followups(self):
        for lang, start, asks in [
            ("ru", "Адрес участка 45 в Лазурске", [
                "Число избирателей участка 45 в Лазурске?",
                "А какова численность?",
                "Кто там зарегистрирован?",
                "А в Лазурске на участке номер 45 сколько сотрудников?",
                "А какова явка на этом участке?",
            ]),
            ("kk", "Лазурск қаласындағы 45 учаске қайда", [
                "Лазурск 45 учаскесінің сайлаушылар саны қандай?",
                "Ал қаншасы тіркелді?",
                "Ал кім тіркелген?",
                "Лазурск қаласының 45 учаскесінде неше адам бар?",
                "Ал осы учаскеде қызметкерлер қанша?",
            ]),
        ]:
            for q in asks:
                with self.subTest(q=q):
                    d = self.conversation(lang, ForcedAddress())
                    self.assertIn("Кораблей", d.respond(start))
                    self.assertNotIn("Кораблей", d.respond(q))
                    self.assertEqual(d.action, "refuse")
                    self.assertFalse(d.last.source)

    def test_location_vs_notice(self):
        d = self.conversation("ru")
        d.respond("В моём уведомлении указан участок 123. Как проехать?")
        self.assertEqual(d.action, "clarify")
        self.assertIn("Лунная", d.respond("В Янтарске, какой этаж?"))
        d.respond("В извещении написано, в Уральске участок 123, как добраться?")
        self.assertEqual(d.action, "refuse")

    def test_language_negatives(self):
        for q in (
            "Можно перейти на русский или казахский?",
            "Не надо говорить со мной на казахском",
            "Қазақ тіліне ауыспайық",
            "Орыс тіліне көшсек бола ма және тізімді беріңіз",
        ):
            self.assertIsNone(switch(q))

    def test_switch_preserves_list_position_and_reference(self):
        d = self.conversation("ru")
        d.respond("Назовите выдвинутых кандидатов")
        self.assertTrue(d.last.campaign)
        d.respond("Енді қазақ тіліне көшейік")
        self.assertEqual(d.lang, "kk")
        name = d.respond("Екінші адамның аты-жөнін ғана оқыңыз")
        self.assertEqual(d.action, "select")
        self.assertEqual(name, d.parts[2])
        d.respond("Можно продолжить на русском языке?")
        self.assertEqual((d.lang, d.item), ("ru", 2))
        self.assertEqual(d.respond("Повторите то, что вы ответили"), d.parts[2])
        d.respond("А теперь повторите, что ответили про доход второго кандидата")
        self.assertNotIn(d.action, ("select", "repeat", "list_candidates"))

    def test_no_spurious_list(self):
        for lang, q in [
            ("ru", "Для кандидатов нужен перечень округов"),
            ("kk", "Маған кандидаттардың білімі туралы тізім керек"),
        ]:
            d = self.conversation(lang)
            d.respond(q)
            self.assertFalse(d.last.campaign)
            self.assertFalse(d.last.source)

    def test_framing_preserves_purpose(self):
        d = self.conversation("kk")
        self.assertIn("қызметкері", d.respond("Құлаққапты кімнен алуға болады?"))
        self.assertNotIn("қызметкері береді", d.respond("Құлаққапты кімге қайтарамын?"))
        d = self.conversation("ru")
        self.assertIn("синей стойки", d.respond("Где сбор группы перед началом экскурсии?"))
        self.assertNotIn("синей стойки", d.respond("Когда сбор перед началом экскурсии?"))
