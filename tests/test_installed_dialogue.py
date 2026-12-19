"""Private transport and provenance tests. No acceptance corpus or inference."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import acceptance as a
import checks


class NativeDialogueTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.identity = {"platform": "macos-frozen", "protocol": 1, "files": {}}

    def test_version_and_source_selection(self):
        (self.root / "models").mkdir()
        for name in ("demo.sqlite", "Samgai"):
            (self.root / name).write_bytes(b"stub")
        for revision in ("0.2.5", "0.2.6"):
            (self.root / "models/manifest.json").write_text(json.dumps({
                "files": {"pronunciation.json": {"revision": revision}}
            }))
            explicit = a.installed_runtime(self.root, "installed")
            self.assertEqual(explicit["platform"], "macos-frozen")
            self.assertEqual(a.installed_runtime(self.root, "auto"),
                             explicit if revision == "0.2.6" else None)
            self.assertIsNone(a.installed_runtime(self.root, "source"))
        (self.root / "runtime").mkdir()
        (self.root / "runtime/python.exe").touch()
        with self.assertRaises(FileNotFoundError):
            a.installed_runtime(self.root, "installed")
        for name in ("Samgai.exe", "app.py", "checks.py", "engine.py",
                     "session.py", "ru.py", "materials.py", "router.py"):
            (self.root / name).touch()
        win = a.installed_runtime(self.root, "installed")
        self.assertEqual(win["platform"], "windows-embedded")
        self.assertEqual(win["files"]["session.py"], a.hash_file(self.root / "session.py"))

    def test_no_source_runtime(self):
        with self.assertRaises(ValueError):
            checks._dialogue_identity(self.root)

    def test_protocol_fail_closed(self):
        with patch.object(checks, "_dialogue_identity", return_value=self.identity), \
             patch.object(checks, "verify"):
            for raw in (b"not-json\n", b"[true,{}]\n", b"[2,{}]\n", b"*" * 18000,
                        b'[1,{"op":"begin","mode":"work","lang":"ru"}]\n',
                        b'[1,{"op":"turn","question":"mock","now":null}]\n',
                        b'[1,{"op":"ping","path":"forbidden"}]\n'):
                buf = io.BytesIO()
                self.assertEqual(checks.dialogue_probe(self.root, io.BytesIO(raw), buf), 1)
                first, error = map(json.loads, buf.getvalue().splitlines())
                self.assertEqual(first, [0, self.identity])
                self.assertEqual(error[0], -1)
                self.assertNotIn(b"forbidden", buf.getvalue())
            buf = io.BytesIO()
            stream = io.BytesIO(b'[1,{"op":"ping"}]\n')
            self.assertEqual(checks.dialogue_probe(self.root, stream, buf), 0)
            self.assertEqual(json.loads(buf.getvalue().splitlines()[1]), [1, {"ok": True}])

    def test_real_dialogue_greeting_only(self):
        service = checks._DialogueProbe(self.root, self.root)
        try:
            for lang in ("ru", "kk"):
                index = SimpleNamespace()
                d = checks.Dialogue(index, True, service.router)
                service.current = d
                d.lang = service.lang = lang
                body = service.handle(dict(op="turn", question="ПРИВЕТСТВИЕ", now=None))
                self.assertEqual(body["action"], "welcome")
                self.assertEqual(body["answer"], d.hello)
                self.assertFalse(body["llm"])
                self.assertFalse(service.router.worker)
        finally:
            service.router.close()

    def test_proxy_with_no_checkout_fallback(self):
        transport = a.InstalledDialogue.__new__(a.InstalledDialogue)
        transport.reference = {}
        transport.trace = []
        greeting = {"hello": "service", "rate": 0}
        state = dict(answer="service", lang="ru", action="welcome", source="",
                     has_text=False, candidate_args=[], parts=False, context=False,
                     pos=0, rate=0, search_ms=0, llm=[])
        step = dict(input="ПРИВЕТСТВИЕ", actions=["welcome"], sources=[], voice="ru",
                    forbid=[], facts=[])
        case = dict(id="unit", group="check", layer="speech", precondition="demo", ru=[step])
        with patch.object(a, "fixture", side_effect=AssertionError), \
                patch.object(a.session, "Dialogue", side_effect=AssertionError), \
                patch.object(transport, "_exchange", side_effect=[greeting, state]):
            result = a.run_case(case, "ru", transport, None, None, None, None)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["dialogue"], "installed")
        with patch.object(transport, "_exchange", side_effect=[greeting, {}]):
            with self.assertRaises(a.InstalledFailure):
                a.run_case(case, "ru", transport, None, None, None, None)

    @unittest.skipIf(os.name == "nt", "POSIX process group test")
    def test_abort_untrusted_or_hung_child(self):
        popen = subprocess.Popen
        children = []

        def spawn(cmd, **options):
            self.assertNotIn("PYTHONPATH", options["env"])
            self.assertNotIn("SAMGAI_OLD_STATE", options["env"])
            self.assertEqual(options["cwd"], self.root)
            self.assertTrue(options["start_new_session"])
            child = popen([sys.executable, "-IB", "-c", program], **options)
            children.append(child)
            return child

        with patch.object(a.materials, "demo", return_value={}), \
                patch.dict(os.environ, {"SAMGAI_OLD_STATE":"should-not-leak"}), \
                patch("subprocess.Popen", spawn):
            for program in ("print('[0,{}]')", "print('bad')", "import time; time.sleep(60)"):
                with self.assertRaises(a.InstalledFailure):
                    a.InstalledDialogue(self.root, self.identity, timeout=0.25)
                self.assertIsNotNone(children[-1].poll())
