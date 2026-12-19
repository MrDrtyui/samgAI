"""Experimental stop-only path. It never transcribes or overrides a main-path decision."""

from collections import deque

import numpy as np

from experiments.echo import EchoCanceller
from speech import Gate, echo

# Development cutoffs selected on echo-eval before recording additional controls.
LIMIT = {"Стоп": 0.08, "Тоқта": 0.18}
LABELS = {"Стоп", "Тоқта", "Самгау", "Самғау"}
MIN_LOST_FRAMES = 2


class StopRecovery:
    """One instance per playback stream. A proposal must still be checked by the caller."""

    def __init__(self, detector):
        self.detector = detector
        self.canceller = EchoCanceller()
        self.reset()

    def reset(self):
        self.canceller.reset()
        self._restart()

    def _restart(self):
        self.gate = Gate(7, 80, 120)
        self.lead = deque(maxlen=5)
        self.chunks = []
        self.lost = 0

    def feed(self, frame, reference, rejected=None):
        """Call *before* applying the existing echo mask. Do not pass output to ASR."""
        if len(frame) != 800:
            raise ValueError("50 ms at 16 kHz")
        if rejected is None:
            rejected = echo(frame, reference)
        samples = self.canceller.process(frame, reference)
        count = self.gate.count
        done = self.gate.add(float(np.sqrt(np.mean(samples * samples))))
        if rejected and self.gate.count > count:
            self.lost += 1
        (self.chunks if self.gate.last else self.lead).append(samples)
        if not done:
            return None
        result = None
        if self.gate.valid() and self.lost >= MIN_LOST_FRAMES:
            pcm = np.concatenate([*self.lead, *self.chunks])
            label, distance = self.detector.match(pcm, LABELS)
            if label in LIMIT and distance <= LIMIT[label]:
                result = {
                    "label": label,
                    "distance": float(distance),
                    "lost": self.lost,
                }
        self._restart()
        return result
