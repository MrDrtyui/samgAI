"""Aggregate complete, hash-bound recognition trials. Never export recordings or text."""
from collections import Counter
import json
import math
from pathlib import Path
from statistics import median
from score import ROOT, BASE, LANGS, check, select, sha, write

HERE = Path(__file__).resolve().parent
EXPECTED_PLAN = "e588ef6fd3f3edef151625ca4ed470966e9d50a3af43955b2219efc78ae6838f"


def read(path):
    return json.loads(path.read_bytes())


def metrics(data, plan, arch, lang, decoder):
    directory = BASE / lang
    trial = directory / (decoder + ".json")
    result = read(trial)
    binding = result["binding"]
    locked = directory / "audio.json"
    audio = read(locked)
    check(binding["selection"] == EXPECTED_PLAN, "plan")
    check(binding["engine"] == decoder and binding["lang"] == lang, "type")
    check(binding["normalization"] == sha(ROOT / "engine.py"), "normalization")
    check(binding["models"] == arch["manifest_sha256"], "manifest")
    check(binding["source"] == sha(ROOT / "speech.py"), "speech path")
    check(binding["scorer"] == sha(HERE / "score.py"), "scorer")
    check(binding["recordings"] == sha(locked), "recordings")
    if decoder == "vosk-large":
        check(binding["worker"] == sha(ROOT / "voice_worker.py") and binding["external"], "large")
    else:
        check(binding["worker"] == arch["runtime_sha256"], "installed worker")
    rows = result["rows"]
    check(len(rows) == result["n"] == 48, "coverage")
    aggregate = Counter()
    for row, pair in zip(rows, plan["pairs"], strict=True):
        file = pair[lang]
        check(row["id"] == pair["id"] and row["digits"] == int(pair["digits"]), "id")
        check(row["sha256"] == audio["wav"][file] == sha(directory / file), "wav")
        check(row["frames"] == int(data[lang][pair["id"]][5]), "length")
        check(row["asr_s"] > 0 and row["words"] > 0, "row")
        aggregate.update({k:v for k,v in row.items() if type(v)==int})
    check(dict(aggregate) == result["total"] and aggregate["digits"] == 18, "counts")
    warm = sorted(x["asr_s"] for x in rows[1:])
    summary = dict(aggregate, n=len(rows), wer=aggregate["edits"]/aggregate["words"],
                   audio_s=aggregate["frames"]/16000, first_s=rows[0]["asr_s"],
                   warm_n=len(warm), median_s=median(warm), p95_s=warm[math.ceil(0.95*len(warm))-1],
                   rtf=sum(x["asr_s"] for x in rows)*16000/aggregate["frames"],
                   archive_audio_sha256=audio["source_sha256"], metrics_sha256=sha(trial))
    for src in (locked, trial):
        dst = HERE / lang / src.name
        dst.parent.mkdir(exist_ok=True)
        dst.write_bytes(src.read_bytes())
    return summary


def main():
    data, plan = select()
    selection = BASE / "selection.json"
    check(sha(selection) == EXPECTED_PLAN, "unexpected selection")
    mac = "Samgai-macOS-arm64.zip"
    arch = read(ROOT / "evidence/archives.json")[mac]
    check(arch["sha256"] == sha(ROOT / "dist/release" / mac), mac)
    (HERE / "selection.json").write_bytes(selection.read_bytes())
    result = dict(dataset=plan["dataset"], split="dev", selection=EXPECTED_PLAN,
                  authors="Conneau et al., 2022", license="CC-BY-4.0",
                  url="https://huggingface.co/datasets/google/fleurs",
                  origin="human_read_speech", purpose="ASR only", archive_sha256=arch["sha256"],
                  labels=plan["labels"], installed=["vosk", "faster-whisper-small"],
                  external=["vosk-large"], results={})
    for lang in LANGS:
        models=result["installed"] + (result["external"] if lang=="kk" else [])
        result["results"][lang]={}
        for decoder in models:
            m = metrics(data, plan, arch, lang, decoder)
            result["results"][lang][decoder] = m
            print(lang, decoder, m["edits"], m["words"], round(100*m["wer"],2),
                  m["exact"], m["digit_match"], m["empty"], m["splits"], m["median_s"], m["p95_s"])
    write(ROOT / "evidence/fleurs-026.json", result)


if __name__=="__main__":
    main()
