"""No neural model, network, or other ASR package needed for these checks."""
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from giga import Giga, _greedy, _tokens, features


def reference_dft(pcm):
    """Independent slow double-precision DFT and triangular integration in hertz."""
    n = np.arange(320, dtype=np.float64)
    dft = np.exp(-2j * np.pi / 320 * np.outer(np.arange(161), n))
    window = 0.5 - 0.5 * np.cos(2 * math.pi * n / 320)
    edges = [700 * math.expm1(i * math.log1p(8000 / 700) / 65) for i in range(66)]
    bins = []
    for l, c, r in zip(edges, edges[1:], edges[2:]):
        weights = []
        for f in range(0, 8001, 50):
            if l < f < r:
                weights.append((f // 50, (f - l) / (c - l) if f <= c else (r - f) / (r - c)))
        bins.append(weights)
    out = []
    for start in range(0, len(pcm) - 319, 160):
        power = np.abs(dft @ (pcm[start:start + 320] * window)) ** 2
        out.append([math.log(max(1e-9, min(1e9, sum(power[j] * w for j, w in bin_))))
                    for bin_ in bins])
    return np.array(out).T


def comparison():
    pcm = np.random.default_rng(164).uniform(-0.2, 0.2, 4131)
    pcm += 0.34 * np.sin(2 * np.pi * 565 * np.arange(pcm.size) / 16000)
    pcm = pcm.astype(np.float32)
    diff = features(pcm) - reference_dft(pcm)
    return {"mse": float(np.mean(diff**2)), "max_error": float(np.abs(diff).max()),
            "elements": diff.size}


class TestFeatures(unittest.TestCase):
    def test_numerical_error(self):
        checks = comparison()
        self.assertLess(checks["mse"], 1e-10)
        self.assertLess(checks["max_error"], 2e-5)

    def test_lengths_log_floor_and_no_padding(self):
        for samples, frames in [(0, 0), (159, 0), (319, 0), (320, 1), (479, 1),
                                (480, 2), (16000, 99), (16001, 99), (480000, 2999)]:
            mel = features(np.zeros(samples, dtype=np.float32))
            self.assertEqual(mel.shape, (64, frames))
            self.assertEqual(mel.dtype, np.float32)
            self.assertTrue(mel.flags.c_contiguous)
            np.testing.assert_allclose(mel, math.log(1e-9), atol=2e-6)
        pcm = np.linspace(-1, 1, 479, dtype=np.float32)
        np.testing.assert_array_equal(features(pcm[:320]), features(pcm))

    def test_reject_invalid_pcm(self):
        for bad in (np.zeros((2, 400)), np.array([0], dtype=np.int16),
                    np.array([np.inf]), np.array([1.0001]), np.array([np.nan])):
            with self.assertRaises(ValueError):
                features(bad)

    def test_too_short_and_silence(self):
        model = Giga.__new__(Giga)
        for pcm in (np.zeros(0), np.ones(319), np.zeros(8000)):
            model.reset()
            self.assertEqual(model.decode(pcm), ("", []))

    def test_threads(self):
        for bad in (0, -1, 3, True, 1.0):
            with self.assertRaisesRegex(ValueError, "threads"):
                Giga(".", threads=bad)


class TestCTC(unittest.TestCase):
    # Synthetic labels avoid depending on the real alphabet or model files.
    labels = (" ", "о", "н", "е", "д", "і", "к") + ("x",) * 63 + ("<blk>",)

    def test_blank_and_repetitions(self):
        ids = [0, 70, 1, 1, 2, 70, 2, 0, 0, 3, 6, 5, 70]
        logits = np.full((len(ids), 71), -1e3, dtype=np.float32)
        logits[np.arange(len(ids)), ids] = 1e3
        for t, p in [(1, .55), (3, .72), (6, .81), (7, .52), (10, .9), (12, .56)]:
            logits[t, ids[t]] = np.log(p)
            logits[t, 42] = np.log(1 - p)
        text, words = _greedy(logits, self.labels)
        self.assertEqual(text, "онн екі")
        self.assertEqual([w for w, _ in words], ["онн", "екі"])
        np.testing.assert_allclose([v for _, v in words], [.72, .9])
        self.assertEqual(_greedy(logits[:2], self.labels), ("", []))
        self.assertEqual(_greedy(logits[2:5], self.labels)[0], "он")
        self.assertEqual(_greedy(logits[:0], self.labels), ("", []))

    def test_corrupt_scores(self):
        for bad in (np.full((10, 71), np.nan), np.zeros((10, 70)), np.zeros((1, 2, 71))):
            with self.assertRaises(ValueError):
                _greedy(bad, self.labels)

    def test_fail_before_using_invalid_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tokens.txt"
            path.write_text("  0\n<blk> 1\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "SHA256"):
                _tokens(path)


if __name__ == "__main__":
    print(comparison())
    unittest.main()
