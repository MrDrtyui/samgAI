"""Read ten off-topic FLEURS dev pairs in memory. Never extract tar paths."""
import contextlib
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import tarfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LANGS = ("ru", "kk")
# Reviewed for unrelated subject and absence of personal details in both languages.
# Freeze before any ASR or Qwen. Independent of current candidate results.
IDS = (1545, 1559, 1573, 1574, 1585, 1601, 1607, 1611, 1628, 1651)
LABELS = {
    "ru": "25d9dc88a7533fc0f303354a8e6d3c8186c557229c9a0024487090a11226171e",
    "kk": "24195834bd3720cbbb4c57cd6e6ce51e8335b15239054995b8f3c31b69f4293c",
}
ARCHIVES = {
    "ru": "81fa54ebf5321ae2397b90ad40bde969e581c20b3233ab8632b5b636aa6763de",
    "kk": "135d557f688fb9b28340f7b1bbcbf2f1ed30dcb48aa05c487f650e15879e6fd0",
}
SIZES = {"ru": 248883200, "kk": 352020480}
PREVIOUS = "e588ef6fd3f3edef151625ca4ed470966e9d50a3af43955b2219efc78ae6838f"
SEED = "samgai-paired-20261216-026"
SELECTION = HERE / "selection.json"


class Invalid(Exception):
    """Only fixed, non-sensitive error codes are passed here."""


def need(ok, code):
    if not ok:
        raise Invalid(code)


def sha(p):
    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False,
                       allow_nan=False) + "\n").encode("utf8")


def names(tsvs):
    old = ROOT / "experiments/fleurs-026/selection.json"
    need(sha(old) == PREVIOUS, "PRIOR_LOCK")
    previous = json.loads(old.read_bytes())["pairs"]
    old_ids = {int(item["id"]) for item in previous}
    need(len(old_ids) == 48 and len(set(IDS)) == 10 and not old_ids.intersection(IDS), "PRIOR_OVERLAP")
    rows = {}
    for code in LANGS:
        tsv = tsvs / code / "dev.tsv"
        need(sha(tsv) == LABELS[code], "LABEL_DIGEST")
        files = {}
        with tsv.open("rb") as stream:
            for line in stream:
                # Only the numeric ID, WAV key, and number of samples are retained.
                parts = line.rstrip(b"\r\n").split(b"\t")
                need(len(parts) == 7, "LABEL_SCHEMA")
                number, filename, frames = int(parts[0]), parts[1].decode("ascii"), int(parts[5])
                need(re.fullmatch(r"[0-9]+\.wav", filename), "LABEL_KEY")
                files.setdefault(number, []).append((filename, frames))
        rows[code] = files
    pairs = set(rows["ru"]) & set(rows["kk"])
    need(len(pairs) == 147 and pairs.issuperset(old_ids | set(IDS)), "PAIR_INVENTORY")
    choices = {}
    for code in LANGS:
        chosen = {}
        for number in IDS:
            # Select a recording in exactly the same way as in the earlier paired trial.
            key, samples = min(rows[code][number], key=lambda row: digest(
                f"{SEED}:{row[0]}".encode("ascii")
            ))
            need(0 < samples <= 18 * 16000 and key not in chosen, "AUDIO_LENGTH")
            need(key not in {pair[code] for pair in previous}, "PRIOR_FILE")
            chosen[key] = (number, samples)
        choices[code] = chosen
    return choices


@contextlib.contextmanager
def tar_stream(path):
    # Accept dev.tar from a browser or the same tar inside the source gzip.
    with path.open("rb") as src:
        header = src.read(2)
        src.seek(0)
        if header == b"\x1f\x8b":
            with gzip.GzipFile(fileobj=src, mode="rb") as stream:
                yield stream
        else:
            yield src


def verify_archive(path, code):
    h = hashlib.sha256()
    size = 0
    with tar_stream(path) as stream:
        while block := stream.read(1024 * 1024):
            size += len(block)
            need(size <= SIZES[code], "TAR_SIZE")
            h.update(block)
    need(size == SIZES[code] and h.hexdigest() == ARCHIVES[code], "TAR_DIGEST")


def decode_wav(raw, expected):
    import av
    import numpy as np

    need(0 < len(raw) <= 5_000_000 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE", "RIFF")
    with av.open(io.BytesIO(raw), format="wav") as stream:
        converter = av.AudioResampler(format="flt", layout="mono", rate=16000)
        chunks = []
        for frame in stream.decode(audio=0):
            need(frame.rate == 16000 and len(frame.layout.channels) == 1, "FORMAT")
            chunks.extend(converter.resample(frame))
        chunks.extend(converter.resample(None))
        need(chunks, "NO_AUDIO")
        x = np.concatenate([f.to_ndarray().reshape(-1) for f in chunks]).astype("<f4", copy=False)
    need(len(x) == expected and np.isfinite(x).all() and .002 <= np.max(np.abs(x)) <= 1, "INPUT_PCM")
    return x


def members(path, names):
    # No disk copy of any WAV or transcription, even for interrupted runs.
    pending = set(names)
    with tar_stream(path) as stream, tarfile.open(fileobj=stream, mode="r|") as archive:
        for item in archive:
            name = item.name.rsplit("/", 1)[-1]
            if name not in names:
                continue
            need(item.isfile() and name in pending and 44 <= item.size <= 5_000_000, "TAR_MEMBER")
            pending.remove(name)
            with archive.extractfile(item) as src:
                data = src.read(item.size + 1)
            need(len(data) == item.size, "TRUNCATED_MEMBER")
            yield name, data
            del data
    need(not pending, "MISSING_RECORDING")


def audio_index(labels_dir, tars):
    # Dry preflight happens in full before model loading. Even PCM hashes are frozen.
    selected = names(labels_dir)
    output = dict(labels_sha256=LABELS, tar_sha256=ARCHIVES, previous_sha256=PREVIOUS,
                  common_pairs=147, previously_used=48, sample_rate=16000, rows={})
    for code in LANGS:
        verify_archive(tars[code], code)
        rows = {}
        for name, raw in members(tars[code], selected[code]):
            number, frames = selected[code][name]
            x = decode_wav(raw, frames)
            rows[number] = dict(id=number, frames=frames, wav_sha256=digest(raw),
                                pcm_sha256=digest(x.tobytes()))
            x.fill(0)
            del x, raw
        need(set(rows) == set(IDS), "LANGUAGE_COVERAGE")
        output["rows"][code] = [rows[n] for n in IDS]
    checksums = [r["pcm_sha256"] for group in output["rows"].values() for r in group]
    need(len(set(checksums)) == 2*len(IDS), "DUPLICATE_PCM")
    return selected, output


def locations(label_dir, ru_tar=None, kk_tar=None):
    paths = {}
    for code, supplied in (("ru", ru_tar), ("kk", kk_tar)):
        if supplied:
            paths[code] = supplied
            continue
        directory = label_dir / code
        candidates = (directory / "dev.tar", directory / "dev.tar.gz",
                      Path.home()/"Downloads"/("dev.tar" if code == "ru" else "dev-2.tar"))
        paths[code] = next((path for path in candidates if path.is_file()), None)
        need(paths[code] is not None, "MISSING_ARCHIVE")
    return paths
