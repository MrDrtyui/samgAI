"""Paired Google FLEURS development benchmark. No speech or transcripts in outputs."""
import argparse
from collections import Counter
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tarfile
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", TRANSFORMERS_OFFLINE="1")
from engine import normalize
from scripts.case_metrics import word_distance
from speech import Voice

BASE = ROOT / "build/fleurs-026"
EXPECTED = {
    "kk": "24195834bd3720cbbb4c57cd6e6ce51e8335b15239054995b8f3c31b69f4293c",
    "ru": "25d9dc88a7533fc0f303354a8e6d3c8186c557229c9a0024487090a11226171e",
}
SEED = "samgai-paired-20261216-026"
LANGS = tuple(EXPECTED)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check(value, error):
    if not value:
        raise ValueError(error)


def ordered(value):
    return hashlib.sha256((SEED + ":" + str(value)).encode()).hexdigest()


def write(path, data):
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def select():
    data = {}
    numeric = {}
    for lang in LANGS:
        tsv = BASE / lang / "dev.tsv"
        check(sha(tsv) == EXPECTED[lang], f"{lang} dev.tsv")
        groups = {}
        for line in tsv.read_text().splitlines():
            cols = line.split("\t")
            check(len(cols) == 7 and re.fullmatch(r"\d+\.wav", cols[1]), "TSV")
            groups.setdefault(cols[0], []).append(cols)
        data[lang] = {i: min(rows, key=lambda r: ordered(r[1])) for i, rows in groups.items()}
        numeric[lang] = {i for i,r in data[lang].items() if re.search(r"\d", r[3])}
    paired = data["ru"].keys() & data["kk"].keys()
    numbers = numeric["ru"] & numeric["kk"]
    ordinary = paired - numeric["ru"] - numeric["kk"]
    check(len(numbers) == 18 and len(paired) == 147, "pair mismatch")
    chosen = sorted(numbers | set(sorted(ordinary, key=ordered)[:30]), key=ordered)
    plan = dict(dataset="google/fleurs", split="dev", seed=SEED, labels=EXPECTED,
                paired_available=len(paired), pairs=[
                    dict(id=i, digits=i in numbers, **{lang:data[lang][i][1] for lang in LANGS})
                    for i in chosen])
    lock = BASE / "selection.json"
    if lock.exists():
        check(json.loads(lock.read_bytes()) == plan, "other selection")
    else:
        write(lock, plan)
    return data, plan


def unpack(path, lang, names):
    # Only regular WAV payloads from the frozen list. Never extract tar paths or links.
    files = {}
    def capture(name, content):
        check(name not in files and content[:4] == b"RIFF" and content[8:12] == b"WAVE", name)
        files[name] = content
    if path.is_dir():
        for name in names:
            item = path / name
            check(not item.is_symlink() and 0 < item.stat().st_size < 5000000, name)
            capture(name, item.read_bytes())
    else:
        with tarfile.open(path, mode="r|*") as archive:
            for item in archive:
                name = Path(item.name).name
                if name in names:
                    check(item.isfile() and 0 < item.size < 5000000, name)
                    capture(name, archive.extractfile(item).read())
    check(set(files) == names, f"{lang} matching recordings {len(files)}")
    for name, content in files.items():
        target = BASE / lang / name
        if target.exists():
            check(target.read_bytes() == content, "recording mismatch")
        else:
            target.write_bytes(content)
    return {"source_sha256": sha(path) if path.is_file() else None,
            "wav": {name: sha(BASE/lang/name) for name in sorted(names)}}


def pcm(path, length):
    import av
    import numpy as np
    with av.open(io.BytesIO(path.read_bytes()), format="wav") as stream:
        resample = av.AudioResampler(format="flt", layout="mono", rate=16000)
        frames = []
        for frame in stream.decode(audio=0):
            check(frame.rate == 16000 and len(frame.layout.channels) == 1, "format")
            frames.extend(resample.resample(frame))
        frames.extend(resample.resample(None))
        x = np.concatenate([f.to_ndarray().reshape(-1) for f in frames])
    check(len(x) == length and np.isfinite(x).all() and 0 < len(x) <= 800000, "length")
    return x


def pieces(x):
    """Partition long examples once, at a low-energy boundary. Keep every sample."""
    import numpy as np
    if len(x) <= 480000:
        return [x]
    lo = max(len(x)-480000, len(x)//2-40000)
    hi = min(480000, len(x)//2+40000)
    cuts = range(lo, hi+1, 160)
    cut = min(cuts, key=lambda i: (float(np.mean(x[i-320:i+320]**2)), abs(len(x)-2*i)))
    return [x[:cut], x[cut:]]


def evaluate(lang, decoder, data, plan, large, root):
    import subprocess
    base = BASE/lang
    frozen = json.loads((base/"audio.json").read_bytes())
    result = base / (decoder+".json")
    app = root / "Samgai"
    manifest = root / "models/manifest.json"
    binding = dict(selection=sha(BASE/"selection.json"), recordings=sha(base/"audio.json"),
                   engine=decoder, lang=lang, models=sha(manifest), worker=sha(app),
                   scorer=sha(Path(__file__)), source=sha(ROOT/"speech.py"),
                   normalization=sha(ROOT/"engine.py"))
    if decoder=="vosk-large":
        check(lang=="kk" and large.is_dir(), "full model only for kk")
        binding["external"]={str(f.relative_to(large)):sha(f) for f in sorted(large.rglob("*")) if f.is_file()}
        binding["worker"]=sha(ROOT/"voice_worker.py")
    if result.exists():
        prior=json.loads(result.read_bytes())
        check(prior["binding"] == binding, "changed run")
        rows=prior["rows"]
    else:
        rows=[]
    voice = Voice(root)
    voice.allowed = True
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        if decoder == "vosk-large":
            assets = Path(tmp)/"models"
            assets.mkdir()
            for name in ("vosk-ru","runner"):
                (assets/name).symlink_to(root/"models"/name)
            (assets/"vosk-large-kk").symlink_to(large)
            voice._process.root=Path(tmp)
        else:
            def worker():
                return subprocess.Popen([app, "--voice-worker"], cwd=root, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            voice._process._spawn=worker
        try:
            for index, pair in enumerate(plan["pairs"]):
                path=base/pair[lang]
                digest=sha(path)
                check(frozen["wav"][path.name] == digest, "audio fingerprint")
                if index<len(rows):
                    check(rows[index]["id"] == pair["id"] and rows[index]["sha256"]==digest, "order")
                    continue
                label=data[lang][pair["id"]]
                x=pcm(path, int(label[5]))
                start=perf_counter()
                parts=pieces(x)
                got=[voice.transcribe(part, lang=lang, engine=decoder, hints="") for part in parts]
                elapsed=round(perf_counter()-start,4)
                ref=normalize(label[3],lang)
                heard=normalize(" ".join(rec.text for rec in got),lang)
                expected=re.findall(r"\d+",ref)
                actual=re.findall(r"\d+",heard)
                rows.append(dict(id=pair["id"],sha256=digest,asr_s=elapsed,frames=len(x),splits=len(parts)-1,
                                 words=len(ref.split()),edits=word_distance(ref.split(),heard.split()),
                                 exact=int(ref==heard),empty=int(not heard),
                                 uncertain=int(any(rec.uncertain_number for rec in got)),digits=int(pair["digits"]),
                                 digit_match=int(pair["digits"] and expected==actual),
                                 digit_mismatch_nonempty=int(pair["digits"] and bool(actual) and expected!=actual),
                                 wrong_language=int(any(rec.lang!=lang for rec in got))))
                total = Counter()
                for row in rows:
                    total.update({k:v for k,v in row.items() if type(v)==int})
                write(result,dict(binding=binding,rows=rows,n=len(rows),total=dict(total)))
                if len(rows)%8==0:
                    print(lang,decoder,len(rows),dict(total),flush=True)
        finally:
            voice.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument("--lang",choices=LANGS)
    parser.add_argument("--audio",type=Path)
    parser.add_argument("--engine",choices=["vosk","vosk-large","faster-whisper-small"])
    parser.add_argument("--large",type=Path,default=ROOT/"build/audio/experimental/vosk-large-kk")
    parser.add_argument("--root",type=Path,default=ROOT/"dist/Самғай macOS/Samgai.app/Contents/Resources")
    args=parser.parse_args()
    data,plan=select()
    print("SHA256",sha(BASE/"selection.json"),flush=True)
    if args.audio:
        check(args.lang, "lang")
        names={p[args.lang] for p in plan["pairs"]}
        info=unpack(args.audio,args.lang,names)
        for name in names:
            label=next(r for r in data[args.lang].values() if r[1]==name)
            pcm(BASE/args.lang/name,int(label[5]))
        write(BASE/args.lang/"audio.json",info)
        print("verified",args.lang,len(names))
    if args.engine:
        check(args.lang,"lang")
        evaluate(args.lang,args.engine,data,plan,args.large.resolve(),args.root.resolve())
