"""Synthetic, CPU-only checks of v9 supervision and ACT slot alignment."""

import unittest

import numpy as np

from scripts.act.grasp_labels import APPROACH, HORIZON, STATIONARY, WIDTH, episode_labels
from scripts.act.task_labels import STAGES


class GraspLabelsTest(unittest.TestCase):
    @staticmethod
    def demo():
        n = 80
        stage = np.zeros(n, np.int16)
        for start, name in ((5, "align"), (10, "reach"), (31, "hold"), (46, "inner"),
                            (49, "lift"), (58, "lower"), (66, "release")):
            stage[start:] = STAGES.index(name)
        cmd = np.tile(np.array([.875, -.23, .53], np.float32), (n, 1))
        cmd[:24, 0] -= np.arange(24, 0, -1) * .003
        cmd[42:, 1] += .0001  # First inward command precedes measured movement.
        obs = cmd.copy()
        obs[:, 0] -= .0003
        obs[24:27, 0] -= .002
        grip = np.ones((n, 1), np.float32)
        grip[30:65] = 0
        return {"observation.end_position": obs, "action.end_pos": cmd,
                "action.end_ori": np.tile(np.eye(3, dtype=np.float32), (n, 1, 1, 1)),
                "action.gripper_command": grip,
                "observation.prev_gripper_command": np.roll(grip, 1, axis=0)}, stage

    def test_distinct_measured_and_commanded_targets(self):
        file, stage = self.demo()
        obs = file["observation.end_position"]
        labels = episode_labels(file, stage)
        self.assertEqual(labels.shape, (80, WIDTH))
        self.assertEqual(labels.dtype, np.float32)
        np.testing.assert_array_equal(np.flatnonzero(labels[:, 3]), np.arange(5, 31))
        np.testing.assert_array_equal(labels[5:31, :3], obs[30] - obs[5:31])
        self.assertTrue(np.all(labels[labels[:, 3] == 0, :3] == 0))
        np.testing.assert_array_equal(labels[30, 4:6], file["action.end_pos"][30, :2])
        self.assertNotEqual(obs[30, 0], labels[30, 4])
        np.testing.assert_array_equal(labels[30, -6:], [1, 0, 0, 0, 1, 0])

    def test_every_slot_includes_only_its_own_target(self):
        file, stage = self.demo()
        labels = episode_labels(file, stage)
        idx = np.arange(len(stage))[:, None] + np.arange(HORIZON)
        np.testing.assert_array_equal(labels[:, APPROACH], (idx >= 10) & (idx <= 30))
        np.testing.assert_array_equal(labels[:, STATIONARY], (idx >= 27) & (idx < 42))

    def test_first_lift_and_later_return_excluded(self):
        file, stage = self.demo()
        stage[46:49] = STAGES.index("lift")
        file["action.end_pos"][39, 2] += .00001
        labels = episode_labels(file, stage)
        np.testing.assert_array_equal(np.flatnonzero(labels[:, STATIONARY.start]), np.arange(27, 39))

    def test_shifted_previous_command_and_stage_rejected(self):
        file, stage = self.demo()
        file["observation.prev_gripper_command"][30] = 0
        with self.assertRaisesRegex(ValueError, "preceding command"):
            episode_labels(file, stage)
        file, stage = self.demo()
        stage[30] = STAGES.index("hold")
        with self.assertRaisesRegex(ValueError, "gripper edges"):
            episode_labels(file, stage)
