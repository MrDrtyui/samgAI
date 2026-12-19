"""One-card bilingual verification study. Standalone and never imports the application UI."""

import argparse
import csv
import hashlib
import json
import os
import platform
import queue
import random
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
import engine
import materials
import router
import session

LANGS = ("ru", "kk")
EDITION = "2026-01-01"
FIXTURES = ("pairs.tsv", "catalog.json", "contract.json", "study.py", "test_study.py")
SOURCE = (
    "engine.py",
    "materials.py",
    "router.py",
    "session.py",
    "voice_worker.py",
    "ru.py",
    "voice_models.py",
    "voice_text.py",
    "native/route.cpp",
)
MODEL = "models/llm/qwen3-4b.gguf"
RUNNER = ROOT / "models" / "runner"


def read(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


CARDS, CONTRACT = read("catalog.json"), read("contract.json")
TESTS = CONTRACT["tests"]
ALPHABET = CONTRACT["alphabet"]


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def dump(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def require(value, desc):
    if not value:
        raise ValueError(desc)


def corpus():
    with (HERE / "pairs.tsv").open(encoding="utf-8") as stream:
        pairs = list(csv.DictReader(stream, delimiter="\t"))
    cases = {}
    for row in pairs:
        for lang in LANGS:
            for label in ("yes", "no"):
                key = ".".join((row["id"], lang, label))
                text = row[label + "_" + lang]
                require(
                    row["card"] in CARDS
                    and key not in cases
                    and 0 < len(text) <= 400
                    and "<|" not in text,
                    key,
                )
                cases[key] = {
                    "question": text,
                    "lang": lang,
                    "family": row["family"],
                    "pair": row["id"] + "." + lang,
                    "card": row["card"],
                    "positive": label == "yes",
                }
    require(
        len(pairs) == 24 and len({x["question"] for x in cases.values()}) == 96, "size"
    )
    return cases


def hashes():
    native = [
        p
        for p in sorted(RUNNER.iterdir())
        if p.name == "route" or p.suffix in {".dylib", ".so"}
    ]
    return {
        "local": {name: digest(HERE / name) for name in FIXTURES},
        "source": {name: digest(ROOT / name) for name in SOURCE},
        "inference": {
            str(path.relative_to(ROOT)): digest(path)
            for path in native + [ROOT / MODEL]
        },
        "baseline": router.config(),
    }


def synthetic_index(directory, code):
    """One fictional bilingual file pair, with supporting paragraph for service cards."""
    data = dict(materials.empty(), demo_date="2026-06-01")
    card = CARDS[code]
    for lang in LANGS:
        subject, _field, answer, extra = card[lang]
        if "number" in card:
            files = {"stations": [code, extra, card["number"], answer, ""]}
        else:
            title = ("Статья 1. " if lang == "ru" else "1-бап. ") + subject.capitalize()
            ref = "law" if lang == "ru" else "law.kk"
            files = {
                "law": title + "\n1. " + answer + "\n",
                "faq": [code, extra, answer, ref, EDITION, "1", "1"],
            }
        for kind, content in files.items():
            ext = "txt" if kind == "law" else "csv"
            path = directory / f"{kind}.{lang}.{ext}"
            if ext == "csv":
                with path.open("w", encoding="utf-8", newline="") as out:
                    w = csv.writer(out, delimiter=";", lineterminator="\n")
                    w.writerow(materials.CSV[kind].split())
                    w.writerow(content)
            else:
                path.write_text(content, encoding="utf-8")
            m = materials.read(path, kind)
            m.update(
                source=f"Study {code} {kind}",
                edition=EDITION,
                received="2026-12-17",
                publisher="Study",
                synthetic=True,
            )
            data["materials"].append(m)
    materials.validate(data)
    require(not materials.pair_report(data), "invalid localized data")
    return engine.Index(materials.Store(directory / (code + ".sqlite")), new=data)


def replay(index, case, choice):
    class Captured:
        used = False

        def route(self, q, lang, topic="", cancel=None):
            require(
                not self.used
                and not topic
                and q == case["question"]
                and lang == case["lang"],
                "inconsistent replay",
            )
            self.used = True
            return router.Action(
                router.TOOLS[choice["letter"]], choice["prob"], q, lang
            )

        def close(self):
            pass

    route = Captured()
    d = session.Dialogue(index, demo=True, router=route)
    d.lang = case["lang"]
    result = d.respond(case["question"])
    answer = d.last
    if answer.source:
        code = case["card"]
        card = CARDS[code]
        kind = answer.kind
        if "number" in card:
            require(
                kind == "station"
                and answer.args == (card["number"],)
                and answer.keys == (code,),
                "unexpected station",
            )
        else:
            require(
                (kind == "faq" and answer.keys == (code,))
                or (kind == "law" and answer.args[:2] == ("1", "1")),
                "unexpected source",
            )
        require(card[case["lang"]][2] in result, "incomplete evidence")
    return {
        "routed": route.used,
        "kind": answer.kind,
        "keys": list(answer.keys),
        "sourced": bool(answer.source),
        "result_sha256": hashlib.sha256(result.encode()).hexdigest(),
    }


def payload(case, test):
    require(test in TESTS, "test")
    subject, field = CARDS[case["card"]][case["lang"]][:2]
    return (
        json.dumps(
            {
                "subject": subject,
                "field": field,
                "question": case["question"],
                "test": test,
            },
            ensure_ascii=False,
        )
        + CONTRACT["suffix"]
    )


def prefix():
    return (
        "<|im_start|>system\n" + CONTRACT["system"] + "<|im_end|>\n<|im_start|>user\n"
    )


def read_verdict(raw):
    if not raw:
        raise RuntimeError("route terminated")
    letter, prob = raw.decode("ascii").split()
    require(
        len(letter) == 1 and letter in ALPHABET and 0 <= float(prob) <= 1,
        "invalid output",
    )
    return letter, float(prob)


class Worker(router.Router):
    """Keep the shipping Router.route protocol, using nice for either alphabet."""

    def __init__(self, phase):
        super().__init__(ROOT / "models", timeout=90)
        self.baseline = phase == "action"
        self.launches = 0

    def start(self):
        require(self.worker is None, "overlap")
        alphabet = "".join(router.TOOLS) if self.baseline else ALPHABET
        self.worker = p = subprocess.Popen(
            [
                "/usr/bin/nice",
                "-n",
                "16",
                str(RUNNER / "route"),
                "../llm/qwen3-4b.gguf",
                alphabet,
            ],
            cwd=RUNNER,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self.answers = answers = queue.Queue()

        def receive():
            try:
                for line in p.stdout:
                    answers.put(line)
            finally:
                answers.put(None)

        threading.Thread(target=receive, daemon=True).start()
        self.send(router.PREFIX if self.baseline else prefix())
        self.launches += 1

    def ask(self, case, test):
        cold = self.worker is None
        start = time.monotonic()
        if self.baseline:
            require(test == "action", "phase")
            action = self.route(case["question"], case["lang"])
            letter = next(k for k, v in router.TOOLS.items() if v == action.name)
            prob = action.confidence
        else:
            if cold:
                self.start()
            self.send(payload(case, test))
            letter, prob = read_verdict(self.answers.get(timeout=self.timeout))
        elapsed = time.monotonic() - start
        try:
            nice = os.getpriority(os.PRIO_PROCESS, self.worker.pid)
        except OSError:
            nice = None
        return {
            "letter": letter,
            "prob": prob,
            "ms": round(elapsed * 1000, 2),
            "cold": cold,
            "nice": nice,
        }


def memory():
    stats = subprocess.check_output(["/usr/bin/vm_stat"], text=True)
    pages = int(re.search(r"page size of (\d+)", stats)[1])
    swaps = int(re.search(r"Swapouts:\s*(\d+)", stats)[1])
    pressure = subprocess.check_output(["/usr/bin/memory_pressure", "-Q"], text=True)
    free = int(re.search(r"free percentage: (\d+)%", pressure)[1])
    return time.monotonic(), swaps * pages, free


class Guard:
    def __init__(self, log):
        self.previous = memory()
        self.log = log
        self.write("monitor_start", self.previous, 0)
        time.sleep(4)

    def write(self, event, sample, delta):
        self.log(
            {
                "event": event,
                "time": stamp(),
                "swapout_total": sample[1],
                "free_percent": sample[2],
                "delta_bytes": delta,
            }
        )

    def check(self, worker):
        if time.monotonic() - self.previous[0] < 4:
            return
        while True:
            now = memory()
            delta = now[1] - self.previous[1]
            self.previous = now
            if delta < 64 * 1024 * 1024 and now[2] >= 18:
                self.write("memory", now, delta)
                return
            worker.close()
            self.write("pause", now, delta)
            print(stamp(), "swap pressure: unloaded, cooling down", flush=True)
            time.sleep(14)


def plan(cases):
    order = list(cases)
    random.Random(CONTRACT["shuffle_seed"]).shuffle(order)
    return [(key, t) for tests in (["action"], TESTS) for key in order for t in tests]


def measure(directory, cases):
    trace = directory / "trace.jsonl"
    steps = plan(cases)
    completed = []
    if trace.exists():
        completed = [
            json.loads(s) for s in trace.read_text(encoding="utf-8").splitlines()
        ]
        require(
            all(
                row["freeze"] == digest(HERE / "freeze.json")
                for row in completed
                if row["event"] == "run"
            ),
            "different lock",
        )
        completed = [
            (row["id"], row["test"]) for row in completed if row["event"] == "inference"
        ]
        require(steps[: len(completed)] == completed, "bad checkpoint")
    with trace.open("a", encoding="utf-8", buffering=1) as out:

        def log(row):
            out.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")

        log(
            {
                "event": "run",
                "time": stamp(),
                "freeze": digest(HERE / "freeze.json"),
                "platform": platform.system(),
                "arch": platform.machine(),
                "python": platform.python_version(),
            }
        )
        guard = Guard(log)
        for phase in ("action", "verification"):
            worker = Worker(phase)
            try:
                for i, (key, test) in enumerate(
                    steps[len(completed) :], start=len(completed) + 1
                ):
                    if (test == "action") != (phase == "action"):
                        continue
                    guard.check(worker)
                    row = worker.ask(cases[key], test)
                    pause = round(max(0.25, min(1.0, row["ms"] * 0.00045)), 3)
                    log(
                        dict(
                            event="inference",
                            time=stamp(),
                            id=key,
                            test=test,
                            **row,
                            sleep=pause,
                        )
                    )
                    if i == 1 or i % 16 == 0:
                        print(stamp(), phase, i, "/", len(steps), flush=True)
                    time.sleep(pause)
            finally:
                worker.close()
    return trace


def check_number(case):
    text = engine.normalize(case["question"], case["lang"])
    nums = re.findall(r"\d+", text)
    number = CARDS[case["card"]].get("number")
    return nums, nums == ([number] if number else [])


def decisions(case, preds, sourced):
    coarse = "B" if "number" in CARDS[case["card"]] else "A"
    action = (
        preds["action"]["letter"] == coarse
        and preds["action"]["prob"] >= CONTRACT["baseline_threshold"]
    )
    slots = all(
        preds[t]["letter"] == "Y" and preds[t]["prob"] >= CONTRACT["threshold"]
        for t in TESTS
    )
    _, match = check_number(case)
    return {
        "action": action,
        "slots": slots,
        "slots_number": slots and match,
        "action_slots_number": action and slots and match,
        "engine": sourced,
        "engine_number": sourced and match,
        "engine_slots_number": sourced and slots and match,
    }


def score(rows, name):
    pairs = {}
    tp = fp = fn = tn = 0
    for row in rows:
        actual = row["decisions"][name]
        truth = row["positive"]
        pairs.setdefault(row["pair"], []).append(actual == truth)
        tp += actual and truth
        fp += actual and not truth
        fn += not actual and truth
        tn += not actual and not truth
    require(all(len(pair) == 2 for pair in pairs.values()), "unpaired")
    return {
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "fpr": round(fp / (tn + fp), 5),
        "recall": round(tp / (tp + fn), 5),
        "exact_pairs": sum(all(v) for v in pairs.values()),
        "pairs": len(pairs),
    }


def timings(rows):
    require(rows, "timings")
    seq = sorted(rows)
    return {
        "n": len(seq),
        "p50_ms": round(statistics.median(seq), 2),
        "p95_ms": seq[(95 * len(seq) + 99) // 100 - 1],
        "max_ms": seq[-1],
    }


def summaries(rows):
    summary = {}
    for scope in ["both", *LANGS]:
        chosen = [row for row in rows if row["lang"] == scope or scope == "both"]
        summary[scope] = {name: score(chosen, name) for name in CONTRACT["baselines"]}
    for family in sorted({row["family"] for row in rows}):
        chosen = [row for row in rows if row["family"] == family]
        summary[family] = {name: score(chosen, name) for name in CONTRACT["baselines"]}
    proceed = (
        all(
            summary[lang]["engine_slots_number"]["fp"] == 0
            and summary[lang]["engine_slots_number"]["tp"]
            == summary[lang]["engine"]["tp"]
            for lang in LANGS
        )
        and summary["both"]["engine_slots_number"]["fp"]
        < summary["both"]["engine"]["fp"]
    )
    return summary, proceed


def analyze(trace, cases):
    data = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    runs = [item for item in data if item["event"] == "run"]
    require(
        runs and all(run["freeze"] == digest(HERE / "freeze.json") for run in runs),
        "provenance",
    )
    records = [item for item in data if item["event"] == "inference"]
    require(
        [(item["id"], item["test"]) for item in records] == plan(cases),
        "missing or reordered",
    )
    votes = {key: {} for key in cases}
    for item in records:
        t = item["test"]
        alphabet = router.TOOLS if t == "action" else ALPHABET
        require(
            len(item["letter"]) == 1
            and item["letter"] in alphabet
            and 0 <= item["prob"] <= 1,
            "invalid prediction",
        )
        votes[item["id"]][t] = item
    rows = []
    with tempfile.TemporaryDirectory(dir=HERE) as directory:
        indices = {code: synthetic_index(Path(directory), code) for code in CARDS}
        for key, case in cases.items():
            pred = votes[key]
            record = replay(indices[case["card"]], case, pred["action"])
            nums, match = check_number(case)
            row = {
                "id": key,
                "pair": case["pair"],
                "lang": case["lang"],
                "family": case["family"],
                "positive": case["positive"],
                "engine": record,
                "numbers": nums,
                "numeric": match,
                "decisions": decisions(case, pred, record["sourced"]),
            }
            rows.append(row)
    summary, proceed = summaries(rows)
    cold = [x["ms"] for x in records if x["cold"]]
    warm_actions = [x["ms"] for x in records if not x["cold"] and x["test"] == "action"]
    warm_slots = [
        round(sum(pred[t]["ms"] for t in TESTS), 2)
        for pred in votes.values()
        if not any(pred[t]["cold"] for t in TESTS)
    ]
    monitor = [x for x in data if "swapout_total" in x]
    return {
        "lock_sha256": digest(HERE / "freeze.json"),
        "trace_sha256": digest(trace),
        "runs": runs,
        "last": records[-1]["time"],
        "n": len(records),
        "nice": list(dict.fromkeys(x["nice"] for x in records)),
        "warm_action": timings(warm_actions),
        "warm_three": timings(warm_slots),
        "cold_ms": cold,
        "min_free_percent": min(x["free_percent"] for x in monitor),
        "swapout_bytes_system": sum(x["delta_bytes"] for x in monitor),
        "pauses": sum(x["event"] == "pause" for x in monitor),
        "replay_calls": sum(x["engine"]["routed"] for x in rows),
        "criteria_met": proceed,
        "metrics": summary,
        "cases": rows,
    }


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    for name in ("freeze", "run", "repeat", "check"):
        group.add_argument("--" + name, action="store_true")
    parser.add_argument("--with-model-hashes", action="store_true")
    args = parser.parse_args()
    cases = corpus()
    if args.freeze:
        dump(HERE / "freeze.json", dict(created=stamp(), **hashes()))
        print(digest(HERE / "freeze.json"))
        return
    frozen = read("freeze.json")
    require(
        {s: digest(HERE / s) for s in FIXTURES} == frozen["local"], "fixtures changed"
    )
    require({s: digest(ROOT / s) for s in SOURCE} == frozen["source"], "source changed")
    require(router.config() == frozen["baseline"], "baseline changed")
    if args.with_model_hashes or not args.check:
        require(hashes()["inference"] == frozen["inference"], "different runtime")
    directory = HERE if not args.repeat else HERE / ("repeat-" + str(time.time_ns()))
    directory.mkdir(exist_ok=True)
    if args.check:
        result = analyze(HERE / "trace.jsonl", cases)
        require(result == read("results.json"), "metrics differ")
    else:
        require(not (directory / "results.json").exists(), "run already completed")
        trace = measure(directory, cases)
        result = analyze(trace, cases)
        dump(directory / "results.json", result)
    print(json.dumps(result["metrics"]["both"], indent=2))
    print("criteria_met", result["criteria_met"])


if __name__ == "__main__":
    main()
