import unittest
from unittest.mock import patch

import numpy as np

from scripts.act.ik_precheck import IKTrial, LocalIK, _pose_values, rpy_matrix


MODEL = [dict(index=i, parent=i-1, type=0, alpha=a, theta0=t, a=x, d0=z)
         for i, (a, t, x, z) in enumerate(((0, 0, 0, 300), (90, 90, 0, 0), (0, 90, 450, 3.5),
                                         (90, 180, 0, 350), (90, 180, 0, 183), (90, 180, 0, 228)))]
LIMITS = dict(joint_lower_limits=[-175]*5+[-215], joint_upper_limits=[175]*5+[215])


class IKTests(unittest.TestCase):
    def setUp(self):
        self.ik = LocalIK(MODEL, LIMITS, IKTrial(150, 163, 20))
        self.q = np.array([-10.71, -20.91, -120.74, 162., -52.40, 9.43])

    def pose(self, q):
        p, r, _ = self.ik._fk(np.deg2rad(q))
        return _pose_values(p, r)

    def test_outward_is_scaled_inward_passes_and_all_joint_limits_apply(self):
        for start in (162., 163., 165.90562):
            self.q[3] = start
            base = self.pose(self.q)
            for step in (.6, -.6):
                goal = self.q.copy()
                goal[3] += step
                raw = self.pose(goal)
                target, info = self.ik.adjust(self.q, base, base, raw, .05)
                if step < 0:
                    np.testing.assert_array_equal(target, raw)
                else:
                    self.assertLess(info["fraction"], 1)
                    self.assertLessEqual(info["predicted_joints_deg"][3], max(start, 163)+1e-6)
                    if start >= 163:
                        np.testing.assert_array_equal(target, base)
                    else:
                        self.assertGreater(info["fraction"], 0)
                        np.testing.assert_allclose(target[:3], base[:3]+info["fraction"]*(raw[:3]-base[:3]))
                        p, r, _ = self.ik._fk(np.deg2rad(info["predicted_joints_deg"]))
                        np.testing.assert_allclose(rpy_matrix(np.deg2rad(target[3:])), r, atol=1e-7)
        self.q[3] = 100
        self.q[0] = 174.9
        goal = self.q.copy()
        goal[0] += .5
        base = self.pose(self.q)
        _, info = self.ik.adjust(self.q, base, base, self.pose(goal), .05)
        self.assertTrue(0 < info["fraction"] < 1)
        self.assertEqual(info["limit"], "joint_1_limit")
        self.assertLessEqual(info["predicted_joints_deg"][0], 175.)

    def test_deadline_invalid_measurement_and_singularity_withhold_result(self):
        base = self.pose(self.q)
        with patch("scripts.act.ik_precheck.monotonic", side_effect=[0., .025]):
            with self.assertRaises(TimeoutError):
                self.ik.adjust(self.q, base, base, base, .05)
        with self.assertRaises(ValueError):
            self.ik.adjust(self.q, np.full(6, np.nan), base, base, .05)
        singular = np.zeros(6)
        pose = self.pose(singular)
        with self.assertRaisesRegex(ValueError, "singular"):
            self.ik.adjust(singular, pose, pose, pose, .05)
