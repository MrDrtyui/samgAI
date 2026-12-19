"""Diagnostic post-hoc comparison. Never controls a real session or model selection."""

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from session import COMMANDS
from voice_worker import normalized, numeric


def control(text):
    return next(
        (
            name
            for name, pattern in COMMANDS.items()
            if re.fullmatch(pattern, normalized(text).replace("ё", "е"))
        ),
        "",
    )


def proposed(small, large):
    a, b = small["text"], large["text"]
    if (
        a
        and b
        and small["lang"] == large["lang"] == "kk"
        and len(a.split()) <= 2
        and len(b.split()) <= 2
        and not large["uncertain_number"]
        and not small["uncertain_number"]
        and not numeric(a)
        and not numeric(b)
        and control(a)
        and not control(b)
        and small["confidence"] > large["confidence"]
    ):
        return a
    return b


def main():
    out = ROOT / "evidence"
    files = ["kk-voice-checks.json", "kk-vosk-dialogue.json"]
    checks, dialogue = [
        json.loads((out / name).read_bytes())["results"] for name in files
    ]
    result = dict(
        post_hoc=True,
        application=False,
        inputs={
            name: hashlib.sha256((out / name).read_bytes()).hexdigest()
            for name in files
        },
        comparisons={},
    )
    for group, data in (
        ("mandatory", checks),
        ("controls", checks),
        ("dialogue", dialogue),
    ):
        small, large = data["small"], data["large"]
        if group == "dialogue":
            rows = [
                (s["id"], s["recognition"], l["recognition"])
                for c, d in zip(small, large, strict=True)
                for s, l in zip(c["steps"], d["steps"], strict=True)
                if s["id"] == l["id"]
            ]
        else:
            rows = [
                (s.get("case", s.get("wav")), s["hit"], l["hit"])
                for s, l in zip(small[group], large[group], strict=True)
                if s["sha256"] == l["sha256"]
            ]
        assert len(rows) == {"dialogue": 134, "mandatory": 4, "controls": 43}[group]
        changes = [
            dict(id=example, small=s, large=l)
            for example, s, l in rows
            if proposed(s, l) != l["text"]
        ]
        result["comparisons"][group] = dict(n=len(rows), changes=changes)
        print(group, len(rows), len(changes))
    (out / "kk-voice-controls-posthoc.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False), "utf8"
    )


if __name__ == "__main__":
    main()
