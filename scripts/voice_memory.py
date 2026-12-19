"""Same-process RSS comparison in isolated Python launches of Samgai's Vosk worker implementation."""

import hashlib
import json
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from speech import load_wav
from voice_worker import LocalModels


def measure(engine):
    import resource

    def peak():
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (
            1 if sys.platform == "darwin" else 1024
        )

    paths = [ROOT / "evidence/asr-inputs" / f"kk-3-{i}.wav" for i in range(10)]
    signals = [load_wav(p) for p in paths]
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        assets = root / "models"
        assets.mkdir()
        for part in ["runner", "vosk-ru", "vosk-kk"]:
            (assets / part).symlink_to(ROOT / "models" / part, target_is_directory=True)
        (assets / "vosk-large-kk").symlink_to(
            ROOT / "build/audio/experimental/vosk-large-kk", target_is_directory=True
        )
        models = LocalModels(root)
        rows = []
        baseline = peak()
        for path, pcm in zip(paths, signals):
            t = time.perf_counter()
            result = models.transcribe(pcm, "kk", engine, "")
            rows.append(
                dict(
                    wav=path.name,
                    seconds=time.perf_counter() - t,
                    sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    text=result["text"],
                    peak_bytes=peak(),
                )
            )
        return dict(
            first_s=rows[0]["seconds"],
            median_s=statistics.median(r["seconds"] for r in rows[1:]),
            baseline_bytes=baseline,
            rss_peak_bytes=peak(),
            results=rows,
        )


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(json.dumps(measure(sys.argv[1]), ensure_ascii=False))
    else:
        report = dict(
            corpus="synthetic",
            locale="kk",
            speaker=3,
            platform=sys.platform,
            results={},
        )
        for engine in ("vosk", "vosk-large"):
            row = json.loads(
                subprocess.check_output([sys.executable, __file__, engine], timeout=240)
            )
            report["results"][engine] = row
            print(
                engine,
                row["first_s"],
                row["median_s"],
                row["rss_peak_bytes"],
                flush=True,
            )
        (ROOT / "evidence/vosk-memory.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), "utf8"
        )
