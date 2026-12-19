"""Local FLEURS replay. Only IDs, measurements and hashes leave memory."""
import argparse
from collections import Counter
from contextlib import contextmanager
import hashlib
from importlib import metadata, util
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from time import perf_counter
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
# The staging directory can validate metadata before integration.
if ROOT.name == "fleurs-028" and ROOT.parent.name == "build":
    ROOT = ROOT.parents[1]
sys.path.insert(0, str(ROOT))
STATE = ROOT / "build/fleurs-028"
AUDIO = ROOT / "build/fleurs-026"
OLD = ROOT / "experiments/fleurs-026"
ARCHIVE = "Samgai-macOS-arm64.zip"
APP = ROOT / "build/Проверка 0.2.8 macOS/Новый пользователь/Samgai.app/Contents/Resources"
VERSION = "0.2.8"
ENGINE = "giga-vosk"
LANGS = ("ru", "kk")
ROUTES = {ENGINE, "MFCC-DTW", *(ENGINE + "/" + k for k in ("ctc", "vosk", "conflict", "agreement"))}
BASELINE_SHA = "465fbbf43a9b9d25010c8f335340f5f59dcfc5bf35e4c6464f5878417d5663b5"
FIELDS = {
    "id", "sha256", "asr_s", "frames", "splits", "words", "edits", "exact", "empty",
    "uncertain", "digits", "digit_match", "digit_mismatch_nonempty", "wrong_language",
}


def check(ok, label):
    if not ok:
        raise ValueError(label)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def digest(obj):
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write((json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode())
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    temp.replace(path)


@contextmanager
def exclusive():
    import fcntl

    STATE.mkdir(exist_ok=True, parents=True)
    with (STATE / ".trial.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


check(sha(HERE / "baseline-026.json") == BASELINE_SHA, "historical metadata")
BASELINE = read(HERE / "baseline-026.json")
for key in ("experiments/fleurs-026/score.py", "scripts/case_metrics.py"):
    check(sha(ROOT / key) == BASELINE["scripts"][key], "changed metric or segmentation")
spec = util.spec_from_file_location("fleurs026", OLD / "score.py")
legacy = util.module_from_spec(spec)
spec.loader.exec_module(legacy)


def old_file(rel, expected):
    # Prefer the immutable exported record, then the original development run.
    for folder in (HERE / "historical", OLD, AUDIO):
        path = folder / rel
        if path.is_file() and not path.is_symlink() and sha(path) == expected:
            return path
    raise ValueError(f"missing or changed 0.2.6 record {rel}")


def inputs():
    check(sha(AUDIO / "selection.json") == BASELINE["selection"], "selection")
    data, plan = legacy.select()
    check(len(plan["pairs"]) == 48 and sum(p["digits"] for p in plan["pairs"]) == 18, "coverage")
    corpora = {}
    for lang in LANGS:
        audio = read(old_file(lang + "/audio.json", BASELINE["audio"][lang]))
        check(set(audio["wav"]) == {pair[lang] for pair in plan["pairs"]}, "audio inventory")
        entries = []
        for pair in plan["pairs"]:
            path = AUDIO / lang / pair[lang]
            h = audio["wav"][path.name]
            check(not path.is_symlink() and sha(path) == h, "changed WAV")
            label = data[lang][pair["id"]]
            ref = legacy.normalize(label[3], lang)
            entries.append((pair, path, h, int(label[5]), ref))
        check(digest([item[-1] for item in entries]) == BASELINE["reference_sha256"][lang],
              "reference normalization changed")
        corpora[lang] = (audio["source_sha256"], entries)
    return corpora


def totals(rows):
    counts = Counter()
    for row in rows:
        counts.update({key: value for key, value in row.items() if type(value) is int})
    return dict(counts)


def validate(doc, binding, entries, *, historical=False, complete=True):
    check(doc["binding"] == binding, "archive, source, model or corpus changed")
    rows = doc["rows"]
    check(len(rows) == doc["n"] <= 48 and (len(rows) == 48 or not complete), "coverage")
    check(totals(rows) == doc["total"], "row totals")
    if not historical:
        check(doc["seal"] == digest([binding, rows]), "damaged checkpoint")
    for row, (pair, path, h, frames, ref) in zip(rows, entries):
        check(set(row) == (FIELDS if historical else FIELDS | {"routes"}), "row schema")
        check(row["id"] == pair["id"] and row["sha256"] == h, "record order")
        check(row["frames"] == frames and row["splits"] == int(frames > 480000), "length")
        check(row["words"] == len(ref.split()) > 0 and row["digits"] == int(pair["digits"]), "reference")
        check(row["asr_s"] > 0 and math.isfinite(row["asr_s"]), "timing")
        check(all(type(row[k]) is int and row[k] >= 0 for k in FIELDS - {"sha256", "asr_s", "id"}), "counts")
        check(all(row[k] <= 1 for k in FIELDS - {"sha256", "asr_s", "id", "frames", "words", "edits"}), "flags")
        check(row["digit_match"] + row["digit_mismatch_nonempty"] <= row["digits"], "digits")
        check(bool(row["exact"]) == (row["edits"] == 0), "word errors")
        check(not row["empty"] or row["edits"] == row["words"], "empty response")
        if not historical:
            check(len(row["routes"]) == 1 + row["splits"] and set(row["routes"]) <= ROUTES, "worker IDs")
    return rows


def historical(lang, engine, entries):
    rel = f"{lang}/{engine}.json"
    path = old_file(rel, BASELINE["trials"][rel])
    archive = BASELINE["archive"]
    code = BASELINE["scripts"]
    binding = dict(
        selection=BASELINE["selection"], recordings=BASELINE["audio"][lang],
        engine=engine, lang=lang, models=archive["manifest_sha256"], worker=archive["runtime_sha256"],
        scorer=code["experiments/fleurs-026/score.py"], source=code["speech.py"], normalization=code["engine.py"],
    )
    if engine == "vosk-large":
        check(lang == "kk", "large model language")
        binding.update(worker=code["voice_worker.py"], external=BASELINE["external"]["files"])
    return validate(read(path), binding, entries, historical=True)


def metadata_only():
    corpora = inputs()
    for rel in BASELINE["trials"]:
        lang, name = rel.split("/")
        rows = historical(lang, Path(name).stem, corpora[lang][1])
        print("0.2.6", lang, name, len(rows), "verified", totals(rows)["digits"], "numeric")
    return corpora


def installed(root):
    from models import GIGA_SHA256, verify

    archive = read(ROOT / "evidence/archives.json")[ARCHIVE]
    path = ROOT / "dist/release" / ARCHIVE
    check(archive["sha256"] != BASELINE["archive"]["sha256"] and sha(path) == archive["sha256"], "new ZIP")
    with zipfile.ZipFile(path) as z:
        for rel, key in (("Samgai", "runtime_sha256"), ("models/manifest.json", "manifest_sha256")):
            with z.open("Samgai.app/Contents/Resources/" + rel) as src:
                h = hashlib.file_digest(src, "sha256").hexdigest()
            check(h == archive[key] == sha(root / rel), "installed " + rel)
    manifest = read(root / "models/manifest.json")["files"]
    check(manifest["pronunciation.json"]["revision"] == VERSION, "expected 0.2.8")
    check(all(manifest["giga/" + k]["sha256"] == v for k, v in GIGA_SHA256.items()), "GigaAM files")
    verify(root / "models", {"giga", "runner", "vosk-kk", "vosk-ru", "activation"})
    assets = {k: m["sha256"] for k, m in manifest.items() if k.startswith(
        ("giga/", "vosk-ru/", "vosk-kk/", "runner/vosk/", "activation/"))}
    for k, entry in BASELINE["asr_files"].items():
        check(assets[k] == entry["sha256"], "different Vosk weight or runtime")
    return dict(version=VERSION, archive_sha256=archive["sha256"], worker=archive["runtime_sha256"],
                models=archive["manifest_sha256"], assets=assets, giga_revision=manifest["giga/model.int8.onnx"]["revision"])


def identity(installed_app, lang):
    sources = {name: sha(ROOT / name) for name in (
        "engine.py", "speech.py", "voice_worker.py", "voice_vosk.py", "giga.py", "voice_text.py",
        "models.py", "scripts/case_metrics.py", "experiments/fleurs-026/score.py")}
    return dict(**installed_app, lang=lang, engine=ENGINE, hints="", selection=BASELINE["selection"],
                recordings=BASELINE["audio"][lang], labels=legacy.EXPECTED[lang],
                baseline_sha256=BASELINE_SHA, scorer=sha(HERE / "score.py"), source=sources,
                python=sys.version.split()[0], packages={k: metadata.version(k) for k in ("av", "numpy")})


def measure(voice, lang, entry):
    pair, path, h, frames, ref = entry
    check(sha(path) == h, "WAV changed before decoding")
    x = legacy.pcm(path, frames)
    start = perf_counter()
    parts = legacy.pieces(x)
    got = [voice.transcribe(part, lang=lang, engine=ENGINE, hints="") for part in parts]
    duration = round(perf_counter() - start, 4)
    heard = legacy.normalize(" ".join(rec.text for rec in got), lang)
    expect = re.findall(r"\d+", ref)
    actual = re.findall(r"\d+", heard)
    return dict(
        id=pair["id"], sha256=h, asr_s=duration, frames=frames, splits=len(parts)-1,
        words=len(ref.split()), edits=legacy.word_distance(ref.split(), heard.split()),
        exact=int(ref == heard), empty=int(not heard), uncertain=int(any(rec.uncertain_number for rec in got)),
        digits=int(pair["digits"]), digit_match=int(pair["digits"] and expect == actual),
        digit_mismatch_nonempty=int(pair["digits"] and bool(actual) and expect != actual),
        wrong_language=int(any(rec.lang != lang for rec in got)), routes=[rec.engine for rec in got],
    )


def evaluate(root, lang, entries, resume):
    from speech import Voice

    binding = identity(installed(root), lang)
    target = STATE / lang / (ENGINE + ".json")
    rows = []
    if target.exists():
        check(resume and not target.is_symlink(), "choose --resume or archive previous outputs")
        rows = validate(read(target), binding, entries, complete=False)
    if len(rows) == 48:
        print(lang, "complete and verified")
        return
    voice = Voice(root)
    voice.allowed = True

    def worker():
        return subprocess.Popen([root / "Samgai", "--voice-worker"], cwd=root, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    voice._process._spawn = worker
    try:
        for entry in entries[len(rows):]:
            rows.append(measure(voice, lang, entry))
            doc = dict(binding=binding, rows=rows, n=len(rows), total=totals(rows), seal=digest([binding, rows]))
            validate(doc, binding, entries, complete=False)
            write(target, doc)
            print(lang, ENGINE, len(rows), "of 48", flush=True)
    finally:
        voice.close()


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--metadata", action="store_true")
    mode.add_argument("--engine", choices=(ENGINE,))
    parser.add_argument("--lang", choices=LANGS)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--root", type=Path, default=APP)
    args = parser.parse_args()
    if args.metadata:
        metadata_only()
        return
    if not args.lang:
        parser.error("specify --lang")
    with exclusive():
        corpora = metadata_only()
        evaluate(args.root.resolve(), args.lang, corpora[args.lang][1], args.resume)


if __name__ == "__main__":
    main()
