"""CPU checks for causal projection and optical evidence across the IL series."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

try:
    import h5py
    from scripts.act.series_labels import _initial_handle, _project, _solve
except ModuleNotFoundError as error:
    if error.name not in ("cv2", "h5py"):
        raise
    raise unittest.SkipTest("Run with the ACT image environment") from error


WORK = Path(__file__).resolve().parents[1] / "tmp/act"
RAW = WORK / "datasets/d8972519492c/data/capstone_act_rgb"
POSES = WORK / "label-camera-audit-20261224/geometry/poses.npz"


class SeriesLabelsTest(unittest.TestCase):
    def test_projection_stays_in_current_prefix(self):
        data = dict(K=np.eye(3), rotation=np.repeat(np.eye(3)[None], 4, axis=0),
                    xyz=np.array([[2., 0., 1.], [8., 0., 1.], [5., 0., 1.], [9., 0., 1.]]),
                    tick=np.array([0, 1, 0, 1]), time=np.array([1., 2., 50., 51.]),
                    received=np.array([1.6, 1.5, 49.7, 54.]))
        pixels = _project(data, np.arange(4), np.zeros(10))
        np.testing.assert_allclose(pixels[:, 0], [2., 5., 5., 9.])

    @unittest.skipUnless((RAW / "86.h5").exists(), "Local IL snapshot missing")
    def test_initial_frame_evidence(self):
        for ep in (0, 61, 84, 86):
            with h5py.File(RAW / f"{ep}.h5", "r") as file:
                im = file["images.rgb.cam2"][0]
            anchor, restored = _initial_handle(im)
            self.assertEqual(restored, ep != 0)
            self.assertTrue(165 < anchor[1] < 180)
        with self.assertRaises(ValueError):
            _initial_handle(np.zeros_like(im))

    @unittest.skipUnless(POSES.exists(), "Local FK audit missing")
    def test_validation_points_cannot_change_projection_fit(self):
        with np.load(POSES) as raw:
            a = dict(raw)
        train = set(range(10)) - {1, 6}
        poses = []
        for ep in range(10):
            idx = np.flatnonzero(a["ep"] == ep)
            clock = a["times"][idx] - a["times"][idx[0], 0] + 120. * ep
            poses.append(dict(episode=a["ep"][idx], tick=a["t"][idx], time=clock[:, 0],
                              received=clock[:, 1], xyz=a["P"][idx], rotation=a["R"][idx],
                              train=np.full(len(idx), ep in train), valid=a["valid"][idx],
                              hand=a["hand"][idx].copy()))
        with TemporaryDirectory() as tmp:
            expected, fits = _solve(Path(tmp), poses, a["K"], train)
            for ep in (1, 6):
                poses[ep]["hand"] += 300.
            predictions, refit = _solve(Path(tmp), poses, a["K"], train)
        self.assertEqual(fits, refit)
        np.testing.assert_array_equal(np.vstack(expected), np.vstack(predictions))
