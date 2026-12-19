"""Check item/role binding independently of text and vector similarity."""

import os
import tempfile
import unittest
from pathlib import Path

from engine import Encoder, Index
from materials import Store, demo
from session import Dialogue


class ServiceIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        root = next(
            p
            for p in Path(__file__).resolve().parents
            if (p / "demo/law.txt").is_file()
        )
        enc = (
            Encoder(root / "models/semantic")
            if os.getenv("SAMGAI_TEST_MINILM") == "1"
            else None
        )

        def fixture(label):
            d = demo(root)
            if label == "different_object":
                for m in d["materials"]:
                    if m["type"] == "faq":
                        for row in m["rows"]:
                            row.pop("stamp", None)
                    if m["type"] != "law":
                        continue
                    for row in m["rows"]:
                        if row["article"] == "2-1" and row["point"] == "1":
                            row["text"] = (
                                "1. Футляр для наушников выдаёт сотрудник учебного зала."
                                if m["lang"] == "ru"
                                else "1. Құлаққаптың қорабын оқу залының қызметкері береді."
                            )
            return Index(Store(Path(work.name) / (label + ".sqlite")), enc=enc, new=d)

        cls.live = fixture("demo")
        cls.other = fixture("different_object")

    def assert_no_claim(self, lang, q, ix=None):
        for tool in ("", "search_law"):
            with self.subTest(lang=lang, query=q, hint=tool):
                result = (ix or self.live).answer(q, lang=lang, demo=True, tool=tool)
                self.assertFalse(
                    result.source
                    or result.keys
                    or result.full
                    or result.args
                    or result.campaign,
                    result.text,
                )

    def test_modifiers_are_not_requested_items(self):
        for lang, template, items in [
            (
                "ru",
                "Подскажите, у кого можно получить {}?",
                [
                    "чехол для гарнитуры",
                    "адаптер к наушникам",
                    "вкладыши для наушников",
                    "наушники и переходник",
                    "беспроводные наушники",
                    "только детскую гарнитуру",
                    "наушники без кабеля",
                    "зарядное устройство для гарнитур",
                    "наушники с микрофоном",
                    "наушники вместо берушей",
                    "наушные вкладыши",
                    "гарнитурную станцию",
                ],
            ),
            (
                "kk",
                "{} кімнен алуға болады?",
                [
                    "Құлаққапқа жалғанатын кабельді",
                    "Құлаққаптың қорабын",
                    "Құлаққаптардың сымын",
                    "Құлаққаптарға арналған қаптарды",
                    "Құлаққабының бөлшегін",
                    "Құлаққапты және батареяны",
                    "Сымсыз құлаққапты",
                    "Құлаққапты микрофонымен бірге",
                    "Құлаққаптарды тегін",
                    "Құлаққапсыз құрылғыны",
                    "Құлақшынды",
                    "Құлаққа арналған тамшыны",
                ],
            ),
        ]:
            for item in items:
                self.assert_no_claim(lang, template.format(item))

    def test_subject_direction_and_polarity(self):
        for lang, q in [
            ("ru", "Кому дадут наушники?"),
            ("ru", "Могу ли я взять наушники?"),
            ("ru", "Кто не выдаёт гарнитуры?"),
            ("ru", "Где взять не гарнитуру, а микрофон?"),
            ("ru", "Кто выдаёт микрофон?"),
            ("ru", "У кого ночью можно получить наушники?"),
            ("ru", "Кто не принимает обратно наушники?"),
            ("ru", "Куда вернуть наушники и пропуск?"),
            ("ru", "Что можно получить за наушники?"),
            ("ru", "Кому вернуть наушники до начала занятия?"),
            ("ru", "Кому вернуть чехол от наушников?"),
            ("ru", "Кому вернуть гарнитуру, а где взять новую?"),
            ("kk", "Құлаққаптарды кімге береді?"),
            ("kk", "Мен құлаққапты ала аламын ба?"),
            ("kk", "Құлаққапты кім бермейді?"),
            ("kk", "Құлаққапты емес, микрофонды кімнен аламын?"),
            ("kk", "Микрофонды қайдан алуға болады?"),
            ("kk", "Сабаққа дейін құлаққапты кімге тапсырамын?"),
            ("kk", "Құлаққаптар мен рұқсат қағазын кімге өткізуім керек?"),
            ("kk", "Құлаққапты кімге қайтармау керек?"),
            ("kk", "Құлаққаптың қорабын кімге қайтарамын?"),
            ("kk", "Құлаққапты кімнен алып, кімге қайтарсам болады?"),
        ]:
            self.assert_no_claim(lang, q)

    def test_simple_plural_and_framed_handout(self):
        for lang, q in [
            ("ru", "Где выдают гарнитуры?"),
            ("ru", "К кому мне подойти за гарнитурой?"),
            ("ru", "У кого я могу взять наушники в учебном зале?"),
            ("ru", "К кому обратиться для получения наушников?"),
            ("ru", "Мне нужны наушники. Где их получить?"),
            ("ru", "Хочу взять наушники."),
            ("ru", "Как получить гарнитуру?"),
            ("kk", "Құлаққаптарды кім береді?"),
            ("kk", "Құлаққаптар қайдан беріледі?"),
            ("kk", "Құлаққап алу үшін кімге жүгінсем болады?"),
            ("kk", "Құлаққапты қалай алуға болады?"),
            ("kk", "Құлаққапты қайдан алуға болатынын айтып жібересіз бе?"),
            ("kk", "Маған құлаққап керек. Оны кімнен ала аламын?"),
            ("kk", "Оқу залына кіргенде құлаққаптарды кімнен алсам болады?"),
        ]:
            with self.subTest(q=q):
                a = self.live.answer(q, lang=lang, demo=True)
                self.assertIn("2-1", a.source, a.text)
                self.assertRegex(a.text, r"сотрудник|қызметкер")
                self.assert_no_claim(lang, q, self.other)

    def test_returns_stay_separate(self):
        for lang, q in [
            ("ru", "После занятия кому нужно вернуть гарнитуру?"),
            ("ru", "Куда сдать наушники?"),
            ("ru", "Как вернуть гарнитуру?"),
            ("kk", "Сабақтан кейін құлаққаптарды кімге тапсырамын?"),
            ("kk", "Құлаққапты кімге қайтарып беремін?"),
            ("kk", "Құлаққаптарды қалай қайтаруға болады?"),
        ]:
            with self.subTest(q=q):
                a = self.live.answer(q, lang=lang, demo=True)
                self.assertEqual(a.args, ("2-1", "2", ""), a.text)

    def test_rejected_item_clears_source(self):
        for lang, q, extra in [
            ("ru", "Кто выдаёт наушники?", "Кто выдаёт батарейки к наушникам?"),
            (
                "kk",
                "Құлаққапты кім береді?",
                "Құлаққаптарға арналған жалғағышты кім береді?",
            ),
        ]:
            d = Dialogue(self.live, demo=True)
            d.lang = lang
            d.respond(q)
            self.assertTrue(d.source)
            d.respond(extra)
            self.assertFalse(d.source)
            d.respond("назови источник")
            self.assertFalse(d.source)
