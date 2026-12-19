"""Pure experimental echo filter checks. These are not new user-facing acceptance cases."""

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from experiments.echo import EchoCanceller


class EchoChecks(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(42)
        self.ref = self.rng.normal(0, 0.10, 32_000).astype("float32")
        self.near = np.zeros_like(self.ref)
        self.near[8_800:14_800] = self.rng.normal(0, 0.07, 6_000)

    def replay(self, paths):
        mic = self.near + sum(
            np.pad(gain * self.ref, (lag, 0))[: len(self.ref)] for gain, lag in paths
        )
        original = mic.copy()
        reference = self.ref.copy()
        filter_ = EchoCanceller()
        frames = []
        for i in range(0, len(mic), 800):
            frames.append(filter_.process(mic[i : i + 800], self.ref[: i + 800]))
        np.testing.assert_array_equal(mic, original)
        np.testing.assert_array_equal(reference, self.ref)
        self.assertFalse(
            any(isinstance(value, np.ndarray) for value in vars(filter_).values())
        )
        filter_.reset()
        self.assertFalse(filter_.gains or filter_.delays or filter_.cursor)
        return np.concatenate(frames)

    def test_first_frame_and_double_talk(self):
        np.testing.assert_allclose(self.replay([(0.43, 1241)]), self.near, atol=1.0e-5)

    def test_multiple_reflections(self):
        out = self.replay([(0.38, 1241), (0.14, 2371), (-0.09, 3028)])
        self.assertLess(float(np.sqrt(np.mean((out - self.near) ** 2))), 0.001)
        np.testing.assert_allclose(out[8800:14800], self.near[8800:14800], atol=1.0e-5)

    def test_no_reference_or_no_signal(self):
        filter_ = EchoCanceller()
        np.testing.assert_array_equal(filter_.process(self.ref, []), self.ref)
        silent = np.zeros(800, dtype="float32")
        np.testing.assert_array_equal(filter_.process(silent, self.ref), silent)

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            EchoCanceller(paths=0)
        with self.assertRaises(ValueError):
            EchoCanceller().process(self.ref.reshape(-1, 2), self.ref)


if __name__ == "__main__":
    unittest.main()
