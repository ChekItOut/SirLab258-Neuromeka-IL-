"""Offline reference bank contract for v8-a. No archive or hardware needed."""

import unittest

import numpy as np

from scripts.act.reference_bank import GRID, WAYPOINT, _frames, _jumps, episode_table
from scripts.act.task_labels import STAGES


def _sample():
    phases = [j for j, s in enumerate(STAGES) if s not in ("align", "transfer", "inner")]
    stage = np.repeat(phases, 8)
    progress = np.tile([0., 0., .2, .5, .5, .8, 1., 1.], len(phases))
    progress[-8:] = 1.
    n = len(stage)
    xyz = np.column_stack((np.arange(n) / 1000, np.zeros((n, 2))))
    target = xyz + .0002
    angles = np.arange(n) / 500
    cos, sin = np.cos(angles), np.sin(angles)
    rotation = np.repeat(np.eye(3)[None], n, axis=0)
    rotation[:, 0, 0] = rotation[:, 1, 1] = cos
    rotation[:, 1, 0] = sin
    rotation[:, 0, 1] = -sin
    return stage, progress, xyz, rotation, target, rotation.copy()


def _basis(rotation):
    return rotation[:, :2].T.flatten()


class ReferenceBankTest(unittest.TestCase):
    def test_offsets_orientation_and_terminal_clip(self):
        stage, progress, xyz, obs, target, rot = _sample()
        bank = episode_table(stage, progress, xyz, obs, target, rot)
        self.assertEqual(bank.shape, (len(STAGES), 33, 28))
        self.assertEqual(bank.dtype, np.float32)
        self.assertTrue(np.isfinite(bank).all())
        np.testing.assert_allclose(bank[0, 0, 19:22], target[WAYPOINT])
        np.testing.assert_allclose(bank[0, 0, 22:], _basis(rot[WAYPOINT]))
        np.testing.assert_allclose(bank[0, -1, 19:22], target[WAYPOINT+7:WAYPOINT+9].mean(0))
        for start in (0, 8, 16):
            i = stage[start]
            row = bank[i, 0]
            self.assertEqual(row[0], 1)
            np.testing.assert_allclose(row[1:4], xyz[start])
            np.testing.assert_allclose(row[4:13].reshape(3, 3), target[start + np.array([4, 9, 19])] - xyz[start])
            np.testing.assert_allclose(row[13:19], _basis(obs[start].T @ rot[start+19] - np.eye(3)), atol=1e-7)
        np.testing.assert_allclose(bank[-1], np.repeat(bank[-1, -1:], GRID, axis=0))
        np.testing.assert_allclose(bank[-1, 0, 4:13], np.tile(target[-1] - xyz[-1], 3))
        np.testing.assert_allclose(bank[-1, 0, 19:22], target[-1])
        np.testing.assert_allclose(bank[-1, 0, 22:], _basis(rot[-1]), atol=1e-7)

    def test_optional_stages_seams_and_rotation(self):
        values = _sample()
        stage, progress = values[:2]
        bank = episode_table(*values)
        for i in [1, 4, 7]:
            self.assertFalse(bank[i].any())
        valid = bank[np.unique(stage)]
        np.testing.assert_allclose(valid[:-1, -1, 19:], valid[1:, 0, 19:], atol=1e-7)
        jumps = _jumps(bank, stage, progress)
        self.assertLess(jumps["waypoint_boundary_mm"].max(), 1e-5)
        for mat in (valid[..., 22:], valid[..., 13:19] + _basis(np.eye(3))):
            bases = mat.reshape(-1, 2, 3)
            np.testing.assert_allclose(bases @ bases.swapaxes(-1, -2),
                                       np.broadcast_to(np.eye(2), (len(bases), 2, 2)), atol=1e-6)

    def test_plateau_midpoints_and_endpoints(self):
        t = _frames(np.array([0., 0., .1, .5, .5, .5, 1., 1.]))
        np.testing.assert_array_equal(t[[0, GRID//2, -1]], [0., 4., 7.])
        self.assertTrue(np.all(np.diff(t) > 0))

    def test_long_terminal_hold(self):
        values = tuple(np.concatenate([x, np.repeat(x[-1:], 95, axis=0)]) for x in _sample())
        table = episode_table(*values)
        np.testing.assert_allclose(table[-2, -1, 19:], table[-1, 0, 19:])

    def test_rejects_bad_inputs(self):
        for column, index, value in [(0, 0, 12), (0, 0, -1), (1, 2, 1.2),
                                     (2, (0, 0), np.nan), (3, (0, 0, 0), -1),
                                     (4, (0, 0), 550.), (5, (1, 0, 2), .2)]:
            data = _sample()
            data[column][index] = value
            with self.assertRaises(ValueError):
                episode_table(*data)
