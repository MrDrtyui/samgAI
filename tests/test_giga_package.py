"""Model package invariants. No speech, setup, weights or inference needed."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import models


class GigaPackageChecks(unittest.TestCase):
    def test_required_in_both_manifests(self):
        names = {"model.int8.onnx", "tokens.txt", "LICENSE"}
        self.assertEqual(set(models.GIGA_SHA256), names)
        for runner in ("runner/route", "runner/route.exe"):
            paths = models.required(runner)
            for name in names:
                self.assertEqual(paths.count("giga/" + name), 1)

    def test_forged_manifest_cannot_replace_any_giga_file(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "giga").mkdir()
            valid = {name: b"fixture:" + name.encode() for name in models.GIGA_SHA256}
            pins = {name: hashlib.sha256(body).hexdigest() for name, body in valid.items()}

            def inventory():
                entries = {
                    "giga/" + p.name: {"sha256": models.sha(p), "bytes": p.stat().st_size}
                    for p in (root / "giga").iterdir()
                }
                (root / "manifest.json").write_text(json.dumps({"files": entries}))

            with patch.dict(models.GIGA_SHA256, pins):
                for name, body in valid.items():
                    (root / "giga" / name).write_bytes(body)
                inventory()
                self.assertTrue(models.verify(root, {"giga"}))
                for name, body in valid.items():
                    with self.subTest(name=name):
                        p = root / "giga" / name
                        p.unlink()
                        with self.assertRaisesRegex(ValueError, name):
                            models.verify(root, {"giga"})
                        inventory()
                        with self.assertRaisesRegex(ValueError, name):
                            models.verify(root, {"giga"})
                        p.write_bytes(b"forged")
                        inventory()
                        with self.assertRaisesRegex(ValueError, name):
                            models.verify(root, {"giga"})
                        p.write_bytes(body)
                        inventory()
                        self.assertTrue(models.verify(root, {"giga"}))

    def test_other_notices_do_not_collide(self):
        with tempfile.TemporaryDirectory() as work:
            p = Path(work) / "llm" / "LICENSE"
            p.parent.mkdir()
            p.write_text("fixture")
            self.assertEqual(models.check_file(p), models.sha(p))


if __name__ == "__main__":
    unittest.main()
