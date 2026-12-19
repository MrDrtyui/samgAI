"""Offline, single-process ASR comparisons on frozen synthetic release 0.2 inputs."""

import argparse
from collections import defaultdict
import ctypes
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import sys
import time
import wave

for var in (
    "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
    "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS",
):
    os.environ[var] = "1"
os.environ.update(
    HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", TRANSFORMERS_OFFLINE="1"
)


def offline(event, args):
    if event in ("socket.connect", "socket.sendto", "socket.bind", "socket.getaddrinfo"):
        raise PermissionError("offline")


sys.addaudithook(offline)
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evidence/baseline-02"
OUT = ROOT / "build/asr-investigation"
LARGE = ROOT / "build/audio/experimental/vosk-large-kk"
os.environ["HF_HOME"] = str(OUT / "cache/hf")
os.environ["XDG_CACHE_HOME"] = str(OUT / "cache")
sys.path.insert(0, str(ROOT))
import numpy as np
from speech import Voice, load_wav
from voice_worker import LocalModels, recognition, switch
from voice_vosk import Vosk
from engine import normalize
from session import COMMANDS, SWITCH

GROUPS = ("espeak-kk", "espeak-ru", "piper-kk", "piper-ru")


def inputs(group):
    synth, lang = group.split("-")
    source, folder = {
        "espeak": ("unseen-wav", "external"),
        "piper": ("final", "final-in"),
    }[synth]
    raw = json.loads((DATA / (source + ".json")).read_bytes())
    for case in raw["results"][lang]:
        selected = lang
        for i, step in enumerate(case["steps"], 1):
            file = DATA / folder / lang / (case["id"] + "-" + str(i) + ".wav")
            sha = hashlib.sha256(file.read_bytes()).hexdigest()
            if sha != step["input_sha256"]:
                raise ValueError("changed audio " + file.name)
            yield file, selected, sha, step
            selected = step["lang"] or lang


def samples(file, mode):
    if mode == "original":
        return load_wav(file)
    with wave.open(str(file), "rb") as w:
        assert w.getsampwidth() == 2 and w.getnchannels() == 1
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype("float32") / 32768
        sr = w.getframerate()
    ratio = sr / 16000 * {"slow": 0.9, "fast": 1.1}[mode]
    pos = np.arange(round(len(x) / ratio)) * ratio
    return np.interp(pos, np.arange(len(x)), x).astype("float32")


class InMemory:
    """Same worker handler and control detection, without spawning a process."""

    def __init__(self, engine):
        self.local = LocalModels(ROOT)
        self.engine = engine
        if engine == "graph":
            # No copying or editing the original weights. Exclude the optional 1.44 GB
            # G.carpa and its auxiliary G.fst from the lookup path to limit resident RAM.
            bundle = OUT / "graph-only"
            bundle.mkdir(exist_ok=True)
            for key in ("am", "ivector", "conf", "graph"):
                link = bundle / key
                if not link.is_symlink():
                    link.symlink_to(LARGE / key, target_is_directory=True)
                assert link.resolve() == (LARGE / key).resolve()
            assert not (bundle / "rescore").exists()
            vosk = self.local.vosk = Vosk(ROOT / "models")
            model = vosk.lib.vosk_model_new(os.fsencode(bundle))
            if not model:
                raise RuntimeError("large kk")
            vosk.models["kk"] = model
            if peak_mb() > 1100:
                raise MemoryError("insufficient RSS margin")
        if engine == "single":
            self.local.vosk = Vosk(ROOT / "models")

    def request(self, packet, cancel, data, timeout):
        lang, pcm = packet["lang"], np.frombuffer(data, dtype="<f4")
        if self.engine == "single":
            # Isolate the acoustic effect of resampling on the selected language.
            vosk = self.local.vosk
            result = recognition(lang, *vosk.decode(pcm, lang), "vosk")
            if lang == "ru" and not switch(result["text"]):
                result["text"] = vosk.recover_control(pcm, result["text"])
            return result, b""
        return self.local.handle(packet, data)


class Archived:
    """Feed old worker results through the current post-ASR controls on the same PCM."""

    def request(self, packet, cancel, data, timeout):
        return dict(text=self.old["transcript"], lang=self.old["asr_lang"],
                    engine=self.old["asr"], confidence=self.old["confidence"],
                    uncertain_number=self.old["uncertain_number"]), b""


def peak_mb():
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(value / (1024**2 if sys.platform == "darwin" else 1024), 1)


def run(args):
    OUT.mkdir(exist_ok=True)
    if sys.platform == "darwin":
        qos = 0x11 if args.utility else 0x09
        print("qos", qos, ctypes.CDLL(None).pthread_set_qos_class_self_np(qos, 0))
    voice = Voice(ROOT)
    voice.allowed = True
    start = time.perf_counter()
    voice._process = Archived() if args.engine == "replay" else InMemory(args.engine)
    print("init", args.engine, round(time.perf_counter()-start, 2), peak_mb(), flush=True)
    for mode in args.modes:
        for group in args.groups:
            output = OUT / f"{group}.{args.engine}.{mode}.jsonl"
            if output.exists() and not args.replace:
                print("skip", output.name)
                continue
            temp = output.with_suffix(".partial")
            saved = []
            if temp.exists() and args.resume:
                saved = [json.loads(line) for line in temp.read_bytes().splitlines()]
                print("resume", output.name, len(saved))
            with temp.open("a" if saved else "w", encoding="utf8") as stream:
                for i, (file, selected, sha, step) in enumerate(inputs(group), 1):
                    if i <= len(saved):
                        previous = saved[i - 1]
                        assert previous["sha"] == sha and previous["selected"] == selected
                        assert previous["key"] == file.stem
                        continue
                    pcm = samples(file, mode)
                    if args.engine == "replay":
                        assert mode == "original"
                        voice._process.old = step
                    begin = time.perf_counter()
                    hit = voice.transcribe(pcm, selected)
                    row = dict(
                        key=file.stem, sha=sha, selected=selected,
                        ms=round((time.perf_counter() - begin) * 1000, 1),
                        mib=peak_mb(), **asdict(hit),
                    )
                    print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)
                    if i == 1 or i % 10 == 0:
                        print(output.name, i, round(time.perf_counter()-start, 2), peak_mb(), flush=True)
                    if row["mib"] > 1450:
                        raise MemoryError("RSS cap")
            temp.replace(output)
            print("done", output.name, round(time.perf_counter()-start, 2), peak_mb(), flush=True)


def distance(ref, hyp):
    prev = list(range(len(hyp) + 1))
    for i, a in enumerate(ref, 1):
        cur = [i]
        for j, b in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + int(a != b)))
        prev = cur
    return prev[-1]


def controls(phrase):
    for rules in (SWITCH, COMMANDS):
        for name, pattern in rules.items():
            if re.fullmatch(pattern, phrase):
                return name
    return ""


def numbers(phrase):
    return re.findall(r"\d+(?:-\d+)*", phrase)


def combine(a, b, strict):
    """Do not change commands, numbers, refusals, selected languages or one-word inputs."""
    x, y = normalize(a["text"]), normalize(b["text"])
    if (a["lang"] != b["lang"] or min(len(x.split()), len(y.split())) < 2
            or controls(x) or controls(y) or numbers(x) != numbers(y)
            or a["uncertain_number"] or b["uncertain_number"]):
        return a
    if strict and (b["confidence"] < 0.65 or b["confidence"] <= a["confidence"]):
        return a
    return b


def corroborate(a, b):
    """Ask to repeat an existing number when two decoders disagree about it."""
    x, y = normalize(a["text"]), normalize(b["text"])
    if (a["lang"] == b["lang"] and not controls(x)
            and numbers(x) and numbers(x) != numbers(y)):
        return dict(a, text="", uncertain_number=True)
    return a


def medoid(*candidates):
    """Choose a complete observed transcript nearest to the other two. Prefer 1x ties."""
    tokens = [normalize(c["text"]).split() for c in candidates]
    loss = [sum(distance(x, y) for y in tokens) for x in tokens]
    return candidates[loss.index(min(loss))]


def check(reference, row):
    ref, hyp = normalize(reference), normalize(row["text"])
    refchars, chars = ref.replace(" ", ""), hyp.replace(" ", "")
    num, got = numbers(ref), numbers(hyp)
    cmd, actual = controls(ref), controls(hyp)
    return {
        "edits": distance(ref.split(), hyp.split()), "words": len(ref.split()),
        "char_edits": distance(refchars, chars), "characters": len(refchars),
        "exact": int(ref == hyp), "empty": int(not hyp),
        "numbers": int(bool(num)), "num_ok": int(bool(num) and num == got),
        "invented_num": int(bool(got) and num != got),
        "controls": int(bool(cmd)), "control_ok": int(bool(cmd) and cmd == actual),
        "wrong_control": int(bool(actual) and actual != cmd),
    }


def compare(items, old, current):
    total = defaultdict(int)
    diffs = []
    cases = defaultdict(lambda: [0, 0])
    for ((file, selected, sha, step), a, b) in zip(items, old, current, strict=True):
        assert a["sha"] == b["sha"] == sha and selected == a["selected"] == b["selected"]
        ref = step["input"]
        before, after = check(ref, a), check(ref, b)
        delta = after["edits"] - before["edits"]
        case = cases[file.stem.split("-")[0]]
        case[0] += delta
        case[1] += after["words"]
        for key, value in after.items():
            total[key] += value
        total["better"] += delta < 0
        total["worse"] += delta > 0
        total["lost_exact"] += before["exact"] and not after["exact"]
        total["lost_number"] += before["num_ok"] and not after["num_ok"]
        total["lost_control"] += before["control_ok"] and not after["control_ok"]
        if normalize(a["text"]) != normalize(b["text"]):
            diffs.append(dict(key=file.stem, ref=ref, old=a["text"], new=b["text"],
                              old_conf=a["confidence"], new_conf=b["confidence"],
                              delta=delta, before=before, after=after))
    # Paired resampling of entire cases (follow-up utterances are correlated).
    rng = np.random.default_rng(924)
    indices = rng.integers(0, len(cases), size=(4000, len(cases)))
    sample = np.asarray(list(cases.values()))[indices].sum(axis=1)
    pct = np.percentile(100 * sample[:, 0] / sample[:, 1], [2.5, 97.5])
    return dict(n=len(items), **total, changed=len(diffs), cases=len(cases),
                wer=round(100 * total["edits"] / total["words"], 2),
                cer=round(100 * total["char_edits"] / total["characters"], 2),
                paired_ci_pp=pct.round(2).tolist()), diffs


def summarize(groups):
    table = {}
    for group in groups:
        items = list(inputs(group))
        archived = [
            dict(sha=sha, text=step["transcript"], confidence=step["confidence"],
                 selected=sel, lang=step["asr_lang"], uncertain_number=step["uncertain_number"])
            for _, sel, sha, step in items
        ]
        rows = {"archive": archived}
        for path in sorted(OUT.glob(f"{group}.*.jsonl")):
            mode = path.name.split(".", 1)[1].removesuffix(".jsonl")
            rows[mode] = [json.loads(line) for line in path.read_bytes().splitlines()]
        base = next((k for k in ("small.original", "replay.original") if k in rows), "archive")
        old = rows[base]
        rates = ("single.original", "single.slow", "single.fast")
        if all(key in rows for key in rates):
            candidates = list(zip(*(rows[k] for k in rates), strict=True))
            rows["medoid"] = [medoid(*x) for x in candidates]
            rows["topconf"] = [max(x, key=lambda row: row["confidence"]) for x in candidates]
        for name, new in list(rows.items()):
            if name in ("archive", base, "replay.original"):
                continue
            for strict, label in [(False, "guard"), (True, "strict")]:
                rows[name + "." + label] = [
                    combine(a, b, strict) for a, b in zip(old, new, strict=True)
                ]
            rows[name + ".confirm"] = [
                corroborate(a, b) for a, b in zip(old, new, strict=True)
            ]
        report = {"base": base}
        for name, new in rows.items():
            stats, diff = compare(items, old, new)
            if "single.original" in rows and name in (
                "medoid", "topconf", "single.fast", "single.slow"
            ):
                paired, _ = compare(items, rows["single.original"], new)
                stats["vs_single_original_ci_pp"] = paired["paired_ci_pp"]
            if (OUT / f"{group}.{name}.jsonl").is_file():
                stats["peak_rss_mib"] = max(row["mib"] for row in new)
                times = [row["ms"] for row in new]
                stats["total_sec"] = round(sum(times) / 1000, 2)
                stats["median_ms"] = round(float(np.median(times)), 1)
            report[name] = stats
            path = OUT / f"{group}.{name}.diff.json"
            path.write_text(json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf8")
            print(group, name, stats["wer"], stats["exact"], stats["better"],
                  stats["worse"], stats["lost_exact"], stats["paired_ci_pp"])
        table[group] = report
    (OUT / "report.json").write_text(json.dumps(table, indent=2), encoding="utf8")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("engine", choices=[
        "small", "graph", "single", "replay", "score"
    ])
    cli.add_argument("groups", nargs="*", choices=GROUPS)
    cli.add_argument("--modes", nargs="+", default=["original"],
                     choices=["original", "slow", "fast"])
    cli.add_argument("--replace", action="store_true")
    cli.add_argument("--resume", action="store_true")
    cli.add_argument("--utility", action="store_true")
    args = cli.parse_args()
    args.groups = args.groups or GROUPS
    if args.engine == "score":
        summarize(args.groups)
    else:
        run(args)
