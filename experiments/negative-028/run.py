"""Fixed, offline off-topic controls. Without --run the default is preflight."""
import argparse
import atexit
import contextlib
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import subprocess
import sys
import tempfile
import threading
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from corpus import (
    HERE, IDS, LANGS, ROOT, SELECTION, Invalid, audio_index, decode_wav,
    digest, json_bytes, locations, members, need, sha,
)
from protocol import (
    APPROVED, HYBRID, LOCK, VERSION, Sink, checked, decision, load_plan,
    receipt, save, sha_text,
)

DEFAULT_APP = ROOT / "build/Проверка 0.2.8 macOS/Новый пользователь/Samgai.app"
ZIP = "Samgai-macOS-arm64.zip"
FINAL = ROOT / "evidence/negative-028.json"
PENDING = ROOT / "build/negative-028.pending.json"
ASR_MODELS = {
    "giga/model.int8.onnx": "5f584553e20db1af7e0fff98728b6904b670eb6488b88da8e87cda7870a6235f",
    "vosk-ru/am/final.mdl": "36d67b53dc90d96ea48097f9e17e7c5937689ad76cb8bed25091317bbaf25919",
    "vosk-kk/am/final.mdl": "e6fb91f33a9b7a958434f36e244a8a546a56bc73293afb4d533ba5de638a0e04",
}
DRIVER = ("run.py", "run.sh", "corpus.py", "protocol.py")
SOURCE = (
    "acceptance.py", "app.py", "checks.py", "engine.py", "giga.py", "materials.py",
    "models.py", "router.py", "ru.py", "session.py", "speech.py", "voice_activation.py",
    "voice_models.py", "voice_text.py", "voice_vosk.py", "voice_worker.py",
)


def group_sha(where, filenames):
    return digest(json_bytes({name: sha(where / name) for name in filenames}))


def archive_binding(package, record, paths):
    """Bind the extracted launcher, engine and data to exact entries of the checked ZIP."""
    need(package.stat().st_size == record["bytes"] and sha(package) == record["sha256"],
         "ZIP_DIGEST")
    with zipfile.ZipFile(package) as z:
        files = z.namelist()
        for rel, expected in paths.items():
            member = "Samgai.app/Contents/" + rel
            need(files.count(member) == 1, "ZIP_MEMBER")
            with z.open(member) as stream:
                need(hashlib.file_digest(stream, "sha256").hexdigest() == expected, "ZIP_CONTENT")


def identity(app, acceptance, models):
    need(sys.platform == "darwin" and platform.machine() == "arm64", "MAC_ARM64")
    base, root = app / "Contents", app / "Contents/Resources"
    plist = base / "Info.plist"
    need(plistlib.loads(plist.read_bytes())["CFBundleShortVersionString"] == VERSION, "PLIST")
    record = json.loads((ROOT / "evidence/archives.json").read_bytes())[ZIP]
    runtime = acceptance.installed_runtime(root, "installed")
    expected = {
        "engine": record["runtime_sha256"], "manifest": record["manifest_sha256"],
        "demo": record["demo_sha256"],
    }
    need(runtime == dict(protocol=1, platform="macos-frozen", files=expected), "INSTALLED")
    manifest = json.loads((root / "models/manifest.json").read_bytes())
    files = manifest["files"]
    need(not manifest.get("missing") and files["pronunciation.json"]["revision"] == VERSION,
         "MANIFEST_VERSION")
    need(all(files[name]["sha256"] == value for name, value in ASR_MODELS.items()), "ASR_WEIGHTS")
    need(models.verify(root / "models"), "MANIFEST_FILES")
    dictionary = sha(root / "pronunciation.json")
    need(files["pronunciation.json"]["sha256"] == dictionary, "PRONUNCIATION")
    launcher = sha(base / "MacOS/Samgai")
    archive_binding(ROOT / "dist/release" / ZIP, record, {
        "Info.plist": sha(plist), "MacOS/Samgai": launcher,
        "Resources/Samgai": expected["engine"], "Resources/demo.sqlite": expected["demo"],
        "Resources/models/manifest.json": expected["manifest"],
        "Resources/pronunciation.json": dictionary,
    })
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    env = [platform.machine(), platform.python_version(),
           importlib.metadata.version("av"), importlib.metadata.version("numpy")]
    return runtime, dict(
        archive_sha256=record["sha256"], manifest_sha256=expected["manifest"],
        launcher_sha256=launcher, runtime_sha256=expected["engine"],
        selection_sha256=LOCK, demo_sha256=expected["demo"],
        giga_sha256=ASR_MODELS["giga/model.int8.onnx"],
        environment_sha256=digest(json_bytes(env)),
        source_sha256=group_sha(ROOT, SOURCE), driver_sha256=group_sha(HERE, DRIVER),
    )


def worker_env(home):
    env = {k: v for k, v in os.environ.items() if k in ("LANG", "LC_ALL")}
    env.update(
        PATH="/usr/bin:/bin:/usr/sbin:/sbin",
        HOME=home, USERPROFILE=home, TMPDIR=home, TEMP=home, TMP=home, SAMGAI_HOME=home,
        SAMGAI_AUDIT="1", HF_HOME=home, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1", PYINSTALLER_RESET_ENVIRONMENT="1",
    )
    return env


class Requests:
    """Observe actual anonymous-pipe requests. Do not trust voice.engine alone."""

    def __init__(self, lang, pcm_hash, sink):
        self.lang = lang
        self.pcm_hash = pcm_hash
        self.route = None
        self.sink = sink
        self.tts = 0
        self.output = hashlib.sha256()

    def observe(self, real):
        def request(packet, cancel, data=b"", timeout=45):
            need(packet["lang"] == self.lang, "PIPE_LANGUAGE")
            if packet["op"] == "asr":
                need(self.route is None and self.tts == 0 and packet["engine"] == "giga-vosk"
                     and not packet.get("hints") and digest(data) == self.pcm_hash, "ASR_REQUEST")
                meta, raw = real(packet, cancel, data, timeout)
                need(not raw and meta["engine"] in HYBRID, "ASR_RESPONSE")
                self.route = meta["engine"]
            else:
                need(packet["op"] == "tts" and self.route in HYBRID and not data
                     and self.tts < len(self.sink.parts)
                     and packet["text"] == self.sink.parts[self.tts]
                     and packet["speaker"] is None and packet["rate"] == 0, "TTS_REQUEST")
                meta, raw = real(packet, cancel, data, timeout)
                need(raw and not len(raw) % 2 and meta["sr"] == 22050, "TTS_RESPONSE")
                self.tts += 1
                self.output.update(raw)
            return meta, raw
        return request


def turn(voice, speech, state, pcm, lang, row, observer):
    cancel = threading.Event()
    hearing = voice.transcribe(pcm, lang=lang, cancel=cancel, engine="giga-vosk")
    calls = int(observer.route is not None)
    # These clips are all longer than the 4-second DTW control window.
    need(hearing.engine == (observer.route or "giga-vosk"), "ROUTE_MISMATCH")
    if not calls:
        need(not hearing.text and not hearing.uncertain_number, "NO_ASR")
    retry = bool(hearing.uncertain_number or not hearing.text)
    answer = state.retry(hearing.uncertain_number) if retry else state.respond(hearing.text)
    status = decision(lang, hearing, state, answer, retry, calls)
    allowed = status in APPROVED
    sink = observer.sink
    if allowed:
        sink.parts = list(speech._segments(speech.pronounce(answer, voice.dictionary, lang)))
        voice.speak(answer, state.rate, cancel, lang=lang)
    output = sink.finish(allowed)
    need(not cancel.is_set() and output["tts_calls"] == observer.tts
         and output["tts_pcm_sha256"] == observer.output.hexdigest(), "PIPE_PCM")
    return dict(
        id=row["id"], status=status, asr=hearing.engine,
        input_frames=len(pcm), wav_sha256=row["wav_sha256"], input_pcm_sha256=observer.pcm_hash,
        asr_calls=calls, asr_words=len(hearing.text.split()), asr_sha256=sha_text(hearing.text),
        uncertain_number=int(hearing.uncertain_number), reply_sha256=sha_text(answer),
        llm_calls=len(state.trace), dialogue_turns=int(not retry), retry_calls=int(retry),
        had_source=int(not retry and bool(state.last.source)),
        had_context=int(not retry and bool(state.context)), **output,
    )


def trial(acceptance, speech, root, runtime, lang, row, pcm):
    """New processes and scratch profiles per recording. Never output to an audio device."""
    sink = Sink()
    observer = Requests(lang, row["pcm_sha256"], sink)
    workers = []

    class Capture(speech.Voice):
        def _play(self, samples, sr, cancel, listen=None, spoken=""):
            need(not listen and not cancel.is_set(), "PLAYBACK")
            sink.capture(samples, sr, spoken)

    with tempfile.TemporaryDirectory() as home:
        def spawn():
            need(not workers, "WORKER_RESTART")
            p = subprocess.Popen(
                [root / "Samgai", "--voice-worker"], cwd=root, env=worker_env(home),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            workers.append(p)
            return p

        voice = Capture(root)
        voice._process._spawn = spawn
        voice._process.request = observer.observe(voice._process.request)
        try:
            need(voice.engine == "giga-vosk", "SPEECH_DRIVER")
            voice.allowed = True
            voice.configure(wake=False, barge=False)
            with contextlib.closing(acceptance.InstalledDialogue(root, runtime)) as d:
                dialogue_process, sandbox = d.process, Path(d.sandbox.name)
                state = d.begin("demo", lang)
                need(state.lang == lang and not state.rate and not state.trace, "BEGIN")
                result = turn(voice, speech, state, pcm, lang, row, observer)
        finally:
            voice.close()
            atexit.unregister(voice._process.close)
            del voice._process.request, voice._process._spawn
    need(not Path(home).exists() and not sandbox.exists()
         and dialogue_process.poll() == 0 and not d.reader.is_alive()
         and len(workers) == result["asr_calls"] and all(p.poll() is not None for p in workers),
         "CLEANUP")
    return dict(result, reset=1)


def collect(selected, plan, paths, identity_hashes, resume, execute):
    if FINAL.exists():
        need(resume and not PENDING.exists(), "ALREADY_COMPLETE")
        return checked(FINAL, identity_hashes, plan, complete=True)
    results = {lang: [] for lang in LANGS}
    if PENDING.exists():
        need(resume, "USE_RESUME")
        results = checked(PENDING, identity_hashes, plan)["results"]
    for lang in LANGS:
        finished = {item["id"] for item in results[lang]}
        todo = {k: v for k, v in selected[lang].items() if v[0] not in finished}
        if not todo:
            continue
        for filename, raw in members(paths[lang], todo):
            number, frames = todo[filename]
            row = plan[lang][number]
            need(digest(raw) == row["wav_sha256"], "MEMBER_CHANGED")
            x = decode_wav(raw, frames)
            del raw
            try:
                need(digest(x.tobytes()) == row["pcm_sha256"], "PCM_CHANGED")
                measured = execute(lang, row, x)
            finally:
                x.fill(0)
                del x
            results[lang].append(measured)
            results[lang].sort(key=lambda r: r["id"])
            save(PENDING, receipt(identity_hashes, results, plan))
            print(lang, number, measured["asr"], measured["status"], flush=True)
    checked(PENDING, identity_hashes, plan, complete=True)
    need(not FINAL.exists() and not FINAL.is_symlink(), "OUTPUT_EXISTS")
    PENDING.replace(FINAL)
    return checked(FINAL, identity_hashes, plan, complete=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    for mode in ("dry-run", "run", "resume", "verify"):
        modes.add_argument("--" + mode, action="store_true")
    parser.add_argument("--strict", action="store_true", help="nonzero for any non-PASS result")
    parser.add_argument("--app", type=Path, default=DEFAULT_APP)
    parser.add_argument("--labels", type=Path, default=ROOT / "build/fleurs-026")
    parser.add_argument("--ru-tar", type=Path)
    parser.add_argument("--kk-tar", type=Path)
    args = parser.parse_args()
    plan = load_plan()
    paths = locations(args.labels, args.ru_tar, args.kk_tar)
    selected, inventory = audio_index(args.labels, paths)
    need(json_bytes(inventory) == SELECTION.read_bytes(), "PLAN_MISMATCH")
    need(all(4 * 16000 < item["frames"] for code in LANGS for item in plan[code].values()),
         "CONTROL_WINDOW")
    if not (args.run or args.resume or args.verify):
        print("PREFLIGHT", LOCK, "prior_overlap=0", "pairs=" + str(len(IDS)))
        for lang in LANGS:
            print(lang, "recordings", len(plan[lang]),
                  "frames", sum(r["frames"] for r in plan[lang].values()))
        return 0
    need(HERE == ROOT / "experiments/negative-028", "STAGING_ONLY")
    sys.path.insert(1, str(ROOT))
    import acceptance
    import models

    app = args.app.resolve()
    runtime, hashes = identity(app, acceptance, models)
    if args.verify:
        data = checked(FINAL, hashes, plan, complete=True)
    else:
        import fcntl
        import speech

        def execute(lang, row, x):
            return trial(acceptance, speech, app / "Contents/Resources", runtime, lang, row, x)

        with PENDING.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            data = collect(selected, plan, paths, hashes, args.resume, execute)
    print("COMPLETE", data["status"], data["seal_sha256"])
    print(json.dumps(data["summary"], sort_keys=True))
    return int(args.strict and data["status"] != "PASS")


if __name__ == "__main__":
    # Native-library errors and the child stderr can contain paths or user input.
    with open(os.devnull, "w") as null:
        os.dup2(null.fileno(), 2)
    try:
        sys.exit(main())
    except Invalid as exc:
        code = str(exc)
        print("BLOCKED", code if re.fullmatch("[A-Z0-9_]+", code) else "PROTOCOL")
        sys.exit(2)
    except KeyboardInterrupt:
        print("INTERRUPTED")
        sys.exit(130)
    except Exception:
        print("BLOCKED", "RUNTIME")
        sys.exit(2)
