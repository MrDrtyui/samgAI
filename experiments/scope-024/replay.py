"""No live recognition or inference. Compare saved 0.2.4 decisions only."""
import argparse
import collections
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from functools import partial
from unittest.mock import patch

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(TMPDIR=str(HERE), SQLITE_TMPDIR=str(HERE), TOKENIZERS_PARALLELISM="false")
tempfile.tempdir = str(HERE)
import acceptance as a
import materials
from test_scope import POSITIVE, NEGATIVE


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


MODES = ("frozen", "intent", "scope", "recommended")
LANGS = ("ru", "kk")
FROZEN = module("base024", "frozen.py")
TRIAL = module("proposed", "engine.py")
RECOMMENDED = module("recommended_engine", "recommended/engine.py")
DIALOGUE = module("dialog024", "session.py")
SETS = {
    "text": "", "regression": "independent", "unseen-text": "unseen",
    "fresh-text": "fresh", "v3-text": "fresh_v3", "v4-text": "fresh_v4",
    "final": "", "unseen-wav": "unseen", "fresh-wav": "fresh",
    "v3-wav": "fresh_v3", "v4-wav": "fresh_v4", "alternate": "fresh",
}
V5 = {"v5-text": "fresh_v5", "v5-wav": "fresh_v5"}


class Router:
    def __init__(self, row):
        self.row = row
        self.called = []
        self.missing = False

    def route(self, q, lang, topic, cancel):
        assert q == self.row["transcript"] and not self.called
        self.called = [lang, topic]
        if not self.row["llm"]:
            # The archived chat took a literal path. A new inference is
            # unavailable, so mark the row and simulate no model guidance.
            self.missing = True
            return SimpleNamespace(question=q, lang=lang, name="", confidence=0)
        trace, = self.row["llm"]
        return SimpleNamespace(question=q, lang=lang, name=trace["action"], confidence=trace["score"])

    def close(self):
        pass


def fixture(tmp):
    # The same small local encoder as in 0.2.4, restricted to one CPU thread.
    # Cache exact batches to avoid redoing the same work for each policy.
    import onnxruntime as ort
    runtime = ort.SessionOptions()
    runtime.intra_op_num_threads = runtime.inter_op_num_threads = 1
    runtime.add_session_config_entry("session.intra_op.allow_spinning", "0")

    class Memo(FROZEN.Encoder):
        batches = {}

        def run(self, texts):
            key = tuple(texts)
            if key not in self.batches:
                self.batches[key] = super().run(texts)
            return self.batches[key]

    with patch.object(ort, "InferenceSession", partial(ort.InferenceSession, sess_options=runtime)):
        enc = Memo(ROOT/"models/semantic")
    cache = {}
    def get(env, mode):
        key = (env, mode)
        if key in cache:
            return cache[key]
        path = tmp / env
        if not path.exists():
            path.mkdir()
            a.fixture(env, path, enc)
        module = {"frozen": FROZEN, "recommended": RECOMMENDED}.get(mode, TRIAL)

        class Index(module.Index):
            now = None

            def answer(self, *args, **kw):
                if self.now is not None:
                    kw["now"] = self.now
                return super().answer(*args, **kw)

        value = Index(materials.Store(path / "index.sqlite"), enc=enc)
        value.policy = mode
        cache[key] = value
        return value
    return get


def one_case(get, mode, lang, case, archived):
    env = case["precondition"]
    d = DIALOGUE.Dialogue(get(env, mode), demo=not env.startswith("work-"))
    turns = []
    for i, (step, saved) in enumerate(zip(case[lang], archived["steps"], strict=True)):
        d.index.now = a.clock(env, i)
        d.lang = d.lang or lang
        assert step["input"] == saved["input"]
        q = saved["transcript"]
        common = dict(id=case["id"], n=i+1, transcript=q,
                      expected=step["actions"], llm=[r["action"] for r in saved["llm"]])
        if not q:
            assert saved["action"] == "retry"
            turns.append(dict(**common, action="retry", source="", answer=saved["answer"],
                              lang=d.lang, errors=["asr_retry"], route=[], missing=False))
            continue
        d.router = Router(saved)
        rate = d.rate
        answer = d.respond(q)
        row = dict(**common, action=d.action, source=d.last.source, answer=answer,
                   lang=d.lang, errors=a.inspect_step(step, d, answer, rate),
                   route=d.router.called, missing=d.router.missing)
        turns.append(row)
    return turns


def scores(rows):
    roster = [r for r in rows if r["action"] == "list_candidates"]
    return dict(steps=len(rows), retry=sum(r["action"] == "retry" for r in rows),
                model_calls=sum(bool(r["route"]) for r in rows),
                action_correct=sum(r["action"] in r["expected"] for r in rows),
                dialogue_ok=sum(not r["errors"] for r in rows),
                dialogue_cases=len({r["id"] for r in rows}),
                dialogue_pass=len({r["id"] for r in rows}) - len({r["id"] for r in rows if r["errors"]}),
                roster=len(roster), roster_target=sum("list_candidates" in r["expected"] for r in rows),
                roster_correct=sum(not r["errors"] for r in roster),
                roster_unexpected=sum("list_candidates" not in r["expected"] for r in roster),
                missing_routes=sum(r["missing"] for r in rows))


def compare(get, lang, archive, cases):
    saved = [c for c in archive["results"][lang] if c["status"] in ("PASS", "FAIL")]
    by_id = {c["id"]: c for c in cases if c["layer"] == "speech"}
    assert {c["id"] for c in saved} == set(by_id)
    data = {mode: [r for c in saved for r in one_case(get, mode, lang, by_id[c["id"]], c)] for mode in MODES}
    assert data["scope"] == data["recommended"]
    old = data["frozen"]
    mismatches = []
    for row, original in zip(old, [r for c in saved for r in c["steps"]], strict=True):
        if not row["transcript"]:
            continue
        mismatch = [k for k in ("action", "source", "answer", "lang") if row[k] != original[k]]
        if mismatch or bool(row["route"]) != bool(original["llm"]):
            mismatches.append([row["id"], row["n"], mismatch, original["action"], row["action"]])
    results = {m: scores(data[m]) for m in MODES}
    results["fidelity_mismatches"] = mismatches
    for mode in MODES[1:]:
        deltas = []
        for b, t in zip(old, data[mode], strict=True):
            if b == t:
                continue
            deltas.append(dict(id=b["id"], n=b["n"], input=b["transcript"],
                               expected=b["expected"], llm=b["llm"],
                               old=[b["action"], b["errors"]], new=[t["action"], t["errors"]],
                               route_changed=t["route"] != b["route"], missing=t["missing"]))
        results[mode]["delta"] = deltas
    return results


def probes(get, lang, hint):
    probes = []
    for positive, table in ((True, POSITIVE), (False, NEGATIVE)):
        for ident, *queries in table:
            q = queries[LANGS.index(lang)]
            row = dict(id=ident, input=q, positive=positive)
            for mode in MODES:
                index = get("demo", mode)
                index.now = None
                answer = index.answer(q, lang=lang, demo=True, tool=hint)
                roster = answer.kind == "candidates"
                if roster:
                    assert answer.campaign and answer.source and answer.keys
                    assert len(answer.text.splitlines()) == 1 + len(answer.keys)
                wanted = ident in ("nominated", "nominees")
                ok = (roster and answer.args == (wanted,)) if positive else not roster
                row[mode] = dict(action=answer.kind, status=answer.args[0] if roster else None, ok=ok)
            assert row["scope"] == row["recommended"]
            probes.append(row)
    return probes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--measured-v5", action="store_true")
    args = parser.parse_args()
    assert sha(HERE/"frozen.py") == "c1a1f64a6c8adcf0495c559fee7c880f3edf07f1de8e0b4dacd5e98fb76d6b89"
    assert sha(HERE/"session.py") == "15da0749f6a3c49ff7876fc4e35c8a16a8098846ea95ef884c637c23b7d85eb6"
    report = {"hashes": {p.name: sha(p) for p in sorted(HERE.glob("*.py"))},
              "cases": {}, "probes": {}, "journals": {}}
    for p in sorted((HERE/"recommended").rglob("*.py")):
        report["hashes"][str(p.relative_to(HERE))] = sha(p)
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        get = fixture(Path(tmp))
        for name, flag in (V5 if args.measured_v5 else SETS).items():
            path = ROOT / "evidence" / (name + ".json")
            archive = json.loads(path.read_text())
            digest, cases = a.load_cases(**({flag: True} if flag else {}))
            assert archive["sha256"] == digest
            report["cases"][flag] = digest
            journal = dict(sha256=sha(path), mode=archive["level"])
            for lang in LANGS:
                comp = compare(get, lang, archive, cases)
                assert not comp["fidelity_mismatches"]
                journal[lang] = comp
                print(name, lang, "mismatch", comp["fidelity_mismatches"][:4], "roster",
                      [comp[m]["roster"] for m in MODES], "correct",
                      [comp[m]["action_correct"] for m in MODES], "changes",
                      [len(comp[m]["delta"]) for m in MODES[1:]])
            report["journals"][name] = journal
        if not args.measured_v5:
            for lang in LANGS:
                for hint in ("", "list_candidates"):
                    runs = probes(get, lang, hint)
                    report["probes"][lang + ("-hint" if hint else "-plain")] = runs
                    print(lang, hint or "plain", "correct positive / false listing", [
                        [sum(row["positive"] and row[m]["ok"] for row in runs),
                         sum(not row["positive"] and not row[m]["ok"] for row in runs)] for m in MODES])
    name = "report-v5.json" if args.measured_v5 else "report.json"
    (HERE / name).write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n")


if __name__ == "__main__":
    main()
