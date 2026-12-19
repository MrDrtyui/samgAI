import tempfile
from datetime import datetime, timezone
from pathlib import Path

from engine import Encoder, Index
from materials import Store, demo

ROOT = Path(__file__).resolve().parent


def evaluate(enc=None):
    errors = []
    with tempfile.TemporaryDirectory() as p:
        ix = Index(Store(p + "/base"), enc, demo(ROOT))
        for split in ["tune", "test", "holdout"]:
            n = err = false = 0
            for line in (
                (
                    ROOT
                    / (
                        "tests/holdout.tsv"
                        if split == "holdout"
                        else "tests/questions.tsv"
                    )
                )
                .read_text("utf8")
                .splitlines()
            ):
                s, q, k, source = line.split("\t")
                if s != split:
                    continue
                n += 1
                a = ix.answer(q, now=datetime(2027, 1, 1, tzinfo=timezone.utc))
                if a.kind != k or (source != "-" and source not in a.source):
                    print(q, "→", a.kind, a.source, "ожидалось", k, source)
                    errors.append(q)
                    err += 1
                    false += bool(a.source)
            print(
                split, n - err, "из", n, "ошибок", err, "неверных с источником", false
            )
    return errors


if __name__ == "__main__":
    import sys

    raise SystemExit(
        bool(
            evaluate(
                Encoder(ROOT / "models/semantic") if "--semantic" in sys.argv else None
            )
        )
    )
