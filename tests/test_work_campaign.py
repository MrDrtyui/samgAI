"""Offline employee workflow and UTC+05 date boundaries, local synthetic records."""

import copy
import runpy
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

import app
import materials
from engine import Index


class WorkCampaignTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.events = []
        self.ui = app.App.__new__(app.App)
        self.ui.admin = self.ui.deployed = True
        self.ui.enc = None
        self.ui.store = materials.Store(self.home / "work.sqlite")
        self.ui.index = Index(self.ui.store)
        self.ui.send = lambda **event: self.events.append(event)
        self.enterContext(patch.multiple(app, HOME=self.home, DEMO=False, MODE="work"))
        d = materials.empty()
        d.update(
            election="Учебные выборы",
            election_kk="Оқу сайлауы",
            district="Север",
            district_kk="Солтүстік",
        )
        for lang in ("ru", "kk"):
            suffix = "_kk" if lang == "kk" else ""
            area = d["election" + suffix] + ";" + d["district" + suffix]
            path = self.home / f"fixture.{lang}.csv"
            path.write_text(
                "key;campaign;election;district;name;status;nominated\n"
                f"a;A;{area};Тест А;registered;no\n"
                f"b;B;{area};Тест Б;nominated;yes\n",
                encoding="utf8",
            )
            self.ui.event(
                {"op": "import", "kind": "candidates", "path": path, "data": d}
            )
            d = self.events[-1]["draft"]
            d["materials"][-1].update(
                source="Test",
                edition="2026-06-01",
                start="2026-01-01",
                end="2026-12-31",
            )
        self.d = d

    def publish(self, approve=True):
        self.ui.event({"op": "publish", "data": self.d, "approve": approve})

    def check_lists(self, index, selection, when="2026-12-31T18:59:59"):
        t = datetime.fromisoformat(when).replace(tzinfo=UTC)
        for lang, reg, nom in [
            (
                "ru",
                "Список зарегистрированных кандидатов",
                "Какие кандидаты выдвинуты?",
            ),
            ("kk", "Тіркелген кандидаттардың тізімі", "Қандай кандидаттар ұсынылды?"),
        ]:
            for q, code, key in ((reg, "A", "a"), (nom, "B", "b")):
                with self.subTest(lang=lang, query=q, selection=selection, when=when):
                    a = index.answer(q, lang=lang, now=t)
                    self.assertEqual(a.keys, (key,) if code == selection else ())
                    self.assertEqual(a.campaign, code == selection)
                    self.assertEqual(bool(a.source), code == selection)

    def test_legacy_without_selection(self):
        for code in ("", None, "unknown"):
            d = copy.deepcopy(self.d)
            if code is None:
                del d["campaign"]
            else:
                d["campaign"] = code
            # A stored pre-upgrade snapshot may be inspected and repaired.
            Index(self.ui.store, new=d)
            read = Index(self.ui.store)
            materials.check_work(read.d, existing=True)
            self.check_lists(read, None)
            self.ui.draft(read.d)
            self.assertIn("campaign", self.events[-1]["draft"])
            self.assertTrue(self.events[-1]["pairs"])

    def test_mode_button_on_legacy_database(self):
        folder = self.home / "work"
        folder.mkdir()
        old = materials.Store(folder / "base.sqlite")
        Index(old, new=self.d)
        self.ui.guide = Mock()
        self.ui.guide.state.return_value = {}
        self.ui.voice = Mock(allowed=False)
        self.ui.router = None
        self.ui.diagnostic = ""
        app.MODE, app.DEMO = "demo", True
        with (
            patch.object(app.Controller, "start"),
            patch.object(Index, "day", return_value="2026-06-02"),
        ):
            self.ui.event({"op": "mode"})
            self.assertEqual(app.MODE, "work")
            self.assertFalse(self.ui.admin)
            self.assertIn("Действующих материалов нет", self.ui.ctrl.d.hello)
            self.assertIn("Қолданыстағы деректер жоқ", self.ui.ctrl.d.hello)
            self.check_lists(self.ui.index, None)
            self.ui.admin = True
            self.ui.draft(self.ui.index.d)
            self.d = self.events[-1]["draft"]
            self.d["campaign"] = "A"
            self.publish()
            self.assertEqual(old.load()[0], 2)
            self.ui.event({"op": "exit"})
            self.assertNotIn("Действующих материалов нет", self.ui.ctrl.d.hello)
            self.check_lists(self.ui.index, "A")

    def test_employee_checks_selection_and_approval(self):
        for code in ("", "   ", "unknown"):
            self.d["campaign"] = code
            self.ui.event({"op": "check", "data": self.d})
            self.assertTrue(self.events[-1]["pairs"])
            with self.assertRaisesRegex(ValueError, "код кампании"):
                self.publish()
            self.assertEqual(self.ui.store.load()[0], 0)
        for code in ("A", "B"):
            self.d["campaign"] = code
            self.ui.event({"op": "check", "data": self.d})
            self.assertFalse(self.events[-1]["pairs"])
            before = self.ui.store.load()[0]
            self.publish(False)
            self.assertEqual(self.ui.store.load()[0], before)
            self.publish()
            self.assertEqual(self.ui.store.load()[0], before + 1)
            self.check_lists(Index(self.ui.store), code)
        self.ui.event({"op": "rollback"})
        self.d = self.events[-1]["draft"]
        self.publish()
        self.check_lists(Index(self.ui.store), "A")

    def test_period_and_edition(self):
        self.d["campaign"] = "A"
        self.publish()
        for ts, code in [
            ("2026-05-31T18:59:59", None),
            ("2026-05-31T19:00:00", "A"),
            ("2026-12-31T18:59:59", "A"),
            ("2026-12-31T19:00:00", None),
        ]:
            self.check_lists(Index(self.ui.store), code, ts)
        for m in self.d["materials"]:
            m["edition"] = "2027-01-01"
        with self.assertRaisesRegex(ValueError, "Редакция"):
            self.publish()
        self.check_lists(Index(self.ui.store), "A")
        self.check_lists(Index(self.ui.store, new=self.d), None)

    def test_no_selection_required_without_enabled_lists(self):
        for m in self.d["materials"]:
            m["enabled"] = False
        self.publish()
        self.check_lists(Index(self.ui.store), None)

    def test_only_explicit_work_mode(self):
        for flags, demo in [
            ([], True),
            (["--console"], True),
            (["filename"], True),
            (["--work"], False),
            (["--work", "--demo"], True),
        ]:
            with patch.object(sys, "argv", ["app.py", *flags]):
                result = runpy.run_path(app.__file__, run_name="mode_test")
                self.assertIs(result["DEMO"], demo)
