import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from native import windows_entry as entry


class WindowsEntryTests(unittest.TestCase):
    NET_KEY = ("LM", r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full")
    CLIENT = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    EDGE_USER = ("CU", rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{CLIENT}")
    EDGE_MACHINE = ("LM", rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{CLIENT}")

    def setUp(self):
        self.keys = {self.NET_KEY: {"Release": 394802}}

        def open_key(root, path):
            if (root, path) not in self.keys:
                raise FileNotFoundError(path)
            return nullcontext(self.keys[root, path])

        def query_value(key, name):
            if name not in key:
                raise FileNotFoundError(name)
            return key[name], 0

        self.registry = SimpleNamespace(
            HKEY_LOCAL_MACHINE="LM",
            HKEY_CURRENT_USER="CU",
            OpenKey=Mock(side_effect=open_key),
            QueryValueEx=query_value,
        )
        self.enterContext(patch.dict(sys.modules, winreg=self.registry))
        self.run_path = self.enterContext(patch.object(entry.runpy, "run_path"))
        self.message = Mock(return_value=1)
        windll = SimpleNamespace(user32=SimpleNamespace(MessageBoxW=self.message))
        self.enterContext(patch("ctypes.windll", windll, create=True))
        self.enterContext(patch.object(sys, "stderr", None))
        self.enterContext(patch.object(sys, "argv", ["windows_entry.py", "--demo"]))

    def test_gui_launch_preserves_cwd_and_arguments(self):
        cwd, argv = Path.cwd(), sys.argv.copy()
        self.keys[self.EDGE_MACHINE] = {"pv": "86.0.622.0"}
        entry.main()
        self.run_path.assert_called_once_with(
            str(Path(entry.__file__).resolve().with_name("app.py")), run_name="__main__"
        )
        self.assertEqual(Path.cwd(), cwd)
        self.assertEqual(sys.argv, argv)
        self.message.assert_not_called()

    def test_current_user_and_preview_channels(self):
        self.keys[self.EDGE_USER] = {"pv": "137.0.1.0"}
        self.assertIsNone(entry.gui_requirement())
        del self.keys[self.EDGE_USER]
        self.keys["CU", r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}"] = {
            "pv": "99.0.1.2"
        }
        self.assertIsNone(entry.gui_requirement())

    def test_missing_or_unsupported_framework(self):
        for record in ({}, {"Release": 394801}, {"Release": "not a DWORD"}):
            with self.subTest(record=record):
                self.keys[self.NET_KEY] = record
                self.assertIn(".NET Framework", entry.gui_requirement())
        self.registry.OpenKey.side_effect = PermissionError
        self.assertIn(".NET Framework", entry.gui_requirement())

    def test_missing_or_unsupported_webview(self):
        for version in ("0.0.0.0", "86.0.621.99", "bad", "87.0", "109.-1.0.1"):
            with self.subTest(version=version):
                self.keys[self.EDGE_MACHINE] = {"pv": version}
                self.assertIn("WebView2", entry.gui_requirement())
        self.keys.clear()
        self.assertIn(".NET Framework", entry.gui_requirement())

    def test_bilingual_error_before_app(self):
        with self.assertRaises(SystemExit) as error:
            entry.main()
        self.assertEqual(error.exception.code, 73)
        self.message.assert_called_once()
        message = self.message.call_args.args[1]
        self.assertIn("Терезені", message)
        self.assertIn("Для открытия", message)
        self.assertIn("WebView2", message)
        self.run_path.assert_not_called()

    def test_headless_skips_registry_and_dialog(self):
        flags = ["--self-check", "--voice-worker", "--console", "--probe", "--init"]
        for flag in flags:
            with self.subTest(flag=flag), patch.object(sys, "argv", [*sys.argv, flag]):
                entry.main()
        self.assertEqual(self.run_path.call_count, len(flags))
        self.registry.OpenKey.assert_not_called()
        self.message.assert_not_called()


if __name__ == "__main__":
    unittest.main()
