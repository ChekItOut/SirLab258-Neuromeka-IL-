"""Offline v8-b reference geometry, progress alignment and continuity checks."""

import unittest

import numpy as np

from scripts.act.residual_bank import BANK_SHAPE, GRID, SLOTS, continuity, episode_table
from scripts.act.task_labels import STAGES


def _sample():
    phases = [i for i, name in enumerate(STAGES) if name not in ("align", "inner", "transfer")]
    stage = np.repeat(phases, 8)
    progress = np.tile([0., 0., .2, .5, .5, .8, 1., 1.], len(phases))
    progress[-8:] = 1.
    t = np.arange(len(stage), dtype=float)
    xyz = np.stack([.1 + .001*t, .001*np.sin(t), np.full_like(t, .3)], axis=-1)
    target = xyz + [.0002, .0001, -.0003]
    c, s = np.cos(.002*t + .5), np.sin(.002*t + .5)
    obs = np.repeat(np.eye(3)[None], len(stage), axis=0)
    obs[:, 0, 0] = obs[:, 1, 1] = c
    obs[:, 0, 1], obs[:, 1, 0] = -s, s
    rotation = obs @ np.array([[1., 0., 0.], [0., .8, -.6], [0., .6, .8]])
    return stage, progress, xyz, obs, target, rotation


def _columns(matrix):
    return matrix[..., :2].swapaxes(-1, -2).reshape(*matrix.shape[:-2], 6)


class ResidualBankTest(unittest.TestCase):
    def test_slot_origin_and_rotation_convention(self):
        stage, progress, xyz, obs, target, rotation = _sample()
        bank = episode_table(stage, progress, xyz, obs, target, rotation)
        self.assertEqual(BANK_SHAPE, (135, 16, 33, 20, 9))
        self.assertEqual(bank.shape, BANK_SHAPE[1:])
        self.assertEqual(bank.dtype, np.float32)
        self.assertTrue(np.isfinite(bank).all())
        np.testing.assert_allclose(bank[0, 0, :, :3], target[:SLOTS] - xyz[0])
        expected = _columns(obs[0].T @ rotation[:SLOTS] - np.eye(3))
        np.testing.assert_allclose(bank[0, 0, :, 3:], expected, atol=1e-7)
        axes = (bank[..., 3:] + _columns(np.eye(3))).reshape(-1, 2, 3)
        np.testing.assert_allclose(axes @ axes.swapaxes(-1, -2),
                                   np.broadcast_to(np.eye(2), (len(axes), 2, 2)), atol=1e-6)

    def test_half_tick_join_and_missing_phases(self):
        sample = _sample()
        stage, _, xyz, _, target, _ = sample
        bank = episode_table(*sample)
        for name in ("align", "inner", "transfer"):
            self.assertFalse(bank[STAGES.index(name)].any())
        present = bank[np.unique(stage)]
        np.testing.assert_array_equal(present[:-1, -1], present[1:, 0])
        mid = .5 * ((target[7:7+SLOTS]-xyz[7]) + (target[8:8+SLOTS]-xyz[8]))
        np.testing.assert_allclose(bank[0, -1, :, :3], mid, atol=1e-8)

    def test_progress_plateaus_and_jumps(self):
        sample = _sample()
        stage, progress = sample[:2]
        jumps = continuity(episode_table(*sample), stage, progress)
        same_phase = np.diff(stage) == 0
        plateau = np.diff(progress)[same_phase] == 0
        for unit in ("mm", "deg"):
            for key in ("slot0", "slot19", "worst_slot"):
                seam = jumps[f"seam_{key}_{unit}"]
                self.assertEqual(len(seam), len(np.unique(stage))-1)
                self.assertEqual(seam.max(), 0.)
                inside = jumps[f"inside_{key}_{unit}"]
                self.assertEqual(inside[plateau].max(), 0.)
                self.assertTrue(np.isfinite(inside).all())
        self.assertLess(jumps["inside_worst_slot_mm"].max(), 6.)

    def test_terminal_hold(self):
        sample = _sample()
        _, _, xyz, obs, target, rotation = sample
        bank = episode_table(*sample)
        last = np.r_[target[-1]-xyz[-1], _columns(obs[-1].T @ rotation[-1] - np.eye(3))]
        np.testing.assert_allclose(bank[-1], np.broadcast_to(last, (GRID, SLOTS, 9)), atol=1e-7)

    def test_rejects_corruption(self):
        for col, index, bad in [(0, 0, -1), (1, 2, 1.5), (1, -1, .8), (2, (0, 0), np.nan),
                                (3, (0, 2, 2), -1.), (4, (0, 0), 300.), (5, (0, 1, 2), .5)]:
            sample = _sample()
            sample[col][index] = bad
            with self.assertRaises(ValueError):
                episode_table(*sample)
