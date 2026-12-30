"""CPU-only v7 teacher-label checks, no robot or local archives required."""

import unittest

import numpy as np

from scripts.act.task_labels import STAGES, _boundaries, _progress, _targets


class TaskLabelsTest(unittest.TestCase):
    @staticmethod
    def _demo(optional):
        events = dict(approach=5, entry=20, close=30, lift10=48, lift50=53,
                      back50=65, exit700=70, turn_start=90, turn_end=110,
                      desk700=130, descend10=150, open=160, down3=170,
                      withdraw50=185, settle=200)
        lateral, inner, transfer = (100, -50, 300) if optional else (10, 0, 8)
        n = 210
        frame = np.arange(n)
        x = np.interp(frame, [0, 5, 10, 15, 20, 30, 60, 65, 70, 80, 133, 145],
                      [300, 500, 570, 570, 700, 850, 850, 800, 700, 450, 450, 550])
        y = np.interp(frame, [0, 10, 15, 38, 44, 80, 90, 110, 130, 180, 185, 200],
                      [0, 0, lateral, lateral, lateral + inner, lateral + inner,
                       lateral + inner + transfer, lateral + inner + transfer, 700, 700, 650, 400])
        z = np.interp(frame, [0, 16, 20, 45, 48, 53, 58, 147, 150, 160, 169, 170, 179],
                      [450, 450, 525, 525, 535, 575, 675, 675, 665, 540, 540, 537, 515])
        return np.stack((x, y, z), axis=1), events

    def test_optional_paths_and_command_timing(self):
        for optional in (True, False):
            xyz, events = self._demo(optional)
            starts = _boundaries(xyz, events, "-Y" if optional else "straight")
            self.assertEqual(starts["hold"], events["close"] + 1)
            self.assertEqual(starts["release"], events["open"] + 1)
            skipped = set() if optional else {"align", "inner", "transfer"}
            self.assertEqual(tuple(starts), tuple(k for k in STAGES if k not in skipped))
            self.assertTrue(starts["lift"] < starts["withdraw"] < starts["rotate"])
            self.assertTrue(starts["down"] < starts["exit"] < starts["complete"])

    def test_inconsistent_shift_and_unstable_finish_rejected(self):
        xyz, events = self._demo(True)
        with self.assertRaisesRegex(ValueError, "Unexpected inward"):
            _boundaries(xyz, events, "straight")
        xyz[-4, 0] += 2
        with self.assertRaisesRegex(ValueError, "Unstable terminal"):
            _boundaries(xyz, events, "-Y")

    def test_progress_is_local_and_geometric(self):
        xyz = np.zeros((4, 3))
        xyz[:, 1] = [0, 5, 5, 20]
        times = np.array([2, 4, 6, 7])
        np.testing.assert_allclose(_progress("lift", xyz, None, times), [0, .25, .25, 1])
        np.testing.assert_allclose(_progress("hold", xyz, None, times), [0, .4, .8, 1])
        angle = np.deg2rad([0, 30, 29, 90])
        c, s = np.cos(angle), np.sin(angle)
        r = np.tile(np.eye(3), (4, 1, 1))
        r[:, 0, 0], r[:, 1, 1], r[:, 0, 1], r[:, 1, 0] = c, c, -s, s
        np.testing.assert_allclose(_progress("rotate", xyz, r, times), [0, 1/3, 1/3, 1])

    def test_terminal_and_ambiguity_masks(self):
        starts = {"hold": 0, "exit": 12, "complete": 24}
        times = np.arange(32)
        xyz = np.repeat(times[:, None], 3, axis=1)
        labels = _targets(starts, xyz, xyz, times)
        np.testing.assert_array_equal(labels["done"], times >= 24)
        np.testing.assert_allclose(labels["weight"][9:15], [.75, .5, .25, .25, .5, .75])
        np.testing.assert_allclose(labels["progress_weight"][[4, 17, 30]], [.2, 1, 0])
        self.assertTrue(all(arr.shape == (32,) and np.isfinite(arr).all()
                            for arr in labels.values()))
