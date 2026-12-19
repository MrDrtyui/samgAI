"""Pair independent transcriptions of identical output WAV. Never update primary results."""
from pathlib import Path
from collections import Counter
import hashlib
import json
import sys

HOME = Path(__file__).resolve().parents[2]
LOG, B = HOME / "evidence", HOME / "build"


def sha(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def read(file):
    return json.loads(file.read_bytes())


def run(v, codes):
    assert v in ("027","028") and len(codes) == 21
    tiny, small = B / "reverse-final.json", LOG / f"reverse-small-{v}.json"
    final = B / "final.json"
    archive = read(LOG/"archives.json")["Samgai-macOS-arm64.zip"]
    assert read(final)["files"]["installed/engine"] == archive["runtime_sha256"]
    results = dict(version="0.2."+v[-1], archive=archive["sha256"], prompts=sha(final),
                   selected=sorted(codes), tiny=sha(tiny), small=sha(small), languages={})
    sources = [read(tiny),read(small)]
    for src in sources:
        assert src["complete"] and src["file_hashes_verified"]
        assert src["protocol_sha256"] == results["prompts"]
    for lang in ("ru","kk"):
        pairs = Counter()
        subjects = {}
        for row in read(final)["results"][lang]:
            if row["id"] not in codes:
                continue
            for n,step in enumerate(row["steps"],1):
                key = row["id"] + "-" + str(n)
                subjects[key] = step["output_sha256"]
        assert subjects.keys() == sources[1]["results"][lang].keys()
        for key, digest in subjects.items():
            wave = B / "final.audio" / lang / (key+".wav")
            assert sha(wave)==digest
            a,b = [src["results"][lang][key] for src in sources]
            assert a["sha256"]==b["sha256"]==digest
            assert a["reverse_engine"]=="whisper.cpp" and b["reverse_engine"]=="faster-whisper-small"
            assert all("reverse_text" in item for item in (a,b))
            pairs["n"]+=1
            for label in ("number","surname","fact"):
                for engine, result in (("tiny",a),("small",b)):
                    pairs[engine+"_"+label+"_error"] += label in result["errors"]
            pair = ("both" if b["status"]=="PASS" else "tiny_only") if a["status"]=="PASS" else (
                "small_only" if b["status"]=="PASS" else "neither")
            pairs[pair]+=1
        results["languages"][lang]=dict(pairs)
    out=LOG/f"reverse-size-{v}.json"
    out.write_text(json.dumps(results,indent=2)+'\n')
    print(results["languages"])


if __name__=="__main__":
    run(sys.argv[1], set(sys.argv[2].split(",")))
