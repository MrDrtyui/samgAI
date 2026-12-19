"""Run the new tests and existing relevant unit tests with the final file."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [
    str(HERE / "recommended-v2"), str(HERE / "recommended-v2/tests"),
    str(HERE), str(ROOT / "tests"), str(ROOT),
]
tempfile.tempdir = str(HERE)
os.environ.update(TMPDIR=str(HERE), SQLITE_TMPDIR=str(HERE))
import engine

assert Path(engine.__file__).resolve() == HERE / "recommended-v2/engine.py"
suite = unittest.defaultTestLoader.loadTestsFromNames([
    "test_roster_scope", "test_read_scope", "test_followups", "test_neutrality",
    "test_subpoint", "test_dialogue_update", "test_references",
])
sys.exit(0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1)
