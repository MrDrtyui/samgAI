"""Supplementary matched Piper v8 inputs. No modification to eSpeak's gate or manifests."""
from pathlib import Path
import json,sys
from check import ROOT, verify, sha, MANIFEST, PROMPTS
sys.path.insert(0,str(ROOT / "tests"))
import acceptance_reverse as r


def main(v):
    assert v in ("027", "028")
    base = ROOT / "build"
    protocol = base / f"paired-v8-{v}.json"
    path = base / f"reverse-paired-v8-{v}.json"
    comparison = ROOT / f"evidence/paired-v8-{v}.json"
    binding = json.loads(comparison.read_bytes())
    assert binding["hashes"]["piper"] == sha(protocol)
    assert binding["neural_inputs_sha256"] == sha(MANIFEST)
    manifest = json.loads(MANIFEST.read_bytes())
    verify(manifest)
    assert manifest["synthesizer"] == "Piper"
    current = json.loads(protocol.read_bytes())
    digest,cases=r.a.load_cases(fresh_v8=True)
    assert digest == PROMPTS == current["sha256"]
    by_id = {case["id"]:case for case in cases}
    info = {"protocol_sha256": sha(protocol), "comparison_sha256": sha(comparison),
            "manifest_sha256": sha(MANIFEST), "checker_sha256": sha(Path(r.__file__)),
            "driver_sha256": sha(Path(__file__))}
    if path.exists():
        report = json.loads(path.read_bytes())
        assert all(report[key] == value for key, value in info.items())
    else:
        report = dict(**info, results={"ru":{},"kk":{}}, complete=False, file_hashes_verified=False)
    model = r.whisper_cpp()
    voice = r.speech.Voice(ROOT)
    voice.allowed = True
    try:
        for lang, runs in current["results"].items():
            assert len(runs) == len(by_id) == 16
            for run in runs:
                expected=by_id[run["id"]][lang]
                for i, (step,row) in enumerate(zip(expected,run["steps"],strict=True),1):
                    key = run["id"] + "-" + str(i)
                    rel = lang + "/" + key + ".wav"
                    assert step["input"] == row["input"]
                    assert row["input_sha256"] == manifest["files"][rel]["sha256"]
                    wav = protocol.with_suffix(".audio")/rel
                    assert row["output_sha256"] == sha(wav)
                    if key in report["results"][lang]:
                        assert report["results"][lang][key]["sha256"] == sha(wav)
                        continue
                    result=r.reverse(row,step,wav,voice,model)
                    report["results"][lang][key] = dict(sha256=sha(wav), input_engine=row["asr"], **result)
                    r.save(path,report)
            assert len(report["results"][lang]) == 25
        r.audit(report,current,set(by_id),protocol.with_suffix(".audio"))
        assert sha(protocol) == info["protocol_sha256"]
        report.update(complete=True)
        r.save(path,report)
    finally:
        voice.close()
    print(report["summary"])
    return int(any(s["FAIL"] or s["BLOCKED"] for s in report["summary"].values()))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
