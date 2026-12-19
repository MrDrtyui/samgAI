"""Short utterances only. Match local Piper references using MFCC and dynamic time warping."""

import threading
from pathlib import Path

LABELS = {
    "kk": ("Самғау", "Тоқта", "Қазақша"),
    "ru": ("Самгау", "Стоп", "Русский"),
}


# Only explicit requests can change a running session. Do not classify place
# names or an incidental use of a different language as a switch.
CONTROLS = {
    "kk": (
        "Қазақша жауап беріңіз",
        "Қазақша жалғастырыңыз",
        "Қазақша сөйлеңіз",
        "Кідіріс",
        "Жылдамырақ",
        "Баяуырақ",
    ),
    "ru": (
        "Ответь по-русски",
        "На русском языке",
        "Продолжай на русском",
        "Пауза",
        "Быстрее",
        "Медленнее",
    ),
}
ALL = {lang: LABELS[lang] + CONTROLS[lang] for lang in LABELS}


def features(pcm, maximum=90):
    import numpy as np

    # 25 ms Hann windows, stride 20 ms at 16 kHz.
    if len(pcm) < 1600:
        return None
    window = np.lib.stride_tricks.sliding_window_view(pcm, 400)[::320]
    rms = np.sqrt(np.mean(window * window, axis=1))
    voiced = np.flatnonzero(rms > max(0.004, rms.max() * 0.07))
    if len(voiced) < 6:
        return None
    first = max(0, voiced[0] - 2)
    last = min(len(rms), voiced[-1] + 3)
    if not 10 <= last - first <= maximum:
        return None
    window = window[first:last]
    spectrum = np.abs(np.fft.rfft(window * np.hanning(400), n=512)) ** 2
    # Triangular mel filter bank and a DCT-II without the DC coefficient.
    edges = 700 * (
        np.exp(np.linspace(np.log(1 + 80 / 700), np.log(1 + 7500 / 700), 28)) - 1
    )
    slope = np.arange(257) * 16000 / 512 - edges[:, None]
    bank = np.maximum(
        0,
        np.minimum(
            slope[:-2] / np.diff(edges)[:-1, None],
            -slope[2:] / np.diff(edges)[1:, None],
        ),
    )
    mel = np.log(spectrum @ bank.T + 1e-7)
    cosine = np.cos(np.pi * (np.arange(26)[:, None] + 0.5) * np.arange(1, 14) / 26)
    mfcc = mel @ cosine
    mfcc -= mfcc.mean(axis=0)
    return (
        mfcc / np.maximum(1e-5, np.linalg.norm(mfcc, axis=1, keepdims=True))
    ).astype("float32")


def distance(x, y):

    n, m = len(x), len(y)
    if not 0.45 <= n / m <= 2.2:
        return 1.0
    costs = (1 - x @ y.T).tolist()
    previous = [0] + [float("inf")] * m
    for row in costs:
        current = [float("inf")]
        for j, cost in enumerate(row):
            current.append(cost + min(previous[j], previous[j + 1], current[-1]))
        previous = current
    return previous[-1] / max(n, m)


class Detector:
    def __init__(self, path):
        import numpy as np

        with np.load(path, allow_pickle=False) as data:
            self.templates = [
                (ALL[key[:2]][int(key[2:].split("_")[0])], data[key])
                for key in data.files
            ]

    @staticmethod
    def is_control(allowed):
        return any(word in allowed for items in CONTROLS.values() for word in items)

    def match(self, samples, allowed, threshold=None):
        x = features(samples, 165) if self.is_control(allowed) else features(samples)
        if x is None:
            return "", 1.0
        scores = {}
        for label, ref in self.templates:
            if label in allowed:
                scores[label] = min(scores.get(label, 1.0), distance(x, ref))
        if not scores:
            return "", 1.0
        label = min(scores, key=scores.get)
        if self.is_control(allowed):
            if threshold is None:
                threshold = 0.21 if label in CONTROLS["kk"][3:] else 0.18
            if len(scores) > 1 and sorted(scores.values())[1] - scores[label] < 0.06:
                return "", scores[label]
        if threshold is None:
            threshold = 0.20 if label in {"Стоп", "Тоқта"} else 0.25
        return (label if scores[label] <= threshold else ""), scores[label]


def build(root, controls_only=False):
    import numpy as np

    from speech import Voice, resample

    dest = Path(root) / "models" / "activation" / "templates.npz"
    dest.parent.mkdir(exist_ok=True)
    voice = Voice(root)
    voice.allowed = True
    refs = {}
    if controls_only:
        with np.load(dest, allow_pickle=False) as old:
            refs.update(
                {
                    k: old[k]
                    for k in old.files
                    if int(k[2:].split("_")[0]) < len(LABELS[k[:2]])
                }
            )
    try:
        for lang, labels in ALL.items():
            for speaker in [0, 2, 3, 4] if lang == "kk" else [0]:
                for rate in [0] if lang == "kk" else [-2, 0, 2]:
                    for i, label in enumerate(labels):
                        if controls_only and i < len(LABELS[lang]):
                            continue
                        meta, raw = voice._process.request(
                            dict(
                                op="tts",
                                text=label,
                                rate=rate,
                                lang=lang,
                                speaker=speaker,
                            ),
                            threading.Event(),
                        )
                        x = features(
                            resample(
                                np.frombuffer(raw, dtype="<i2").astype("float32")
                                / 32768,
                                meta["sr"],
                            ),
                            165 if i >= len(LABELS[lang]) else 90,
                        )
                        if x is None:
                            raise RuntimeError("activation " + label)
                        refs[f"{lang}{i}_{speaker}_{rate}"] = x
        np.savez_compressed(dest, **refs)
    finally:
        voice.close()
    return dest
