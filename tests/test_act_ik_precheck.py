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


class JointTeleopTests(unittest.TestCase):
    def setUp(self):
        from scripts.act.joint_teleop import JointTeleop

        self.ik = JointTeleop(MODEL, LIMITS)
        # record-check.hsnNPxKf frame 1: offline GA12 ForwardKinematics response.
        self.q = np.array([-44.06657, 21.526667, -137.10506, 114.03988, -49.61132, 55.97208])
        self.sdk = np.array([333.76273, -3.4566042, 416.77856, 90.740395, -90.50932, 89.268196])

    def test_recorded_sdk_pose_and_reference_chart_at_gimbal_lock(self):
        pose = self.ik.pose(self.q, reference_tcp=self.sdk)
        np.testing.assert_allclose(pose, self.sdk, atol=.0003)
        for pitch in (-90., 90.):
            reference = np.array([2., 3., 4., 420., pitch, -185.])
            rotation = rpy_matrix(np.deg2rad(reference[3:]))
            emitted = _pose_values(reference[:3]/1000., rotation, reference)
            np.testing.assert_allclose(emitted, reference, atol=1e-9)

    def test_posture_uses_remaining_motion_only_during_translation(self):
        from scripts.act.joint_teleop import IncrementalJointQP, _rotate, _rotvec

        model = IncrementalJointQP(MODEL, LIMITS, max_translation_mm=10., max_rotation_deg=1.4325)
        q = self.q
        start = model.pose(q)
        r0 = rpy_matrix(np.deg2rad(start[3:]))
        desired = _rotate(np.deg2rad([4., 0., 0.])) @ r0
        goal = _pose_values((start[:3] + [1., 0., 0.])/1000., desired)
        kwargs = dict(measured_q_deg=q, measured_tcp_mm_deg=start, translation_active=True,
                      rotation_step_rad=np.zeros(3))
        _, primary = model.command(q, goal, posture=False, **kwargs)
        _, assisted = model.command(q, goal, **kwargs)
        self.assertGreater(primary[0] - start[0], .9)
        np.testing.assert_allclose(assisted[:3], primary[:3], rtol=0, atol=.001)
        def tilt_error(pose):
            return np.linalg.norm(_rotvec(desired @ rpy_matrix(np.deg2rad(pose[3:])).T)[:2])
        self.assertLess(tilt_error(assisted), tilt_error(primary))

        # Explicit opposite roll overrides the stored orientation even while translating.
        kwargs["rotation_step_rad"] = np.deg2rad([-.4, 0., 0.])
        primary_q, both = model.command(q, goal, posture=False, **kwargs)
        joint, _ = model.command(q, goal, **kwargs)
        np.testing.assert_array_equal(joint, primary_q)
        self.assertLess(_rotvec(rpy_matrix(np.deg2rad(both[3:])) @ r0.T)[0], 0)
        kwargs["translation_active"] = False
        _, turn = model.command(q, goal, **kwargs)
        np.testing.assert_allclose(turn[:3], start[:3], rtol=0, atol=.001)

    def test_mixed_xyz_rotation_and_neutral_on_the_same_branch(self):
        pose = self.ik.pose(self.q, self.sdk)
        np.testing.assert_array_equal(self.ik.solve(self.q, pose), self.q)
        joint = self.q.copy()
        for _ in range(10):
            goal = pose + np.array([.2, .6, .1, .3, -.1, .2])
            result = self.ik.solve(joint, goal)
            got = self.ik.pose(result, goal)
            np.testing.assert_allclose(got[:3], goal[:3], atol=3e-6)
            np.testing.assert_allclose(rpy_matrix(np.deg2rad(got[3:])),
                                       rpy_matrix(np.deg2rad(goal[3:])), atol=3e-9)
            self.assertLess(np.max(np.abs(result-joint)), 1.)
            joint, pose = result, goal

    def test_wrist_near_observed_stall_and_registered_joint_limit(self):
        self.q[3] = 165.906
        desired = self.q.copy()
        desired[3] += .3
        np.testing.assert_allclose(self.ik.solve(self.q, self.ik.pose(desired)), desired, atol=1e-6)
        self.q[3] = 174.99
        desired[3] = 175.
        np.testing.assert_allclose(self.ik.solve(self.q, self.ik.pose(desired)), desired, atol=1e-6)
        desired[3] = 175.1
        with self.assertRaisesRegex(ValueError, "joint limits"):
            self.ik.solve(self.q, self.ik.pose(desired))

    def test_recorded_yaw_turn_exhausts_seed_branch(self):
        # tracking-stall.9e0cttqb frames 998–999. At fixed XYZ the local
        # inverse branch folds halfway through the last 0.48-degree yaw step.
        seed = np.array([26.47319, 6.90441, -91.15328, 138.71548, 7.62638, 41.53970])
        goal = np.array([426.59796, 339.85388, 661.6961, -89.37186, -89.49204, -68.69675059])
        partial = goal.copy()
        partial[5] -= .48164308 / 2
        result = self.ik.solve(seed, partial)
        np.testing.assert_allclose(self.ik.pose(result, partial), partial, atol=1e-5)
        from scripts.act.joint_teleop import NoContinuousIK

        with self.assertRaises(NoContinuousIK):
            self.ik.solve(seed, goal)
        for bad in (np.full(6, np.nan), [600.] * 6):
            with self.assertRaises(ValueError) as raised:
                self.ik.solve(bad, goal)
            self.assertNotIsInstance(raised.exception, NoContinuousIK)
