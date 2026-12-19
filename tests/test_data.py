"""Регрессия импорта, проверки подписей, атомарного переключения и миграции."""

import copy
import hashlib
import json
import socket
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import materials as data
from scripts import get_law as collect

ROOT = Path(__file__).resolve().parents[1]


class DataTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="Сверка источников ")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db = self.tmp / "база.sqlite"
        self.base = data.demo(ROOT)
        self.rows = {m["id"]: m for m in self.base["materials"]}

    def test_equivalence(self):
        self.assertFalse(data.pair_report(self.base))
        self.assertEqual(
            {r["key"] for r in self.rows["law"]["rows"]},
            {r["key"] for r in self.rows["law.kk"]["rows"]},
        )
        self.rows["stations.kk"]["rows"][0]["address"] = "Облачная көшесі, 8-үй"
        self.rows["candidates.kk"]["rows"].reverse()
        self.rows["law.kk"]["enabled"] = False
        report = " ".join(data.pair_report(self.base))
        for code in ("law", "stations", "candidates"):
            self.assertIn(code, report)
        with self.assertRaises(ValueError):
            data.check_work(self.base)

    def test_demo_import_by_hash(self):
        for kind in data.FIELDS:
            ext = ".txt" if kind == "law" else ".csv"
            for suffix in ("", ".kk"):
                src = ROOT / "demo" / (kind + suffix + ext)
                copy = self.tmp / ("Официальный документ" + suffix + ext)
                copy.write_bytes(src.read_bytes())
                self.assertTrue(data.read(copy, kind)["synthetic"])
        law = self.tmp / "law.txt"
        law.write_text("Статья 1. Иная редакция\n1. Пример.", "utf8")
        self.assertFalse(data.read(law, "law").get("synthetic"))

    def test_two_languages(self):
        p = self.tmp / "law.kk.txt"
        p.write_text(
            "1-тарау. Тест\n2-1-бап. ӘҒҚҢӨҰҮҺІ\n1. Бір.\nЕскертпе. Ескі атау.\nҚосымша шарт.\n2-3. Алып тасталды.\n3. Соңы.\n2-1) Ерекшелік.\n3-бап. Күші жойылды.\nМәтін.",
            "utf8",
        )
        m = data.read(p, "law")
        self.assertEqual((m["id"], m["pair"], m["lang"]), ("law.kk", "law", "kk"))
        self.assertEqual(m["rows"][0]["title"], "ӘҒҚҢӨҰҮҺІ")
        self.assertEqual(
            [r["note"] for r in m["rows"]], ["", "", "1", "", "1", "", "", "1", "1"]
        )
        self.assertEqual(m["rows"][6]["sub"], "2-1")
        with self.assertRaises(ValueError):
            data.read(p, "law", "ru")
        self.assertEqual(
            data._pdf_paragraphs(
                "Статья 1. Тест\n    1. Условие\nтолько с картой.\n    2. Возврат.\n    Сноска. Примечание."
            ),
            "Статья 1. Тест\n1. Условие только с картой.\n2. Возврат.\nСноска. Примечание.",
        )

    def test_invalid_csv(self):
        p = self.tmp / "stations.kk.csv"
        p.write_text("city;number;address;info\nПавлодар;42;көше\n", "utf8")
        with self.assertRaises(ValueError):
            data.read(p, "stations")
        p.write_text("city;number;address;info\nПавлодар;42;көше;кіру;extra\n", "utf8")
        with self.assertRaises(ValueError):
            data.read(p, "stations")
        self.rows["candidates"]["rows"][0]["status"] = "preferred"
        with self.assertRaises(ValueError):
            data.validate(self.base)

    def test_dependent_answers(self):
        self.rows["law.kk"]["rows"][2]["text"] = "2. Қосымша."
        data.validate(self.base)
        self.assertTrue(all(r["review"] for r in self.rows["faq.kk"]["rows"]))
        self.assertTrue(all(not r.get("review") for r in self.rows["faq"]["rows"]))
        self.rows["faq.kk"]["rows"][0]["ref"] = "law"
        with self.assertRaises(ValueError):
            data.validate(self.base)

    def test_signed_updates(self):
        src = self.tmp / "выгрузка.json"
        fp = data.export_bundle(src, "demo", self.base, self.tmp)
        other = self.tmp / "другой"
        other.mkdir()
        self.assertEqual(data.import_bundle(src, "demo", other, fp), self.base)
        with self.assertRaises(ValueError):
            data.import_bundle(src, "work", other, fp)
        with self.assertRaises(ValueError):
            data.import_bundle(src, "demo", other)
        unsigned = {"mode": "demo", "data": self.base}
        altered = json.loads(src.read_bytes())
        altered["data"]["offset"] = 301
        for payload in (unsigned, altered):
            src.write_text(json.dumps(payload))
            with self.assertRaises(ValueError):
                data.import_bundle(src, "demo", other, fp)
        attacker = other / "выгрузка.json"
        fp2 = data.export_bundle(attacker, "demo", self.base, other)
        self.assertNotEqual(fp, fp2)
        with self.assertRaises(ValueError):
            data.import_bundle(attacker, "demo", self.tmp, fp)

    def test_integrity_and_rebuild(self):
        store = data.Store(self.db)
        store.publish(self.base, ["первый"], b"\x01\x02")
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("update idx set words='подмена'")
        with self.assertRaisesRegex(ValueError, "FTS5"):
            store.load()
        store.repair(lambda _: ["учаске"])
        self.assertEqual(store.find(1, {"учаске"}), {0})
        self.assertEqual(store.load()[0], 1)
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("update versions set vectors=x'0103'")
        with self.assertRaisesRegex(ValueError, "Снимок"):
            store.load()
        with self.assertRaisesRegex(ValueError, "Снимок"):
            store.repair(lambda _: ["bad"])
        self.assertEqual(store.find(1, {"учаске"}), {0})

    def test_atomic_rollback_and_timeout(self):
        s = data.Store(self.db)
        s.publish(self.base, ["ескі"], None)
        new = copy.deepcopy(self.base)
        new["district"] = "Юг"

        def invalid():
            yield "жаңа"
            raise TimeoutError

        with self.assertRaises(TimeoutError):
            s.publish(new, invalid(), None)
        self.assertEqual(s.load()[1], self.base)
        self.assertEqual(s.find(1, {"ескі"}), {0})
        s.publish(new, ["жаңа"], None)
        self.assertEqual(s.load()[1], new)
        v, previous, _ = s.load(True)
        self.assertEqual(v, 1)
        s.publish(previous, ["ескі"], None)
        self.assertEqual(s.load()[1], self.base)
        self.assertEqual(s.find(3, {"ескі"}), {0})

    def test_migrate_v1(self):
        d = data.empty()
        for name in ("faq", "law"):
            m = self.rows[name]
            for key in ("lang", "pair"):
                m.pop(key)
            for r in m["rows"]:
                del r["key"]
            d["materials"].append(m)
        law = self.rows["law"]
        sha = hashlib.sha256(
            json.dumps(
                [law["source"], law["edition"], law["rows"]], sort_keys=True
            ).encode()
        ).hexdigest()
        for r in self.rows["faq"]["rows"]:
            r["stamp"] = sha
        with closing(sqlite3.connect(self.db)) as con, con:
            con.executescript("""
                create table versions(id integer primary key,data text,vectors blob);
                create table current(id integer);
                create virtual table idx using fts5(words,version unindexed,pos unindexed);
                insert into idx values('наушник',1,0);
                insert into current values(1);
            """)
            con.execute("insert into versions values(1,?,NULL)", (json.dumps(d),))
        s = data.Store(self.db)
        _, loaded, _ = s.load()
        self.assertEqual(s.find(1, {"науш"}), {0})
        self.assertTrue(all(m["lang"] == "ru" for m in loaded["materials"]))
        self.assertFalse(loaded["materials"][0]["rows"][0].get("review"))
        self.assertIn("key", loaded["materials"][0]["rows"][0])

    def test_single_source_mismatch(self):
        draft = data.empty()
        draft["materials"] = [self.rows["law"], self.rows["law.kk"]]
        for m in draft["materials"]:
            m.pop("synthetic")
        self.assertEqual(data.check_work(draft), draft)
        draft["materials"][0]["edition"] = "2026-02-02"
        with self.assertRaises(ValueError):
            data.check_work(draft)

    def test_pairs_preserve_groups_and_context(self):
        row = self.rows["candidates.kk"]["rows"][0]
        row["district"] = "Оңтүстік"
        self.assertIn("candidates · RU ≠ KK", data.pair_report(self.base))
        row["district"] = "Солтүстік"
        self.base.update(city="Янтарск", city_kk="Лазурск")
        self.assertEqual(data.pair_report(self.base), ["stations · RU ≠ KK"])
        self.base["city_kk"] = "Янтарск"
        self.assertFalse(data.pair_report(self.base))
        row["election"] = "Қалалық мәслихат"
        self.assertIn("candidates · RU ≠ KK", data.pair_report(self.base))

    def test_snapshot_pins_all_sources(self):
        known = json.loads((ROOT / "data/review/manifest.json").read_bytes())
        manifest = self.tmp / "реестр.json"
        out = self.tmp / "повтор"
        with patch.object(collect, "fetch", side_effect=AssertionError) as fetch:
            for altered in [
                {"items": known["items"][:-1]},
                {"items": [known["items"][0]] * 4},
                {
                    "items": [
                        *known["items"][:-1],
                        dict(known["items"][-1], url="https://invalid.invalid/"),
                    ]
                },
                {"approved": True},
            ]:
                collect.dump(manifest, known | altered)
                with self.assertRaises(ValueError):
                    collect.snapshot(out, manifest)
            fetch.assert_not_called()
        collect.dump(manifest, known)
        first = known["items"][0]
        with (
            patch.object(collect, "fetch", return_value=(first["url"], b"%PDF-1.0")),
            self.assertRaisesRegex(ValueError, "Изменился PDF"),
        ):
            collect.snapshot(out, manifest)
        self.assertFalse((out / "pinned" / first["file"]).exists())

    def test_failed_collection_keeps_previous(self):
        out = self.tmp / "Снимок"
        source = out / f"{collect.LAW}.json"
        draft = out / "law.pending.json"
        collect.dump(source, [{"id": "previous"}])
        collect.dump(draft, {"ticket": "unchanged"})
        with (
            patch.object(collect, "fetch", side_effect=AssertionError),
            patch("builtins.print"),
        ):
            self.assertEqual(collect.run(out, self.tmp, only_law=True), 1)
        self.assertEqual(collect.load(source), [{"id": "previous"}])
        self.assertEqual(collect.load(draft), {"ticket": "unchanged"})
        self.assertEqual(
            collect.load(out / "last-run.json")[collect.LAW]["status"], "blocked"
        )

    def test_update_in_protected_work_mode(self):
        # Никаких окон и моделей. Проверяем настоящий обработчик импорта и публикации.
        from app import App
        from engine import Index

        sender = self.tmp / "издатель"
        sender.mkdir()
        bundle = sender / "обновление.json"
        store = data.Store(self.db)
        events = []
        app = App.__new__(App)
        app.send = lambda **payload: events.append(payload)
        app.admin, app.deployed, app.enc = True, True, None
        app.index, app.store = Index(store), store
        with (
            patch("app.HOME", self.tmp),
            patch("app.MODE", "work"),
            patch("app.DEMO", False),
            patch.object(socket.socket, "connect", side_effect=AssertionError),
        ):
            with self.assertRaisesRegex(ValueError, "Демонстрационные данные"):
                app.event({"op": "publish", "data": self.base, "approve": True})
            draft = data.empty()
            for lang, words in [
                ("ru", "Статья 5. Учебный макет\n1. В зале стоит макет."),
                ("kk", "5-бап. Оқу макеті\n1. Залда макет бар."),
            ]:
                path = self.tmp / f"book.{lang}.txt"
                path.write_text(words, "utf8")
                app.event({"op": "import", "kind": "law", "path": path, "data": draft})
                draft = events[-1]["draft"]
                draft["materials"][-1].update(source="Test", edition="2026-01-30")
                if lang == "ru":
                    with self.assertRaisesRegex(ValueError, "Сверьте пары"):
                        app.event({"op": "publish", "data": draft, "approve": True})
            fp = data.export_bundle(bundle, "work", draft, sender)
            transfer = {"op": "import", "kind": "bundle", "path": bundle, "trusted": fp}
            app.event(transfer)
            pending = events[-1]["draft"]
            app.event({"op": "publish", "data": pending, "approve": False})
            self.assertEqual(store.load()[0], 0)
            app.event({"op": "publish", "data": pending, "approve": True})
            self.assertEqual(store.load()[0], 1)
            bundle.write_bytes(bundle.read_bytes()[:-12])
            with self.assertRaises(ValueError):
                app.event(transfer)
            self.assertEqual(store.load(), (1, pending, None))
            for lang, question in (("kk", "5-бап"), ("ru", "статья 5")):
                self.assertEqual(Index(store).answer(question, lang=lang).kind, "law")
            disabled = copy.deepcopy(pending)
            for document in disabled["materials"]:
                document["enabled"] = False
            app.event({"op": "publish", "data": disabled, "approve": True})
            self.assertFalse(Index(store).answer("статья 5").source)
            app.event({"op": "rollback"})
            self.assertEqual(store.load()[0], 2)
            app.event({"op": "publish", "data": events[-1]["draft"], "approve": True})
            self.assertEqual(store.load(), (3, pending, None))

    def test_downloads_and_changes(self):
        a = collect.ADILET + "/rus/docs/Z950002464_"
        self.assertEqual(collect.canonical(a + ";jsessionid=abc"), a)
        for url in (
            "http://old.adilet.zan.kz/",
            a.replace("zan.kz", "zan.kz.invalid"),
            "file:///tmp",
        ):
            with self.assertRaises(ValueError):
                collect.canonical(url)
        prev = {"sha256": "1", "units": {"a": "1", "b": "1"}}
        now = {"sha256": "2", "units": {"a": "2", "c": "1"}}
        diff = collect.compare(prev, now)
        self.assertEqual(
            [diff[k] for k in ("added", "removed", "changed")], [["c"], ["b"], ["a"]]
        )

    def test_same_line_and_duplicates(self):
        text = "Избирательный участок № 1\nМестонахождение: Площадь 2 Избирательный участок № 2\nМестонахождение: Полевая 1"
        entries, dup = collect.station_addresses(text + "\n" + text, "rus")
        self.assertEqual(entries, {"1": "Площадь 2", "2": "Полевая 1"})
        self.assertEqual(dup, ["1", "2"])
        with self.assertRaises(ValueError):
            collect.station_addresses(
                text + "\n" + text.replace("Площадь 2", "Площадь 3"), "rus"
            )
        self.assertEqual(
            collect.station_addresses(
                "№ 1 сайлау учаскесі\nОрналасқан жері: Төле би 7", "kaz"
            )[0],
            {"1": "Төле би 7"},
        )
        self.assertEqual(
            collect.station_mismatches(entries, {"1": "Төле би 2", "2": "Абай 6"}),
            ["2"],
        )
