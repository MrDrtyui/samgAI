"""Frozen macOS demo latency via installed native dialogue and speech pipes.

Only the first complete Piper buffer is intercepted. No playback or microphone.
The fixed fixture list, including the two warmups, is chosen before measuring.
"""

import argparse
import ctypes
import hashlib
import json
import math
import os
import platform
import plistlib
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
VERSION = "0.2.7"
DEFAULT_APP = ROOT / "build/Проверка 0.2.7 macOS/Новый пользователь/Samgai.app"
ZIP = "Samgai-macOS-arm64.zip"
STAGES = (
    "asr_ms",
    "llm_ms",
    "search_ms",
    "dialogue_ms",
    "tts_first_pcm_ms",
    "pcm_to_first_pcm_ms",
)
LANGS = ("ru", "kk")

PLAN = ("S002", "S003", "S008", "S013", "S023", "S036", "S039", "S084", "S085")
CASES_SHA256 = "b70878084e3ef2340106541080dbb876bebf63acbb971b9a2fb31996c4f4a825"
INPUT_PROTOCOL_SHA256 = (
    "b0649bfed765429b6f2e1437a880af210d53b7d1c1f8769826429dfaffeabfc9"
)
PINNED = {
    "ru/S002-1.wav": "07f68c78b967a9503efef23c458e2b02407b5ef12f13e4becb8b74f2826b5755",
    "ru/S003-1.wav": "ac8f1ecea264a7825e8732a9905aa851f84788a25ad63093d77055fb6eb0be4f",
    "ru/S008-1.wav": "8b7c5d754cfa588a661acdbabdd0091ef73d85abe8b971d58c5e55b7538b61a4",
    "ru/S013-1.wav": "996a0764fde41710e0e03bac8c78995c09f2811300f11c29768ba3e36e750e3c",
    "ru/S023-1.wav": "79355ae9050bd2adc84c1a9d7c9c522c1d6b28edbd75a482855d3504f45cf436",
    "ru/S036-1.wav": "9a9cca88dd687ddd93094dfc82256d19d8157a2dd3fc9959cc752bb5282be89e",
    "ru/S039-1.wav": "dcdff0c4f57a710a82524a542ddb1426cba93830737f9ffbcccd97a3412e65e4",
    "ru/S084-1.wav": "e2fbbf282d6560f2a902008026802450942549c9e198575c6fe4ca56d8cc82e0",
    "ru/S085-1.wav": "7345d71a00b5b36d727744ad565986fed1bc83068f77cdae2b4921c4874b7e67",
    "kk/S002-1.wav": "961c5ae0827f56a6a8cf467ea0320620aff622f01420c2513b770c5d507e0cb1",
    "kk/S003-1.wav": "2926d5af70cfe331f7a3e73cf43d921373df066caba026a9d81e836269e32f6b",
    "kk/S008-1.wav": "d36c179c5ca928d7537596c4c21b1e2c8ee4917e1e03a868364c8b90b7ccd76d",
    "kk/S013-1.wav": "bb1ba83bc4349ea928625b7493fce455a94030a16981c0b5527b73eae3876231",
    "kk/S023-1.wav": "fbb2cd2764eb84d3612a002238df2e9cabe00173262a2f6971812eebf46ab10e",
    "kk/S036-1.wav": "bfa3ec9464e18f7ef918f77a7aa6b53f341f3788deae573a724ab32e119dcc6b",
    "kk/S039-1.wav": "b0928058285675a362d01d7468f91b5db43824e09a6660cae40b563c9876838a",
    "kk/S084-1.wav": "99084e899f5aca776ba4600f42385a4bccddac3878bd54a15f9e62134f0eaf25",
    "kk/S085-1.wav": "a028be711ed24a33435d219a4846b6a073636e2af6fa8b334d1a30a55b978db0",
}
INPUT_VOICES = {
    "pronunciation.json": "62c306bd527b0cb5a7ff8e9cdd5bafc808c81b655da1ea5851b3bac0c84ddbda",
    "models/tts-ru/ru_RU-denis-medium.onnx": "879bc365cb14d1380e3f5ed6044162ccf54c99f6161871569b7f830aec3ce841",
    "models/tts-ru/ru_RU-denis-medium.onnx.json": "5891b94580ae739a8cdc5d17591db6800333f85164d13599aca893883d99b9eb",
    "models/tts-kk/kk_KZ-issai-high.onnx": "4dee767c893e8535da821447d12cb030e3569e11254c14030a1da5d8b2222c16",
    "models/tts-kk/kk_KZ-issai-high.onnx.json": "eb145ac8712b87beda9f0266e95b98cad76acce89d4626cd8b1408234e9842f0",
}


def require(ok, name):
    if not ok:
        raise ValueError(name)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def ms(start, end):
    return round((end - start) / 1_000_000, 3)


def distribution(values):
    samples = sorted(v for v in values if v is not None)
    n = len(samples)
    return {
        "warm_n": n,
        "p50": round(statistics.median(samples), 3) if n else None,
        "p95": samples[math.ceil(0.95 * n) - 1] if n else None,
    }


def summarize(rows):
    require([r["id"] for r in rows] == list(PLAN), "incomplete fixed sample")
    require(
        [r["warmup"] for r in rows] == [True] + [False] * (len(PLAN) - 1),
        "warmup marker",
    )
    warm = rows[1:]
    results = {k: distribution(r[k] for r in warm) for k in STAGES}
    results.update(
        warm_n=len(warm),
        checks_passed_n=sum(not r["errors"] for r in warm),
        retry_n=sum(r["retry"] for r in warm),
        llm_calls=sum(r["llm_calls"] for r in warm),
        checked_response_pcm_ms=distribution(
            r["pcm_to_first_pcm_ms"] for r in warm if not r["errors"]
        ),
    )
    return results


def inputs(path, acceptance, speech):
    digest_cases, all_cases = acceptance.load_cases()
    require(digest_cases == CASES_SHA256, "unexpected demo prompts")
    suite = {c["id"]: c for c in all_cases if c["id"] in PLAN}
    for item in suite.values():
        require(
            item["precondition"] == "demo"
            and item["layer"] == "speech"
            and all(len(item[l]) == 1 and item[l][0]["voice"] == l for l in LANGS),
            "fixture scope",
        )
    require(
        set(suite) == set(PLAN) and len(set(PLAN)) == len(PLAN), "invalid task list"
    )
    # No free-form recording or text is accepted. Bind each question to a
    # previously archived, synthetic audio file before opening any voice pipe.
    candidates = (
        [path]
        if path
        else [
            ROOT / "build" / sub / "final-in"
            for sub in (
                "previous-025",
                "previous-024",
                "previous-026",
                "previous-02",
                ".",
            )
        ]
    )
    for base in candidates:
        marker = base / ".samgai-synthetic"
        if not marker.is_file() or marker.read_text("ascii") != CASES_SHA256:
            continue
        if all(
            (base / key).is_file()
            and not (base / key).is_symlink()
            and not (base / key).parent.is_symlink()
            and sha(base / key) == h
            for key, h in PINNED.items()
        ):
            pcm = {}
            for lang in LANGS:
                for code in PLAN:
                    file = base / lang / f"{code}-1.wav"
                    samples = speech.load_wav(file)
                    require(
                        len(samples) <= 30 * speech.SAMPLE_RATE
                        and speech.speech_like(samples),
                        "invalid synthetic PCM",
                    )
                    require(
                        sha(file) == PINNED[f"{lang}/{code}-1.wav"], "input changed"
                    )
                    pcm[lang, code] = samples
            return pcm, suite
    raise ValueError(
        "Pinned acceptance-v1 synthetic WAV files not found. Supply --inputs with the archived final-in directory."
    )


class RSS:
    """Sample the two native worker subtrees. Never read process names or argv."""

    interval = 0.1

    def __init__(self):
        self.lib = ctypes.CDLL("/usr/lib/libproc.dylib")
        self.roots = []
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.samples = self.peak = self.largest = self.n_at_peak = self.partial = 0

    def track(self, pid):
        with self.lock:
            self.roots.append(pid)

    def sample(self):
        with self.lock:
            pending = self.roots[:]
        seen = set()
        values = []
        incomplete = False
        while pending:
            pid = pending.pop()
            if pid in seen:
                continue
            seen.add(pid)
            # Darwin PROC_PIDTASKINFO = 4, 96-byte structure. First two
            # 64-bit fields are virtual size and resident size in bytes.
            info = (ctypes.c_uint64 * 12)()
            if self.lib.proc_pidinfo(
                pid, 4, 0, ctypes.byref(info), ctypes.sizeof(info)
            ) == ctypes.sizeof(info):
                values.append(info[1])
            else:
                incomplete = True
            children = (ctypes.c_int * 64)()
            n = self.lib.proc_listchildpids(pid, children, ctypes.sizeof(children))
            if n < 0 or n >= len(children):
                incomplete = True
            pending.extend(x for x in children[: max(0, n)] if x > 0)
        if values:
            self.samples += 1
            self.largest = max(self.largest, max(values))
            if sum(values) > self.peak:
                self.peak = sum(values)
                self.n_at_peak = len(values)
        self.partial += int(incomplete)

    def watch(self):
        while not self.stop.is_set():
            self.sample()
            self.stop.wait(self.interval)

    def finish(self):
        self.stop.set()
        self.thread.join(2)
        require(not self.thread.is_alive(), "RSS sampler shutdown")
        self.sample()
        return {
            "sample_interval_ms": int(self.interval * 1000),
            "samples": self.samples,
            "incomplete_samples": self.partial,
            "peak_summed_rss_bytes": self.peak or None,
            "largest_sampled_process_bytes": self.largest or None,
            "processes_at_peak": self.n_at_peak,
        }


def worker_env(home):
    env = {k: v for k, v in os.environ.items() if k in ("LANG", "LC_ALL")}
    env.update(
        PATH="/usr/bin:/bin:/usr/sbin:/sbin",
        HOME=home,
        USERPROFILE=home,
        TMPDIR=home,
        TEMP=home,
        TMP=home,
        SAMGAI_HOME=home,
        SAMGAI_AUDIT="1",
        HF_HOME=home,
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TRANSFORMERS_OFFLINE="1",
        PYINSTALLER_RESET_ENVIRONMENT="1",
    )
    return env


def voice_for(speech, root, home, monitor):
    class Capture(speech.Voice):
        block = None

        def _play(self, samples, sr, cancel, listen=None, spoken=""):
            # Stop before any speaker or device API. This is a completed,
            # non-silent segment delivered by the installed worker.
            instant = time.perf_counter_ns()
            require(
                self.block is None and spoken and sr > 0 and len(samples) > 0,
                "empty first block",
            )
            self.block = (instant, samples, sr)
            cancel.set()

    speech_pipe = Capture(root)
    require(speech_pipe.engine == "giga-vosk", "wrong source speech driver")

    def spawn():
        proc = subprocess.Popen(
            [root / "Samgai", "--voice-worker"],
            cwd=root,
            env=worker_env(home),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        monitor.track(proc.pid)
        return proc

    speech_pipe._process._spawn = spawn
    speech_pipe.allowed = True
    speech_pipe.configure(wake=False, barge=False)
    return speech_pipe


def measure_one(code, lang, pcm, step, acceptance, dialogue, voice):
    # Decode and reset are not part of the request latency. Include the
    # native IPC overhead between ASR, dialogue and first synthesis.
    import numpy as np

    reset_start = time.perf_counter_ns()
    d = dialogue.begin("demo", lang)
    old_rate = d.rate
    voice.block = None
    cancel = threading.Event()
    t0 = time.perf_counter_ns()
    hearing = voice.transcribe(pcm, lang=lang, cancel=cancel)
    t1 = time.perf_counter_ns()
    retry = bool(hearing.uncertain_number or not hearing.text)
    if retry:
        answer = d.retry(hearing.uncertain_number)
    else:
        answer = d.respond(hearing.text)
    t2 = time.perf_counter_ns()
    first = next(line for line in answer.splitlines() if line.strip())
    voice.speak(first, d.rate, cancel, lang=d.lang or lang)
    require(voice.block is not None, "missing TTS block")
    t3, samples, sr = voice.block
    require(
        np.isfinite(samples).all() and float(np.max(np.abs(samples))) >= 0.002,
        "silent PCM",
    )
    i16 = np.rint(samples * 32768).astype("<i2")
    trace = [] if retry else d.trace
    issues = (
        ["asr_uncertain"]
        if retry
        else acceptance.inspect_step(step, d, answer, old_rate)
    )
    # Log only generic error codes, never prompted facts or transcripts.
    errors = sorted({e.partition(":")[0] for e in issues})
    search = None if retry or d.index.ms <= 0 else round(d.index.ms, 3)
    return {
        "id": code,
        "warmup": code == PLAN[0],
        "retry": retry,
        "input_sha256": PINNED[f"{lang}/{code}-1.wav"],
        "input_pcm_f32_sha256": digest(pcm.astype("<f4", copy=False).tobytes()),
        "input_16k_frames": len(pcm),
        "asr_engine": hearing.engine,
        "asr_language": hearing.lang,
        "uncertain_number": hearing.uncertain_number,
        "action": "retry" if retry else d.action,
        "llm_calls": len(trace),
        "tts_engine": voice.tts_engine(d.lang or lang),
        "output_language": d.lang,
        "first_buffer_frames": len(i16),
        "first_buffer_sample_rate": sr,
        "first_buffer_pcm16_sha256": digest(i16.tobytes()),
        "errors": errors,
        "reset_ms": ms(reset_start, t0),
        "asr_ms": ms(t0, t1),
        "llm_ms": round(sum(v["ms"] for v in trace), 3) if trace else None,
        "search_ms": search,
        "dialogue_ms": ms(t1, t2),
        "tts_first_pcm_ms": ms(t2, t3),
        "pcm_to_first_pcm_ms": ms(t0, t3),
    }


def identity(app, acceptance, models):
    base = app / "Contents"
    root = base / "Resources"
    require(
        sys.platform == "darwin" and platform.machine() == "arm64", "macOS arm64 only"
    )
    require(
        plistlib.loads((base / "Info.plist").read_bytes())["CFBundleShortVersionString"]
        == VERSION,
        "macOS version",
    )
    archives = ROOT / "evidence/archives.json"
    archive = json.loads(archives.read_bytes())[ZIP]
    package = ROOT / "dist/release" / ZIP
    runtime = acceptance.installed_runtime(root, "installed")
    require(
        runtime["platform"] == "macos-frozen"
        and runtime["files"]
        == {
            "demo": archive["demo_sha256"],
            "manifest": archive["manifest_sha256"],
            "engine": archive["runtime_sha256"],
        },
        "installed identity",
    )
    manifest = json.loads((root / "models/manifest.json").read_bytes())
    require(
        not manifest.get("missing")
        and manifest["files"]["pronunciation.json"]["revision"] == VERSION,
        "model revision",
    )
    require(
        package.stat().st_size == archive["bytes"]
        and sha(package) == archive["sha256"],
        "macOS archive",
    )
    models.verify(root / "models")
    require(
        sha(root / "pronunciation.json")
        == manifest["files"]["pronunciation.json"]["sha256"],
        "speech dictionary",
    )
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], check=True
    )
    files = {
        name: sha(ROOT / name)
        for name in (
            "acceptance.py",
            "checks.py",
            "engine.py",
            "session.py",
            "materials.py",
            "models.py",
            "speech.py",
            "voice_models.py",
            "voice_text.py",
            "voice_worker.py",
            "voice_activation.py",
            "voice_vosk.py",
        )
    }
    files.update(
        {
            "macos/launcher": sha(base / "MacOS/Samgai"),
            "macos/Info.plist": sha(base / "Info.plist"),
            "macos/archives.json": sha(archives),
            "macos/zip": archive["sha256"],
            "measure.py": sha(Path(__file__)),
        }
    )
    files.update(
        {"models/" + key: val["sha256"] for key, val in manifest["files"].items()}
    )
    files.update({"installed/" + key: val for key, val in runtime["files"].items()})
    return {"installed": runtime, "sha256": files, "zip_bytes": archive["bytes"]}


def execution(root, runtime, pcm, suite, acceptance, speech, workspace):
    monitor = RSS()
    report = {"rows": {lang: [] for lang in LANGS}, "summary": {}}
    t = time.perf_counter_ns()
    dialogue = acceptance.InstalledDialogue(root, runtime)
    report["process_to_pipe_ready_ms"] = ms(t, time.perf_counter_ns())
    try:
        monitor.track(dialogue.process.pid)
        voice = voice_for(speech, root, workspace, monitor)
        monitor.thread.start()
        try:
            for code in PLAN:
                for lang in LANGS:
                    row = measure_one(
                        code,
                        lang,
                        pcm[lang, code],
                        suite[code][lang][0],
                        acceptance,
                        dialogue,
                        voice,
                    )
                    report["rows"][lang].append(row)
                    print(
                        lang,
                        code,
                        "warmup" if row["warmup"] else "timed",
                        row["pcm_to_first_pcm_ms"],
                        "ms",
                        flush=True,
                    )
            for lang in LANGS:
                report["summary"][lang] = summarize(report["rows"][lang])
            report["memory"] = monitor.finish()
        finally:
            monitor.stop.set()
            voice.close()
    finally:
        dialogue.close()
    return report


def environment():
    cpu = subprocess.run(
        ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"],
        capture_output=True,
        check=False,
        text=True,
    )
    return {
        "cpu": cpu.stdout.strip() if not cpu.returncode else None,
        "arch": platform.machine(),
        "physical_ram_bytes": os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"),
        "macos": platform.mac_ver()[0],
        "python": platform.python_version(),
        "load_average": list(os.getloadavg()),
    }


def main():
    import fcntl

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, default=DEFAULT_APP)
    parser.add_argument(
        "--inputs",
        type=Path,
        help="Optional archived acceptance-v1 final-in folder with the pinned files",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--output", type=Path, help="Fresh JSON path for a native offline run"
    )
    mode.add_argument(
        "--check-inputs",
        action="store_true",
        help="Only verify PCM hashes, duration and non-silence. No model workers.",
    )
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    import acceptance
    import speech

    pcm, suite = inputs(args.inputs, acceptance, speech)
    if args.check_inputs:
        print(len(pcm), "pinned synthetic inputs verified. No workers started.")
        return
    import models

    require(
        not args.output.exists() and args.output.parent.is_dir(),
        "Use a new JSON file in an existing directory",
    )
    with Path(__file__).open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        app = args.app.resolve()
        root = app / "Contents/Resources"
        bound = identity(app, acceptance, models)
        report = {
            "schema": 1,
            "version": VERSION,
            "hardware": environment(),
            "identity": bound,
            "fixture": {
                "source": "frozen synthetic Piper acceptance-v1 (demo)",
                "source_protocol_sha256": INPUT_PROTOCOL_SHA256,
                "cases_sha256": CASES_SHA256,
                "questions": list(PLAN),
                "speaker": {"ru": 0, "kk": 0},
                "input_voices_sha256": INPUT_VOICES,
            },
            "scope": {
                "asr": "Host speech.Voice.transcribe and installed Samgai --voice-worker, giga-vosk",
                "dialogue": "InstalledDialogue --demo --probe --dialogue-pipe-v1. Fresh demo context per request, persistent model processes.",
                "tts": "Host pronunciation and segmentation, installed Piper voice worker. First complete non-silent PCM segment, captured before Voice._play. Remaining audio not synthesized.",
                "pcm_to_first_pcm_ms": "Preloaded 16 kHz PCM available to first response PCM available. Includes IPC. Excludes speech endpointing, capture, readiness signal, playback and device latency.",
                "native_stages": "LLM route and index lookup timing from installed dialogue, included in dialogue_ms. Do not add them again.",
                "warm": "One uncounted first request per language, then eight each alternating RU and KK. Both languages share the dialogue worker. Per-case reset times are separate.",
                "scope_of_percentiles": "Median and nearest-rank p95. All timed turns including retries and failures. Missing or skipped stages excluded individually. Checked subset reported separately.",
                "memory": "100 ms samples of summed RSS of the installed dialogue and voice worker subtrees. Shared pages may count twice. Host evaluator excluded.",
                "startup": "Process creation to verified pipe handshake. Does not include first model load. Caches not flushed. Not a GUI cold-start test.",
                "audio_playback": False,
                "microphone": False,
                "network_monitor": False,
                "accelerator": "CPU",
                "user_data": False,
            },
            "started_utc": datetime.now(UTC).isoformat(),
        }
        with tempfile.TemporaryDirectory(prefix="samgai-quiet-") as workspace:
            report.update(
                execution(
                    root, bound["installed"], pcm, suite, acceptance, speech, workspace
                )
            )
        report.update(
            finished_utc=datetime.now(UTC).isoformat(),
            final_load_average=list(os.getloadavg()),
        )
        require(
            acceptance.installed_runtime(root, "installed") == bound["installed"],
            "installed files changed",
        )
        with args.output.open("x", encoding="utf8") as out:
            json.dump(report, out, ensure_ascii=False, indent=2, allow_nan=False)
            out.write("\n")
        print(
            "Complete",
            sha(args.output),
            json.dumps(report["summary"], ensure_ascii=False),
        )


if __name__ == "__main__":
    main()
