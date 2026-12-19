import hashlib
import json
import shutil
from pathlib import Path

# Pin the export, its character IDs, and the accompanying notice independently
# of the generated manifest. Other components also have files named LICENSE.
GIGA_SHA256 = {
    "model.int8.onnx": "5f584553e20db1af7e0fff98728b6904b670eb6488b88da8e87cda7870a6235f",
    "tokens.txt": "9b5df7987cb4ca52c1a468649ce897fab1cd182067416e29fef49dfaa7a856c2",
    "LICENSE": "f00de6715714c7a63d08639cdbfaa40224eefc407302614bd19f1a8b98c875aa",
}

REVISIONS = {
    "giga": "ba9011bfb2e52cacad5a12e5d9346392d7825c76",
    "asr": "536b0662742c02347bc0e980a01041f333bce120",
    "semantic": "2c4055b12046f11709e9df2c122e59ffbdc2f900",
}
SOURCES = {
    "giga": ("i2z1/gigaam-multilingual-ctc-onnx-int8", list(GIGA_SHA256)),
    "asr": (
        "Systran/faster-whisper-small",
        ["model.bin", "tokenizer.json", "config.json", "vocabulary.txt"],
    ),
    "semantic": (
        "Xenova/paraphrase-multilingual-MiniLM-L12-v2",
        ["onnx/model_quantized.onnx", "tokenizer.json"],
    ),
}


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


import os
import sys
from voice_models import SPECS, REVISION, HASHES
from router import config

SOURCES.update(SPECS)
REVISIONS.update({k: REVISION for k in SPECS})
QWEN = "3e4cb14174460404e7a233e531675303b2fbf7749c02f91864fe311ab6344e4f"
KNOWN = {
    **HASHES,
    "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
    "qwen3-4b.gguf": QWEN,
    "model_quantized.onnx": "66fc00f5f29afcaff34092e1bdd20008ca3918265a82fb9695a551e510cc4ebc",
}
LICENSE = {
    "giga": "MIT, GigaChat Team 2024, see giga/LICENSE",
    "llm": "Apache-2.0",
    "asr": "MIT",
    "semantic": "Apache-2.0 (base)",
    "tts-kk": "ISSAI corpus CC BY 4.0, see MODEL_CARD",
    "tts-ru": "Denis and rdh corpora CC0, see MODEL_CARD",
}
RUNTIME = {
    "giga": "ONNX Runtime CPU, NumPy, 16 kHz, character CTC",
    "runner": "macOS arm64, llama.cpp 1579b0254",
    "llm": "llama.cpp b12977",
    "asr": "faster-whisper 1.2.1, independent ASR",
    "semantic": "onnxruntime 1.31.1, mean pooling L2 384",
    "tts-ru": "Piper 1.9.2 eSpeak NG",
    "tts-kk": "Piper 1.9.2 eSpeak NG",
}


def runner():
    return "runner/route.exe" if os.name == "nt" else "runner/route"


def required(executable=None):
    paths = [
        "llm/qwen3-4b.gguf",
        "llm/LICENSE",
        "llm/chat.json",
        executable or runner(),
    ]
    for k, (_, files) in SOURCES.items():
        paths.extend(k + "/" + Path(f).name for f in files)
    return paths + [
        "runner/vosk/libvosk.dll"
        if paths[3].endswith("exe")
        else "runner/vosk/libvosk.dyld",
        "activation/templates.npz",
        "vosk-ru/am/final.mdl",
        "vosk-kk/am/final.mdl",
        "tts-ru/emergency.wav",
        "tts-kk/emergency.wav",
        "check.py",
        "pronunciation.json",
    ]


def check_file(p, h=None):
    if not p.is_file() or p.is_symlink() or not p.stat().st_size:
        raise ValueError("Missing " + str(p))
    with p.open("rb") as f:
        if f.read(50).startswith(b"version https://git-lfs"):
            raise ValueError("Git LFS " + p.name)
    actual = sha(p)
    if p.parent.name == "giga" and (
        p.parent.is_symlink() or actual != GIGA_SHA256.get(p.name)
    ):
        raise ValueError("SHA256 giga/" + p.name)
    if h and actual != h or actual != KNOWN.get(p.name, actual):
        raise ValueError("SHA256 " + p.name)
    return actual


def manifest(root, partial=False):
    root = Path(root)
    shutil.copyfile(Path(__file__).with_name("router.py"), root / "check.py")
    shutil.copyfile(
        Path(__file__).with_name("pronunciation.json"), root / "pronunciation.json"
    )
    (root / "llm/chat.json").write_text(
        json.dumps(config(), ensure_ascii=False, indent=2), encoding="utf8"
    )
    entries = {}
    for p in sorted(root.rglob("*")):
        if (
            not p.is_file()
            or p.name in ("manifest.json", ".DS_Store")
            or "__pycache__" in p.parts
        ):
            continue
        rel = p.relative_to(root).as_posix()
        k = rel.split("/")[0]
        # The owner kit also carries a Win64 probe with its own manifest.
        # Neither application loads it. Their native executables live in runner/.
        if k == "windows-cpu":
            continue
        src = "Samgai"
        rev = "0.2.8"
        if k in SOURCES:
            src = "https://huggingface.co/" + SOURCES[k][0]
            rev = REVISIONS[k]
        elif k == "llm":
            src = "https://ollama.com/library/qwen3:4b"
            rev = QWEN
        elif k == "runner":
            src = "https://github.com/ggml-org/llama.cpp/releases/tag/b12977"
            rev = "1579b0254"
        if k.startswith("vosk-"):
            rev = (
                "vosk-model-small-kz-0.42"
                if k == "vosk-kk"
                else "vosk-model-small-ru-0.22"
            )
            src = "https://alphacephei.com/vosk/models/" + rev + ".zip"
            LICENSE[k] = "Apache-2.0, see README"
            RUNTIME[k] = "Vosk C API"
        if rel.startswith("runner/vosk/"):
            rev = "0.3.44"
            src = "https://pypi.org/project/vosk/0.3.44/"
        if k == "activation":
            src = "Samgai voice_activation.py, synthetic Piper"
            RUNTIME[k] = "MFCC + DTW with NumPy"
        if k == "runner" and p.name == "route":
            src = "Samgai native/route.cpp"
        if "omp" in p.name.lower() and k == "runner":
            src = "https://github.com/llvm/llvm-project/tree/main/openmp"
            rev = "bundled libomp, identified by SHA-256"
        entries[rel] = dict(
            purpose={
                "runner": "Local inference libraries",
                "llm": "Constrained action generation",
                "tts-ru": "Russian speech",
                "tts-kk": "Kazakh speech",
                "activation": "Wake and command templates",
                "vosk-ru": "Russian ASR",
                "vosk-kk": "Kazakh ASR",
                "asr": "Secondary ASR",
                "giga": "GigaAM Multilingual 220M CTC INT8, Kazakh and Russian ASR",
                "semantic": "Multilingual document and query vectors",
            }.get(k, "Offline diagnostics or pronunciation"),
            component=k,
            source=src,
            revision=rev,
            bytes=p.stat().st_size,
            sha256=check_file(p),
            runtime="Vosk C API Mac universal"
            if rel.startswith("runner/vosk/")
            else RUNTIME.get(k, "Samgai CPython 3.12"),
            license="Apache-2.0"
            if rel.startswith("runner/vosk/")
            else "Apache-2.0 WITH LLVM-exception"
            if "omp" in p.name
            else "MIT"
            if k == "runner" and p.name != "route"
            else LICENSE.get(k, "Samgai, local use. See NOTICES.md"),
        )
    missing = [
        f
        for f in required("runner/route.exe" if "runner/route.exe" in entries else None)
        if f not in entries
    ]
    if missing and not partial:
        raise ValueError(missing)
    (root / "manifest.json").write_text(
        json.dumps(dict(files=entries, missing=missing), indent=2), encoding="utf8"
    )


def verify(root, only=None):
    root = Path(root)
    files = json.loads((root / "manifest.json").read_text(encoding="utf8"))["files"]
    paths = set(required())
    for rel in sorted(paths | set(files)):
        if only and rel.split("/")[0] not in only:
            continue
        if rel not in files or ".." in Path(rel).parts or Path(rel).is_absolute():
            raise ValueError(rel)
        p = root / rel
        check_file(p, files[rel]["sha256"])
        if p.stat().st_size != files[rel]["bytes"]:
            raise ValueError(rel)
    if not only or "llm" in only:
        if json.loads((root / "llm/chat.json").read_text(encoding="utf8")) != config():
            raise ValueError("template")
    return True


def prepare(root):
    from huggingface_hub import hf_hub_download
    from voice_models import validate, emergency

    root.mkdir(exist_ok=True)
    for k, (repo, files) in SOURCES.items():
        (root / k).mkdir(exist_ok=True)
        for f in files:
            p = root / k / Path(f).name
            if not p.exists():
                src = Path(hf_hub_download(repo, f, revision=REVISIONS[k]))
                # The local Hugging Face cache may use links to content blobs.
                src = src.resolve(strict=True)
                check_file(src, GIGA_SHA256[f] if k == "giga" else KNOWN.get(p.name))
                shutil.copyfile(src, p)
            check_file(p)
    validate(root)
    emergency(root.resolve().parent)
    if not (root / "activation/templates.npz").is_file():
        from voice_activation import build

        build(root.resolve().parent)
    manifest(root)
    verify(root)


if __name__ == "__main__":
    root = Path("models")
    if "--check" in sys.argv:
        verify(root)
    elif "--manifest" in sys.argv:
        manifest(root, "--partial" in sys.argv)
    else:
        prepare(root)
