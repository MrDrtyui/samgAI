"""Transient playback echo cancellation for conservative stop-command recovery."""

from collections import deque

import numpy as np


class EchoCanceller:
    """One instance per microphone stream. Supply mono float PCM and playback up to now.

    Adapt a small set of measured reflection delays. Freeze the fit when simultaneous
    speech cannot be explained by the playback. Keep only delays and gain coefficients.
    """

    def __init__(self, sample_rate=16000, tail_ms=300, paths=3):
        if sample_rate <= 0 or tail_ms < 0 or not 1 <= paths <= 6:
            raise ValueError("echo configuration")
        self.tail = round(sample_rate * tail_ms / 1000)
        self.paths = paths
        self.reset()

    def reset(self):
        self.delays = ()
        self.gains = ()
        self.cursor = None
        self.age = 0

    def _fit(self, mic, x):
        n = len(mic)
        prefix = np.cumsum(np.r_[0.0, x.astype("float64") ** 2])
        energy = prefix[n:] - prefix[:-n]
        residual = mic
        power = float(mic @ mic)
        columns = []
        delays = []
        for i in range(self.paths):
            remaining = float(residual @ residual)
            if remaining < n * 0.0015**2:
                break
            corr = np.correlate(x, residual, mode="valid")
            strength = np.abs(corr) / np.sqrt(np.maximum(energy, 1.0e-6) * remaining)
            pos = int(np.argmax(strength))
            if strength[pos] < (0.66 if not i else 0.55) or energy[pos] < n * 0.001**2:
                break
            delay = len(x) - n - pos
            if delay in delays:
                break
            columns.append(x[pos : pos + n])
            delays.append(delay)
            design = np.stack(columns, axis=1)
            gains = np.linalg.lstsq(design, mic, rcond=1.0e-5)[0]
            if np.max(np.abs(gains)) > 1.75:
                return None
            residual = mic - design @ gains
        if not columns or float(residual @ residual) > max(
            power * 0.045, n * 0.0025**2
        ):
            return None
        return tuple(delays), tuple(float(g) for g in gains), residual

    def process(self, microphone, playback):
        mic = np.asarray(microphone, dtype="float32")
        ref = np.asarray(playback, dtype="float32")
        if mic.ndim != 1 or ref.ndim != 1 or not len(mic):
            raise ValueError("mono PCM required")
        n = len(mic)
        if self.cursor is not None and abs(len(ref) - self.cursor - n) > n // 2:
            self.reset()
        self.cursor = len(ref)
        if not len(ref) or float(mic @ mic) < 1.0e-8:
            return mic.copy()
        x = ref[-self.tail - n :]
        if len(x) < self.tail + n:
            x = np.pad(x, (self.tail + n - len(x), 0))
        old = None
        power = float(mic @ mic)
        if self.delays:
            old = mic.copy()
            for delay, gain in zip(self.delays, self.gains, strict=True):
                end = len(x) - delay
                old -= np.float32(gain) * x[end - n : end]
            error = float(old @ old)
            if error < max(power * 0.015, n * 0.0025**2):
                self.age = 0
                return old
        match = self._fit(mic, x)
        if match is not None:
            self.delays, self.gains, result = match
            self.age = 0
            return result
        self.age += n
        if (
            old is not None
            and self.age <= self.tail * 6
            and float(old @ old) <= 1.15 * power
        ):
            return old
        # An unrelated reference must never inject speech into an otherwise quiet input.
        return mic.copy()


LIMIT = {"Стоп": 0.08, "Тоқта": 0.18}
LABELS = {"Стоп", "Тоқта", "Самгау", "Самғау"}
MIN_LOST_FRAMES = 2


class StopRecovery:
    """Capture one short backup utterance during playback.

    The primary path keeps its original PCM. The optional backup is local to one
    capture, disabled on invalid frame geometry, and used only by the matcher.
    """

    def __init__(self, gate):
        self.gate = gate
        self.canceller = EchoCanceller()
        self.lead = deque(maxlen=5)
        self.chunks = []
        self.lost = 0
        self.done = False

    def feed(self, frame, reference, rejected):
        if self.done:
            return
        if len(frame) != 800:
            self.done = True
            self.lost = 0
            return
        samples = self.canceller.process(frame, reference)
        count = self.gate.count
        self.done = self.gate.add(float(np.sqrt(np.mean(samples * samples))))
        if rejected and self.gate.count > count:
            self.lost += 1
        (self.chunks if self.gate.last else self.lead).append(samples)

    def eligible(self):
        return self.lost >= MIN_LOST_FRAMES and self.gate.valid()

    def match(self, detector):
        if self.done and self.eligible():
            pcm = np.concatenate([*self.lead, *self.chunks])
            label, distance = detector(pcm, LABELS)
            if label in LIMIT and distance <= LIMIT[label]:
                return label
        return ""
