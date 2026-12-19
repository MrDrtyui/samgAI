"""Local single-utterance GigaAM Multilingual CTC, pinned i2z1 INT8 export."""
import hashlib
from pathlib import Path

import numpy as np


MODEL_SHA256 = "5f584553e20db1af7e0fff98728b6904b670eb6488b88da8e87cda7870a6235f"
TOKENS_SHA256 = "9b5df7987cb4ca52c1a468649ce897fab1cd182067416e29fef49dfaa7a856c2"
RATE, FFT, HOP, MEL = 16000, 320, 160, 64
SPACE, BLANK = 0, 70


def _filters():
    # Uniform in HTK mel, triangular interpolation in Hz, no area normalization.
    nyquist = RATE / 2
    grid = np.linspace(0, nyquist, FFT // 2 + 1)[:, None]
    high = 2595 * np.log10(1 + nyquist / 700)
    knots = 700 * (10 ** (np.linspace(0, high, MEL + 2) / 2595) - 1)
    rising = (grid - knots[:-2]) / (knots[1:-1] - knots[:-2])
    falling = (knots[2:] - grid) / (knots[2:] - knots[1:-1])
    return np.maximum(0, np.minimum(rising, falling)).astype(np.float32)


_HANN = np.hanning(FFT + 1)[:-1].astype(np.float32)  # periodic
_BANK = _filters()


def features(x):
    """Mono float PCM at 16 kHz to [64, time] log-mel, excluding partial frames."""
    x = np.asarray(x)
    if x.ndim != 1 or x.dtype.kind != "f":
        raise ValueError("expected 16 kHz mono floating point PCM")
    if not np.isfinite(x).all() or (x.size and np.abs(x).max() > 1):
        raise ValueError("expected finite PCM in [-1, 1]")
    if x.size < FFT:
        return np.empty((MEL, 0), dtype=np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(x.astype(np.float32, copy=False), FFT)[::HOP]
    spectrum = np.fft.rfft(frames * _HANN)
    power = spectrum.real ** 2 + spectrum.imag ** 2
    mel = power @ _BANK
    return np.ascontiguousarray(np.log(np.clip(mel, 1e-9, 1e9)).T, dtype=np.float32)


def _verify(path, digest):
    with path.open('rb') as f:
        actual = hashlib.file_digest(f, "sha256").hexdigest()
    if actual != digest:
        raise ValueError(f"unexpected SHA256 for {path.name}")


def _tokens(path):
    _verify(path, TOKENS_SHA256)
    labels = []
    for line in path.read_text(encoding="utf-8").splitlines():
        symbol, _, index = line.rpartition(" ")  # first token is a literal space
        if index != str(len(labels)):
            raise ValueError("token indices out of order")
        labels.append(symbol)
    if len(labels) != BLANK + 1 or labels[SPACE] != " " or labels[BLANK] != "<blk>":
        raise ValueError("unexpected CTC alphabet")
    return tuple(labels)


def _greedy(logits, labels):
    """CTC collapse and uncalibrated minimum confidence over all letter frames."""
    if logits.ndim != 2 or logits.shape[1] != len(labels) or not np.isfinite(logits).all():
        raise ValueError("malformed CTC scores")
    ids = logits.argmax(axis=1)
    # Stable for either logits or log-softmax output.
    peak = logits.max(axis=1, keepdims=True)
    confidence = 1 / np.exp(logits - peak).sum(axis=1, dtype=np.float64)
    words, letters = [], []
    floor = 1.0
    previous = BLANK
    for idx, prob in zip(ids, confidence):
        if idx == SPACE:
            if letters:
                words.append(("".join(letters), floor))
                letters, floor = [], 1.0
        elif idx != BLANK:
            floor = min(floor, float(prob))
            if idx != previous:
                letters.append(labels[idx])
        previous = idx
    if letters:
        words.append(("".join(letters), floor))
    return " ".join(word for word, _ in words), words


class Giga:
    """CPU-only, no model downloads, no external language model or stateful streams."""

    def __init__(self, model_dir, *, threads=2):
        if type(threads) is not int or threads not in (1, 2):
            raise ValueError("threads must be 1 or 2")
        root = Path(model_dir)
        self.labels = _tokens(root / "tokens.txt")
        graph = root / "model.int8.onnx"
        _verify(graph, MODEL_SHA256)

        import onnxruntime as ort

        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(
            str(graph), sess_options=options, providers=["CPUExecutionProvider"]
        )
        signal, length = self.session.get_inputs()
        if signal.type != "tensor(float)" or signal.shape[1] != MEL or length.type != "tensor(int64)":
            raise ValueError(f"unexpected graph inputs {signal} {length}")
        self._signal, self._length = signal.name, length.name

    def reset(self):
        """Each request starts a new CTC path. There is no persistent acoustic state."""

    def _forward(self, mel):
        n = mel.shape[1]
        outputs = self.session.run(None, {
            self._signal: mel[None, :, :],
            self._length: np.array([n], dtype=np.int64),
        })
        frames = (n + 3) // 4
        if outputs[0].shape != (1, frames, BLANK + 1):
            raise ValueError(f"unexpected CTC shape {outputs[0].shape}")
        if len(outputs) > 1 and int(outputs[1].item()) != frames:
            raise ValueError("unexpected CTC output length")
        return outputs[0][0]

    def decode(self, x) -> tuple[str, list[tuple[str, float]]]:
        """Accept one mono 16 kHz float32 utterance, no resampling or normalization."""
        mel = features(x)
        if not mel.size or not np.any(x):
            return "", []
        return _greedy(self._forward(mel), self.labels)
