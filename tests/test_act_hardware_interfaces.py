import ast
from collections import deque
from copy import deepcopy
import importlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import h5py
import numpy as np
import torch
from torchvision.transforms import Resize
import yaml

from scripts.act.integration import bind_local_mark7_policy, create_xbox_scheduler
from scripts.act.mark7 import BASE_PRESETS, Mark7Client, SerialTransport, build_packet
from scripts.act.xbox import EvdevXbox, OperatorRequest, TrackingLimit, XboxDevice, XboxSample, rpy_matrix


NEUTRAL = (0.0,) * 7
POSE = [100.0, 200.0, 300.0, 0.0, 0.0, 0.0]
EVDEV_CODES = (
    "ABS_X", "ABS_Y", "ABS_Z", "ABS_RZ", "ABS_RX", "ABS_HAT0X", "ABS_HAT0Y",
    "BTN_START", "BTN_SOUTH", "BTN_EAST", "KEY_RECORD", "BTN_SELECT", "BTN_Y", "BTN_TL", "BTN_TR",
    "BTN_X",
    "EV_ABS", "EV_KEY", "EV_SYN", "SYN_DROPPED",
)


class FakeInput:
    def __init__(self):
        self.sample = XboxSample(1.0, NEUTRAL)
        self.closed = 0

    def close(self):
        self.closed += 1

    def read(self):
        if isinstance(self.sample, Exception):
            raise self.sample
        return self.sample


def xbox_for(source):
    device = XboxDevice(source, control_dt=0.05, max_pos_speed=0.1, max_rot_speed=0.5,
                        speed_level=10, clock=lambda: 1.0)
    device.set_motion_permitted(True)
    return device


class XboxTests(unittest.TestCase):
    def setUp(self):
        self.source = FakeInput()
        self.xbox = xbox_for(self.source)

    def poll(self, axes=NEUTRAL, pose=POSE, timestamp=1.0, **buttons):
        self.source.sample = XboxSample(timestamp, axes, **buttons)
        return self.xbox.get_input(robot_pose=pose)

    def start(self, pose=POSE):
        self.xbox.set_motion_permitted(True)
        self.poll(pose=pose)
        self.assertTrue(self.poll(pose=pose, record=True)["button"])
        self.xbox.reset()
        self.assertTrue(self.xbox.get_input(robot_pose=pose)["button"])

    def test_neutral_deadzone_and_hold(self):
        self.assertEqual(self.poll(), dict(control=POSE, button=False, trigger=0.0, valid=True))
        self.start()
        self.assertEqual(self.poll((0.05, 0.05, 0.03, 0.03, 0.05, 0, 0))["control"], POSE)
        moved = self.poll((0, -1, 0, 0, 0, 0, 0))["control"]
        self.assertEqual(self.poll(pose=[0] * 6)["control"], moved)

    def test_measured_translation_latches_release_even_during_rotation(self):
        self.xbox.translation_reference = "measured_tcp"
        self.xbox.tracking_limit = TrackingLimit(15, 35, 3, 10)
        self.start()
        forward = (0, -1, 0, 0, 0, 0, 0)
        self.assertEqual(self.poll(forward)["control"], [105., *POSE[1:]])
        measured = [101., 201., 299., 1., 2., 3.]
        moved = self.poll(forward, pose=measured)["control"]
        self.assertEqual(moved, [106., 201., 299., 0., 0., 0.])
        release = [102., 201., 300., 1., 2., 3.]
        rotated = self.poll((0, 0, 0, 0, 0, 1, 0), pose=release)["control"]
        self.assertEqual(rotated[:3], release[:3])
        self.assertGreater(rotated[3], 0)
        self.assertEqual(self.poll(pose=measured)["control"], rotated)
        self.assertEqual(self.poll(forward, pose=measured)["control"], moved[:3] + rotated[3:])
        self.xbox.reset()
        self.start()
        self.assertEqual(self.poll(pose=measured)["control"], POSE)

    def test_rejected_joint_increment_restores_acked_pose_and_allows_next_input(self):
        self.xbox.translation_reference = "measured_tcp"
        self.xbox.tracking_limit = TrackingLimit(15, 35, 3, 10)
        self.start()
        # Previously ACKed nonzero tilt. Distinguish float32 FK and the prior Xbox request.
        first = self.poll((0, 0, 0, 0, 0, 1, 0))["control"]
        ack = np.array(first) + [.00003, 0., 0., 0., 0., .00002]
        observed = ack + [-2., .1, .1, .1, .1, -.05]
        for _ in range(4):
            rejected = self.poll((0, -1, 0, 0, -1, 0, 1), pose=observed)["control"]
            self.assertGreater(rejected[0], ack[0])
            self.assertGreater(rejected[4], ack[4])
            self.xbox.reject_motion(ack)
            self.assertEqual(self.xbox.measured_translation_step_mm, 0.)
            np.testing.assert_array_equal(self.xbox.last_acked_xyz, ack[:3])
        # Releasing a rejected translation must not follow late noisy observation.
        np.testing.assert_allclose(self.poll(pose=observed)["control"], ack, atol=1e-7)
        reverse = self.poll((0, 1, 0, 0, 0, 0, 0), pose=ack)["control"]
        self.assertLess(reverse[0], ack[0])
        np.testing.assert_allclose(reverse[3:], ack[3:], atol=1e-7)
        self.assertTrue(self.xbox.recording_active)
        self.assertTrue(self.xbox.motion_permitted)

    def test_qp_manual_turn_uses_the_ack_pose_once_and_preserves_the_tracking_limit(self):
        self.xbox.tracking_limit = TrackingLimit(15, 35, 3, 10)
        self.start()
        measured = [*POSE[:5], 20.]
        self.xbox.last_acked_rpy = np.array(measured[3:])
        negative_yaw = (0., 0., 0., 0., 1., 0., 0.)
        angle = np.rad2deg(self.xbox.rotation_speed * self.xbox.control_dt)
        first = self.poll(negative_yaw, pose=measured)["control"]
        self.assertAlmostEqual(first[5], 20. - angle, places=4)
        self.assertTrue(self.xbox.rotation_rebased)
        second = self.poll(negative_yaw, pose=measured)["control"]
        self.assertAlmostEqual(second[5], 20. - 2 * angle, places=4)
        self.assertFalse(self.xbox.rotation_rebased)
        self.poll(pose=measured)
        # The last ACK is now substantially ahead of the feedback. A new outward turn still
        # encounters the original tracking limit and cannot invoke the secondary task.
        positive_yaw = (0., 0., 0., 0., -1., 0., 0.)
        blocked = self.poll(positive_yaw, pose=POSE)["control"]
        self.assertAlmostEqual(blocked[5], 20., places=4)
        self.assertTrue(self.xbox.rotation_requested)
        self.assertFalse(self.xbox.rotation_step_active)

    def test_6_individual_axes_and_trigger_signs(self):
        cases = [(1, -1, 0, 5), (0, -1, 1, 5), (2, 1, 2, 5), (3, 1, 2, -5),
                 (5, 1, 3, np.rad2deg(0.025)), (6, 1, 4, np.rad2deg(0.025)),
                 (4, -1, 5, np.rad2deg(0.025))]
        for index, value, component, delta in cases:
            with self.subTest(axis=index):
                self.xbox.reset()
                self.start()
                axes = list(NEUTRAL)
                axes[index] = value
                expected = np.array(POSE)
                expected[component] += delta
                np.testing.assert_allclose(self.poll(axes)["control"], expected, atol=1e-5)

    def test_combined_vector_caps_and_nonzero_start_pose(self):
        pose = [110.0, 210.0, 310.0, 30.0, 0.0, 0.0]
        self.start(pose)
        result = self.poll((1, -1, 1, 0, -1, 1, 1), pose=pose)["control"]
        self.assertAlmostEqual(np.linalg.norm(np.array(result[:3]) - pose[:3]), 5.0)
        np.testing.assert_allclose(np.array(result[3:]) - pose[3:], np.rad2deg(0.025) / np.sqrt(3), atol=1e-5)

    def test_joint_actions_follow_xbox_xyz_all_rotations_and_hold_user_tilt(self):
        from scripts.act.joint_teleop import JointTeleop
        from test_act_ik_precheck import LIMITS, MODEL
        from tools.diagnostics.release_trace import _pose_delta

        arm = JointTeleop(MODEL, LIMITS)
        q = np.array([43.85, 22.96, -137.34, 66.74, 48.94, 123.71])
        measured = arm.pose(q)
        self.xbox.translation_reference = "measured_tcp"
        self.xbox.max_target_step_mm = self.xbox.max_pos_speed * self.xbox.control_dt * 1000.
        self.start(measured)
        initial = measured
        # Roll, pitch, yaw, then translate on three axes without a rotation input.
        for axis in (5, 6, 4, 1, 0, 2):
            axes = list(NEUTRAL)
            axes[axis] = .5 if axis not in (5, 6) else 1.
            request = self.poll(axes, pose=measured)["control"]
            q, measured = arm.command(q, request)
            self.xbox.last_acked_xyz = measured[:3]
            pos_error, rot_error = _pose_delta(request, measured)
            self.assertLess(pos_error, .001)
            self.assertLess(rot_error, .001)
            if axis == 4:
                tilted = measured.copy()
                self.assertGreater(_pose_delta(initial, tilted)[1], .2)
            if axis in (1, 0, 2):
                self.assertLess(_pose_delta(tilted, measured)[1], .001)
        for _ in range(3):
            neutral = self.poll(pose=measured)["control"]
            q_next, held = arm.command(q, neutral)
            np.testing.assert_allclose(q_next, q, atol=.0001, rtol=0.)
            self.assertLess(_pose_delta(held, tilted)[1], .001)
            q, measured = q_next, held

    def test_compound_rotation_stays_within_budget_after_accumulating_pitch(self):
        self.xbox.max_pos_speed = 0.2
        self.start()
        for _ in range(42):
            previous = self.poll((0, 0, 0, 0, 0, 0, -1))["control"]
        target = self.poll((0, -1, 0, 0, -1, 1, 0))["control"]
        relative = rpy_matrix(np.deg2rad(previous[3:])).T @ rpy_matrix(np.deg2rad(target[3:]))
        angle = np.arccos(np.clip((np.trace(relative) - 1) / 2, -1, 1))
        self.assertLessEqual(angle, 0.025 + 1e-9)
        self.assertAlmostEqual(angle, 0.025)
        self.assertAlmostEqual(target[0] - previous[0], 10.0)
        self.assertEqual(self.poll()["control"], target)

    def test_tracking_limit_keeps_small_error_and_equivalent_euler_input(self):
        pose = [*POSE[:3], 90.65, -90.5, 89.36]
        measured = [*POSE[:3], -89.35, -89.5, -90.64]
        axes = (0, -1, 1, 0, -1, 1, 0)
        self.start(pose)
        expected = self.poll(axes, pose=measured)["control"]
        self.xbox.reset()
        self.start(pose)
        self.xbox.tracking_limit = TrackingLimit(15, 35, 3, 10)
        self.assertEqual(self.poll(axes, pose=measured)["control"], expected)

    def test_tracking_limit_does_not_bank_steps_and_leaves_correction_available(self):
        self.xbox.max_pos_speed = 0.2
        self.xbox.tracking_limit = TrackingLimit(15, 35, 3, 10)
        forward = (0, -1, 0, 0, 0, 0, 0)
        reverse = (0, 1, 0, 0, 0, 0, 0)
        self.start()
        goals = np.array([self.poll(forward)["control"][0] for _ in range(24)])
        self.assertEqual(goals[0], 110.)
        self.assertTrue(np.all(np.diff(goals) >= 0))
        self.assertGreater(goals[-1], 130.)
        self.assertLessEqual(goals[-1], 135.00001)
        measured = [65., *POSE[1:]]
        self.assertEqual(self.poll(forward, pose=measured)["control"][0], goals[-1])
        self.assertEqual(self.poll(pose=measured)["control"][0], goals[-1])
        self.assertAlmostEqual(self.poll(reverse, pose=measured)["control"][0], goals[-1] - 10.)

    def test_tracking_limit_transitions_smoothly_with_error(self):
        self.xbox.max_pos_speed = 0.2
        self.xbox.tracking_limit = TrackingLimit(15, 35, 3, 10)
        steps = []
        for error_mm in range(10, 41):
            self.xbox.reset()
            self.start()
            measured = [POSE[0] - error_mm, *POSE[1:]]
            steps.append(self.poll((0, -1, 0, 0, 0, 0, 0), pose=measured)["control"][0] - POSE[0])
        self.assertEqual(steps[:6], [10.] * 6)
        self.assertEqual(steps[-6:], [0.] * 6)
        self.assertTrue(np.all(np.diff(steps) <= 0))
        self.assertLess(np.max(np.abs(np.diff(steps))), .76)

    def test_tracking_limit_compound_rotation_and_correcting_direction(self):
        self.start()
        self.xbox.tracking_limit = TrackingLimit(15, 35, 3, 10)
        measured = [*POSE[:3], -4., 0., -4.]
        goal = self.poll((0, -1, 0, 0, -1, 1, 0), pose=measured)["control"]

        def angle(first, second):
            relative = rpy_matrix(np.deg2rad(first[3:])).T @ rpy_matrix(np.deg2rad(second[3:]))
            return np.rad2deg(np.arccos(np.clip((np.trace(relative) - 1) / 2, -1, 1)))

        self.assertEqual(goal[0], 105.)
        self.assertLess(angle(POSE, goal), np.rad2deg(.025))
        self.assertGreater(angle(measured, goal), angle(measured, POSE))
        self.assertEqual(self.poll(pose=measured)["control"], goal)
        corrected = self.poll((0, 0, 0, 0, 1, -1, 0), pose=measured)["control"]
        self.assertLess(angle(measured, corrected), angle(measured, POSE))
        self.assertAlmostEqual(angle(goal, corrected), np.rad2deg(.025), places=4)

    def test_record_requires_release_and_neutral_and_replays_start_without_io(self):
        self.assertFalse(self.poll(record=True)["button"])
        self.poll()
        self.assertFalse(self.poll((0, -1, 0, 0, 0, 0, 0), record=True)["button"])
        self.assertFalse(self.poll(record=True)["button"])
        self.poll()
        self.assertTrue(self.poll(record=True)["button"])
        self.xbox.reset()
        self.source.sample = OSError("disconnected")
        self.assertEqual(self.xbox.get_input(robot_pose=POSE),
                         dict(control=POSE, button=True, trigger=0.0, valid=True))
        self.assertFalse(self.xbox.get_input(robot_pose=POSE)["valid"])

    def test_end_edge_and_gripper_commands(self):
        self.start()
        self.assertFalse(self.poll(record=True)["button"])
        self.assertEqual(self.poll(grasp=True)["trigger"], 1.0)
        self.assertEqual(self.poll()["trigger"], 1.0)
        self.assertEqual(self.poll(grasp=True, open=True)["trigger"], 1.0)
        self.poll()
        self.assertEqual(self.poll(open=True)["trigger"], 0.0)
        self.assertTrue(self.poll(record=True)["button"])
        self.assertFalse(self.poll(record=True)["button"])
        self.assertTrue(self.xbox.motion_permitted)

    def test_faults_latch_and_exit_closes_once(self):
        for axes, timestamp, pose in (
            (NEUTRAL, 0.5, POSE), (NEUTRAL, 2.0, POSE),
            ((np.nan,) + NEUTRAL[1:], 1.0, POSE), ((2,) + NEUTRAL[1:], 1.0, POSE),
            (NEUTRAL[:-1], 1.0, POSE), (NEUTRAL, 1.0, [1]),
        ):
            with self.subTest(axes=axes, timestamp=timestamp, pose=pose):
                self.xbox.reset()
                self.start()
                self.assertIsNone(self.poll(axes, pose=pose, timestamp=timestamp)["control"])
                self.assertFalse(self.poll()["valid"])
                self.assertIsNotNone(self.xbox.last_error)
        self.xbox.reset()
        self.source.sample = OSError("disconnected")
        self.assertFalse(self.xbox.get_input(robot_pose=POSE)["valid"])
        self.xbox.exit()
        self.xbox.exit()
        self.assertEqual(self.source.closed, 1)
        self.assertFalse(self.poll()["valid"])

    def test_evdev_snapshots_normalize_and_query_current_state(self):
        codes = SimpleNamespace(**{name: index for index, name in enumerate(EVDEV_CODES)})
        absinfo = [SimpleNamespace(min=-100, max=100, value=n) for n in (0, -100, 100, -100, 100, -100, 0)]
        device = Mock(absinfo=Mock(side_effect=absinfo.__getitem__), active_keys=Mock(return_value=[8, codes.BTN_X]))
        source = EvdevXbox(device, codes, clock=lambda: 1.0)
        self.assertEqual(source.read(), XboxSample(1.0, (0, -1, 1, 0, 1, -1, 0), grasp=True, x=True))
        self.assertEqual(device.absinfo.call_count, 7)
        source.capture_raw_axes = True
        self.assertEqual(source.read().raw_axes, (0, -100, 100, -100, 100, -100, 0))
        self.assertEqual(device.absinfo.call_count, 14)
        device.active_keys.side_effect = OSError("disconnected")
        self.assertFalse(xbox_for(source).get_input(robot_pose=POSE)["valid"])

    def test_evdev_connect_rejects_unmapped_device_and_closes_it(self):
        codes = SimpleNamespace(**{name: index for index, name in enumerate(EVDEV_CODES)})
        device = Mock(capabilities=Mock(return_value={codes.EV_ABS: list(range(7))}))
        backend = stub_module("evdev", InputDevice=Mock(return_value=device), ecodes=codes)
        with patch.dict(sys.modules, {"evdev": backend}), self.assertRaises(ValueError):
            EvdevXbox.connect("fake-input-path")
        backend.InputDevice.assert_called_once_with("fake-input-path")
        device.close.assert_called_once()

    def test_share_permission_and_menu_recording_are_independent(self):
        self.xbox = XboxDevice(self.source, control_dt=0.05, max_pos_speed=0.1,
                               max_rot_speed=0.5, clock=lambda: 1.0)
        self.assertFalse(self.poll()["valid"])
        self.assertFalse(self.poll(record=True)["button"])
        self.assertFalse(self.poll(share=True)["valid"])
        self.assertIs(self.xbox.take_operator_request(), OperatorRequest.ARM)
        self.assertFalse(self.poll(share=True, record=True)["valid"])
        self.assertIsNone(self.xbox.take_operator_request())
        self.xbox.set_motion_permitted(True)
        self.assertTrue(self.poll(record=True)["valid"])
        self.start()
        self.poll()
        result = self.poll(record=True, share=True)
        self.assertFalse(result["valid"])
        self.assertFalse(result["button"])
        self.assertIs(self.xbox.take_operator_request(), OperatorRequest.DISARM)
        self.assertFalse(self.xbox.motion_permitted)
        self.xbox.reset()
        self.assertFalse(self.poll(share=True)["valid"])
        self.assertIsNone(self.xbox.take_operator_request())

    def test_view_blocks_gripper_and_menu_and_home_requires_disarm(self):
        self.xbox.enable_work_start = True
        self.start()
        self.assertEqual(self.poll(view=True, grasp=True)["trigger"], 0)
        self.assertEqual(self.poll(grasp=True)["trigger"], 0)
        self.assertIsNone(self.xbox.take_operator_request())
        self.poll()
        self.assertEqual(self.poll(grasp=True)["trigger"], 1)
        self.assertFalse(self.poll(view=True, open=True, record=True, y=True)["button"])
        self.assertIsNone(self.xbox.take_operator_request())
        self.xbox.set_motion_permitted(False)
        self.source.sample = XboxSample(1.0, NEUTRAL, y=True)
        self.assertIsNone(self.xbox.poll_operator())
        self.source.sample = XboxSample(1.0, NEUTRAL, view=True, y=True)
        self.assertIs(self.xbox.poll_operator(), OperatorRequest.HOME)
        self.assertIsNone(self.xbox.poll_operator())
        self.assertFalse(self.xbox.motion_permitted)

    def test_work_start_requires_an_enabled_profile_and_fresh_view_a(self):
        self.xbox.set_motion_permitted(False)

        def poll_request(**buttons):
            self.source.sample = XboxSample(1.0, NEUTRAL, **buttons)
            return self.xbox.poll_operator()

        self.assertIsNone(poll_request())
        self.assertIsNone(poll_request(view=True, grasp=True))
        self.xbox.enable_work_start = True
        self.xbox.enable_p1 = True
        self.assertIsNone(poll_request(grasp=True))
        self.assertIsNone(poll_request(view=True, grasp=True))
        self.assertIsNone(poll_request(view=True))
        self.assertIsNone(poll_request(view=True, grasp=True, open=True))
        self.assertIsNone(poll_request(view=True, grasp=True))
        for other_pose_button in ("x", "y"):
            self.assertIsNone(poll_request(view=True))
            self.assertIsNone(poll_request(view=True, grasp=True, **{other_pose_button: True}))
            self.assertIsNone(poll_request(view=True, **{other_pose_button: True}))
        self.assertIsNone(poll_request(view=True))
        self.assertIs(poll_request(view=True, grasp=True), OperatorRequest.WORK_START)
        self.assertIsNone(poll_request(view=True, grasp=True))
        self.assertFalse(self.xbox.motion_permitted)

    def test_work_start_allows_either_release_order_and_blocks_fresh_presses(self):
        self.xbox.enable_work_start = True
        self.xbox.set_motion_permitted(False)
        self.xbox.poll_operator()
        for held_button in ("view", "grasp"):
            with self.subTest(held_button=held_button):
                self.source.sample = XboxSample(1.0, NEUTRAL, view=True, grasp=True)
                self.assertIs(self.xbox.poll_operator(), OperatorRequest.WORK_START)
                for buttons in ({"view": True, "grasp": True}, {held_button: True}, {}):
                    self.source.sample = XboxSample(1.0, NEUTRAL, **buttons)
                    self.assertTrue(self.xbox.check_neutral(home_request=OperatorRequest.WORK_START))
                    self.assertIsNone(self.xbox.take_operator_request())
                self.source.sample = XboxSample(1.0, NEUTRAL, grasp=True)
                self.assertFalse(self.xbox.check_neutral(home_request=OperatorRequest.WORK_START))
                self.assertIsNone(self.xbox.take_operator_request())
                self.assertEqual(self.xbox.gripper, 1)
                self.source.sample = XboxSample(1.0, NEUTRAL)
                self.xbox.poll_operator()

    def test_view_speed_edges_scale_translation_and_rotation_in_ten_steps(self):
        self.xbox = XboxDevice(self.source, control_dt=0.05, max_pos_speed=0.2,
                               max_rot_speed=0.5, clock=lambda: 1.0)
        self.start()
        self.assertEqual(self.xbox.speed_level, 1)
        self.assertAlmostEqual(self.xbox.translation_speed, 0.02)
        self.assertAlmostEqual(self.xbox.rotation_speed, 0.05)
        self.poll(rb=True)
        self.assertEqual(self.xbox.speed_level, 1)
        self.poll(view=True, rb=True)
        self.poll(view=True, rb=True)
        self.assertEqual(self.xbox.speed_level, 2)
        self.assertAlmostEqual(self.xbox.translation_speed, 0.04)
        self.assertAlmostEqual(self.xbox.rotation_speed, 0.10)
        self.poll(view=True, lb=True)
        self.poll(view=True)
        self.poll(view=True, lb=True)
        axes = (0, -1, 0, 0, -1, 0, 0)
        first = self.poll(axes)["control"]
        self.assertAlmostEqual(first[0] - POSE[0], 1.0)
        self.assertAlmostEqual(first[5], np.rad2deg(0.0025), places=5)
        for _ in range(11):
            self.poll(view=True)
            self.poll(view=True, rb=True)
        self.assertEqual(self.xbox.speed_level, 10)
        self.assertAlmostEqual(self.xbox.translation_speed, 0.2)
        self.assertAlmostEqual(self.xbox.rotation_speed, 0.5)
        last = self.poll(axes)["control"]
        self.assertAlmostEqual(last[0] - first[0], 10.0)
        self.assertAlmostEqual(last[5] - first[5], np.rad2deg(0.025), places=5)

    def test_operational_team_speed_display_and_steps(self):
        from scripts.act.recorder_gui import _speed_text
        from scripts.act.team_joint import TeamJointTeleop

        team = TeamJointTeleop()
        self.xbox.use_team_input(team, operational=True)
        self.poll()
        self.assertEqual(_speed_text(self.xbox), "입력 속도 · 1.00 mm/tick · 30 mm/s · 0.06 rad/s")
        self.poll(view=True, rb=True)
        self.poll(view=True, rb=True)
        self.assertEqual(_speed_text(self.xbox), "입력 속도 · 1.25 mm/tick · 37.5 mm/s · 0.075 rad/s")
        for button, levels in (("lb", (4, 3, 2, 1, 1)), ("rb", (*range(2, 21), 20))):
            for level in levels:
                self.poll(view=True)
                self.poll(view=True, **{button: True})
                self.assertEqual(self.xbox.team_step_mm, level * 0.25)
                self.assertAlmostEqual(self.xbox.translation_speed * 1000, level * 7.5)
        self.assertEqual(_speed_text(self.xbox), "입력 속도 · 5.00 mm/tick · 150 mm/s · 0.3 rad/s")

    def test_operational_team_retired_view_chords(self):
        from scripts.act.team_joint import TeamJointTeleop

        team = TeamJointTeleop()
        self.xbox.use_team_input(team, operational=True)
        team.reset(team.parameters["capstone_home_joint_deg"])
        for button in ("x", "grasp"):
            with self.subTest(button=button):
                self.poll()
                for view in (True, False):  # Release View first while holding X or A.
                    self.poll(view=view, **{button: True})
                    self.assertIsNone(self.xbox.take_operator_request())
                    self.assertIsNone(team.prepare(self.xbox.last_sample, self.xbox.team_step_mm))
                    self.assertFalse(self.xbox.gripper_input_edge)
                    self.assertEqual(self.xbox.gripper, 1)

        self.poll()
        self.xbox.set_recording_active(True)
        self.assertTrue(self.poll(record=True, grasp=True)["button"])
        self.assertEqual(self.xbox.gripper, 1)

    def test_short_share_press_during_home_survives_evdev_snapshot_and_handoff(self):
        from scripts.act.team_joint import TeamJointTeleop

        codes = SimpleNamespace(**{name: index for index, name in enumerate(EVDEV_CODES)})
        events, held = deque(), set()
        device = Mock()
        device.absinfo.side_effect = lambda axis: SimpleNamespace(
            min=0, max=100, value=0 if axis in (codes.ABS_Z, codes.ABS_RZ) else 50)
        device.read_one.side_effect = lambda: events.popleft() if events else None

        def snapshot():
            # Like Linux EVIOCGKEY, copying the state consumes queued EV_KEY events.
            remaining = [event for event in events if event.type != codes.EV_KEY]
            events.clear()
            events.extend(remaining)
            return list(held)

        def key(code, down):
            events.append(SimpleNamespace(type=codes.EV_KEY, code=code, value=int(down)))
            (held.add if down else held.discard)(code)

        device.active_keys.side_effect = snapshot
        xbox = xbox_for(EvdevXbox(device, codes, clock=lambda: 1.))
        xbox.use_team_input(TeamJointTeleop(), operational=True)
        dropped = SimpleNamespace(type=codes.EV_SYN, code=codes.SYN_DROPPED, value=0)
        events.append(dropped)  # from before this session
        key(codes.KEY_RECORD, True)
        key(codes.KEY_RECORD, False)
        self.assertTrue(xbox.check_neutral(interrupt_only=True))
        self.assertIsNone(xbox.take_operator_request())
        xbox.get_input(robot_pose=POSE)
        key(codes.BTN_SELECT, True)
        key(codes.BTN_Y, True)
        xbox.get_input(robot_pose=POSE)
        self.assertIs(xbox.take_operator_request(), OperatorRequest.HOME)
        key(codes.KEY_RECORD, True)
        key(codes.KEY_RECORD, False)  # complete press during a synchronous StopTeleOp
        with xbox.watch_home_stop():
            self.assertIs(xbox.poll_interruption(), OperatorRequest.DISARM)
        key(codes.KEY_RECORD, True)
        key(codes.KEY_RECORD, False)  # arriving between Home and the next auto-ARM poll
        xbox.check_neutral(interrupt_only=True)
        self.assertIs(xbox.take_operator_request(), OperatorRequest.DISARM)
        events.append(dropped)
        self.assertFalse(xbox.check_neutral(interrupt_only=True))
        self.assertIn("dropped events", xbox.last_error)


class RecorderCameraTests(unittest.TestCase):
    def test_relative_action_timing_records_only_real_sends_and_remembers_held_source(self):
        from time import monotonic
        from scripts.act import dataset
        from scripts.act.recording_timing import RecordingTiming
        from tools.diagnostics.release_trace import ReleaseTrace

        cameras = {name: Mock(last_read=None) for name in dataset.CAMERAS}
        timing = RecordingTiming(None, cameras, control_dt_s=1/30)
        trace = ReleaseTrace(profile={"joint_relative": {}})
        trace.begin_episode()
        pose, absolute_joint = np.array(POSE), np.arange(6.) + .00123456789
        zero = np.zeros(3)
        for phase in ("before_first_ack", "send", "neutral_hold"):
            timing.begin_frame()
            timing.observe_robot()
            trace.observe_frame(timing.frame["frame_host_s"], timing.frame["robot_observed_host_s"], pose, absolute_joint)
            # Direct J6 jog is active even when the requested Cartesian vectors are zero.
            trace.observe_input(XboxSample(monotonic(), NEUTRAL, x=phase == "send"), zero, zero,
                                motion_active=phase == "send")
            if phase == "send":
                sent, ack = monotonic(), monotonic()
                wire = np.array([.00123456789]*6, dtype=np.float32)
                timing.arm_action(sent, accepted_at=ack)
                trace.record_send(sent, ack, pose, {"code": "0"}, joint_target=absolute_joint, relative_target=wire)
            else:
                timing.hold_action()
                pre_ack = phase == "before_first_ack"
                trace.record_hold(None if pre_ack else pose, joint_target=None if pre_ack else absolute_joint)
            timing.gripper_done()
        self.assertEqual(len(timing.rows), 2)
        active, held = timing.rows
        self.assertEqual(active["arm_accepted_host_s"], ack)
        self.assertIsNone(held["arm_sent_host_s"])
        self.assertIsNone(held["arm_accepted_host_s"])
        self.assertEqual(held["action_source_ack_host_s"], ack)
        dataset._timing_report("test", timing.rows)
        with self.assertRaisesRegex(ValueError, "preceding accepted"):
            dataset._timing_report("test", [held])
        trace.finish_episode(frames=2, phase="disarmed", error=None, stop_confirmed=True)
        with TemporaryDirectory() as tmp:
            data = trace.save(Path(tmp) / "relative.json")
        before, sent_row, held_row = data["frames"]
        self.assertIsNone(before["target_tcp_mm_deg"])
        self.assertIsNone(before["action_source_ack_at_s"])
        self.assertEqual(sent_row["relative_target_joints_deg"], wire.tolist())
        self.assertEqual(sent_row["target_joints_deg"], absolute_joint.tolist())
        self.assertIsNone(sent_row["requested_tcp_mm_deg"])
        self.assertFalse(sent_row["neutral"])
        self.assertTrue(held_row["neutral"])
        self.assertFalse(held_row["acked"])
        self.assertEqual(held_row["action_source_ack_at_s"], ack)
        self.assertEqual(data["collection_attempts"][0]["send_attempts"], 1)

    def test_color_only_stream_metadata_and_preview(self):
        from time import monotonic, sleep
        from scripts.act import recording_timing as timing

        camera = timing.TimedCamera("317222074298")
        pixels = np.full((480, 640, 3), 23, dtype=np.uint8)
        frame = Mock(get_data=Mock(return_value=pixels), get_frame_number=Mock(return_value=23),
                     get_timestamp=Mock(return_value=123.5), get_frame_timestamp_domain=Mock(return_value="hw"))
        frames = SimpleNamespace(get_color_frame=lambda: frame)
        pipe = Mock(wait_for_frames=Mock(return_value=frames))
        intr = SimpleNamespace(fx=100., fy=101., ppx=40., ppy=41.)
        stream = pipe.start.return_value.get_stream.return_value
        stream.as_video_stream_profile.return_value.get_intrinsics.return_value = intr
        with patch.object(timing.rs, "pipeline", return_value=pipe), patch.object(timing.rs, "config") as config:
            try:
                camera.start()
                end = monotonic() + 1
                while not camera.ready and monotonic() < end:
                    sleep(.001)
                self.assertTrue(camera.ready)
                data = camera.get_all()
                config.return_value.enable_device.assert_called_once_with(camera.serial)
                config.return_value.enable_stream.assert_called_once_with(timing.rs.stream.color, 640, 480,
                                                                          timing.rs.format.rgb8, 60)
                pipe.start.return_value.get_stream.assert_called_once_with(timing.rs.stream.color)
                self.assertEqual(set(data), {"rgb", "intrinsics"})
                np.testing.assert_array_equal(data["rgb"], pixels)
                np.testing.assert_array_equal(data["intrinsics"], [[100., 0., 40.], [0., 101., 41.], [0., 0., 1.]])
                data["rgb"][0, 0] = 0
                self.assertEqual(camera.preview_rgb()[0, 0, 0], 23)
                self.assertEqual(camera.last_read["frame_number"], 23)
                self.assertEqual(camera.last_read["source_ms"], 123.5)
                self.assertEqual(camera.last_read["source_domain"], "hw")
                self.assertLessEqual(camera.last_read["received_host_s"], monotonic())
            finally:
                camera.stop()
        camera.stop()
        pipe.stop.assert_called_once()

    def test_second_camera_failure_releases_open_pipelines_and_names_serial(self):
        from contextlib import ExitStack
        from scripts.act import recording_timing as timing

        first, second = Mock(), Mock()
        second.start.return_value.get_stream.side_effect = RuntimeError("intrinsics unavailable")
        with patch.object(timing.rs, "pipeline", side_effect=[first, second]), patch.object(timing.rs, "config"), \
                patch.object(timing.TimedCamera, "_capture"):
            with self.assertRaisesRegex(RuntimeError, "844212071939.*intrinsics unavailable"), ExitStack() as devices:
                for serial in ("317222074298", "844212071939"):
                    camera = timing.TimedCamera(serial)
                    devices.callback(camera.stop)
                    camera.start()
        first.stop.assert_called_once()
        second.stop.assert_called_once()

    def test_capture_error_before_first_rgb_reports_cause(self):
        from scripts.act import recording_timing as timing

        camera = timing.TimedCamera("317222074298")
        camera._pipeline = Mock()
        camera._pipeline.wait_for_frames.side_effect = RuntimeError("Frame timeout")
        camera._capture()
        with self.assertRaisesRegex(RuntimeError, "317222074298.*Frame timeout"):
            _ = camera.ready
        with self.assertRaisesRegex(RuntimeError, "317222074298.*Frame timeout"):
            camera.get_all()


class Mark7Tests(unittest.TestCase):
    def setUp(self):
        self.transport = Mock()
        self.transport.write.side_effect = len
        self.client = Mark7Client(self.transport)

    def test_wire_packets_match_base_and_deduplicate(self):
        # Run only the Base codec definitions to compare without importing ROS.
        node_path = BASE_PRESETS.parent.parent / "capstone_mark7/mark7_node.py"
        tree = ast.parse(node_path.read_text())
        codec = ast.Module(body=[node for node in tree.body if isinstance(node, (ast.Assign, ast.FunctionDef))
                                 and getattr(node, "name", None) != "main"], type_ignores=[])
        baseline = {}
        exec(compile(codec, str(node_path), "exec"), baseline)
        settings = yaml.safe_load(BASE_PRESETS.read_text())["mark7_node"]["ros__parameters"]
        packets = [baseline["build_packet"](settings[key], settings["speed_raw"], settings["current_raw"])
                   for key in ("open_position", "grasp_position")]
        self.client.MoveGripperWThread(gripper_value=np.float32(1))
        self.client.MoveGripperWOThread(gripper_value=1)
        self.client.MoveGripperWOThread(gripper_value=0)
        self.assertEqual([call.args[0] for call in self.transport.write.call_args_list],
                         [packets[0]] * 2 + [packets[1]] * 2)
        self.assertEqual(self.client.last_written_command, 0)
        self.assertIsNone(self.client.gripper_pos)
        self.assertIsNone(self.client.is_grasping)
        self.assertEqual(build_packet([-1000, 0, 1, 2, 1000, 3], 0, 255),
                         baseline["build_packet"]([-1000, 0, 1, 2, 1000, 3], 0, 255))

    def test_partial_write_failure_does_not_mark_command_written(self):
        self.transport.write.side_effect = [3, 8, OSError("write failed")]
        with self.assertRaisesRegex(OSError, "write failed"):
            self.client.MoveGripperWThread(1)
        self.assertIsNone(self.client.last_written_command)
        self.transport.write.side_effect = [11, 11]
        self.client.MoveGripperWThread(1)
        self.assertEqual(self.client.last_written_command, 1)

    def test_invalid_commands_and_shutdown(self):
        for value in (0.5, -1, 2, float("nan"), None, "1", np.array([1])):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.client.MoveGripper(value)
        self.transport.write.assert_not_called()
        self.client.close()
        self.client.close()
        self.transport.close.assert_called_once()
        with self.assertRaises(RuntimeError):
            self.client.MoveGripper(1)

    def test_open_keeps_lock_and_closes_fd_on_setup_failure(self):
        with patch("scripts.act.mark7.os.open", return_value=30), \
                patch("scripts.act.mark7.os.close") as close, \
                patch("scripts.act.mark7.fcntl.flock", side_effect=BlockingIOError) as flock:
            with self.assertRaises(BlockingIOError):
                SerialTransport("fake-port")
            flock.assert_called_once()
            close.assert_called_once_with(30)


def stub_module(name, **attrs):
    module = ModuleType(name)
    module.__dict__.update(attrs)
    return module


class OfficialIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        unavailable = Mock(side_effect=AssertionError("hardware construction forbidden in test"))
        stubs = {
            "neuromeka": stub_module("neuromeka", IndyDCP3=unavailable, BlendingType=object(),
                                     StopCategory=object(), control_msgs=SimpleNamespace(
                                         TELE_TASK_ABSOLUTE=0, TELE_JOINT_ABSOLUTE=10)),
            "perception.realsense": stub_module("perception.realsense", RealsenseCamHandler=unavailable),
            "matplotlib": stub_module("matplotlib", use=Mock()),
            "matplotlib.pyplot": stub_module("matplotlib.pyplot"),
            "getch": stub_module("getch", getch=unavailable),
            "ruamel": stub_module("ruamel"),
            "ruamel.yaml": stub_module("ruamel.yaml", YAML=unavailable),
        }
        stub_scope = patch.dict(sys.modules, stubs)
        stub_scope.start()
        cls.addClassCleanup(stub_scope.stop)
        cls.collector = importlib.import_module("data_collector.collector")
        cls.robot_module = importlib.import_module("communication.robot")
        cls.local = importlib.import_module("middle_level_controller.act_il.controller")
        cls.addClassCleanup(unavailable.assert_not_called)

    def setUp(self):
        self.endpoint = Mock(get_robot_data=Mock(return_value={
            "op_state": 5, "p": POSE, "pdot": [0] * 6, "q": [0] * 6, "qdot": [0] * 6,
        }))
        self.robot = self.robot_module.Robot.__new__(self.robot_module.Robot)
        self.robot.robot_client = self.endpoint
        self.robot.gripper_client = None
        self.transport = Mock(write=Mock(side_effect=len))
        self.mark7 = Mark7Client(self.transport)
        self.camera = Mock(_thread_running=True, get_all=Mock(return_value={
            "rgb": np.zeros((8, 8, 3), dtype=np.uint8), "intrinsics": np.eye(3),
            "depth": np.zeros((8, 8), dtype=np.float32),
        }))

    def test_scheduler_collects_from_xbox_and_marks_gripper_actions(self):
        clock = 1.0
        source = Mock(read=Mock(side_effect=[XboxSample(clock, NEUTRAL),
            XboxSample(clock, NEUTRAL, record=True), XboxSample(clock, (0, -1, 0, 0, 0, 0, 0), grasp=True),
            XboxSample(clock, NEUTRAL, open=True), XboxSample(clock, NEUTRAL, record=True)]))
        device = xbox_for(source)
        registry = self.collector.DATA_COLLECTOR_CONFIGS
        factory = self.collector.TeleopDataCollector
        config = deepcopy(registry["default"])
        with TemporaryDirectory() as tmp:
            config.task_config.data_config.data_dir = tmp
            config.task_config.data_config.data_viz_dir = tmp
            scheduler = create_xbox_scheduler(config, robot=self.robot, xbox=device,
                                              mark7=self.mark7, camera={"wrist": self.camera})
            self.assertIs(self.collector.DATA_COLLECTOR_CONFIGS, registry)
            self.assertIs(self.collector.TeleopDataCollector, factory)
            self.assertIs(type(scheduler), self.collector.DataCollectionScheduler)
            self.assertEqual(scheduler.control_mode, "task_abs")
            self.assertIs(scheduler.data_collector.device[0], device)
            self.assertEqual(self.robot.get_gripper_state(), dict(gripper_pos=None, grasp_state=None))
            self.endpoint.movetelel_abs.assert_not_called()
            self.transport.write.assert_not_called()
            self.robot.start_teleop(mode=scheduler.control_mode)
            self.endpoint.start_teleop.assert_called_once_with(method=0)
            scheduler._collection_triggered = True
            with patch.multiple(scheduler, exec_start_movement=Mock(), exec_finish_movement=Mock(),
                                exec_soft_stop=Mock()):
                scheduler._collection_fn()
                scheduler.exec_finish_movement.assert_called_once()
            traj = scheduler.data_collector.traj
            self.assertNotIn("gripper_position_0", traj)
            self.assertNotIn("grasp_state_0", traj)
            self.assertEqual(traj["gripper_command_0"], [1, 0, 1])
            self.assertEqual([call.kwargs["tpos"][0] for call in self.endpoint.movetelel_abs.call_args_list],
                             [100, 105, 105])
            self.assertEqual(self.transport.write.call_count, 6)
            self.assertEqual(self.mark7.last_written_command, 1)
            scheduler.data_collector.save_data_buffer()
            with h5py.File(Path(tmp) / config.task_config.name / "0.h5", "r") as raw:
                np.testing.assert_array_equal(raw["gripper_command_0"][:], [[1], [0], [1]])
                self.assertEqual(raw["tele_abs_control_0"].shape, (3, 6))
                self.assertNotIn("gripper_position_0", raw)
                self.assertNotIn("grasp_state_0", raw)

    def test_invalid_input_reaches_official_collector_valid_flag(self):
        source = Mock(read=Mock(side_effect=OSError("disconnected")))
        config = deepcopy(self.collector.DATA_COLLECTOR_CONFIGS["default"])
        with TemporaryDirectory() as tmp:
            config.task_config.data_config.data_dir = tmp
            scheduler = create_xbox_scheduler(config, robot=self.robot, xbox=xbox_for(source),
                                              mark7=self.mark7, camera={"wrist": self.camera})
            self.assertFalse(scheduler.data_collector.get_device_input(p_0=POSE)["final_valid"])
            scheduler._collection_triggered = True
            with patch.multiple(scheduler, exec_start_movement=Mock(), exec_finish_movement=Mock(),
                                exec_soft_stop=Mock()):
                scheduler._collection_fn()
                scheduler.exec_finish_movement.assert_called_once()
            self.assertEqual(scheduler.data_collector.traj_len, 0)
            self.transport.write.assert_not_called()

    def test_scheduler_init_failure_restores_bindings(self):
        registry = self.collector.DATA_COLLECTOR_CONFIGS
        factory = self.collector.TeleopDataCollector
        self.endpoint.get_robot_data.side_effect = OSError("fake read failed")
        with self.assertRaises(OSError):
            create_xbox_scheduler(registry["default"], robot=self.robot, xbox=xbox_for(FakeInput()),
                                  mark7=self.mark7, camera={"wrist": self.camera})
        self.assertIs(self.collector.DATA_COLLECTOR_CONFIGS, registry)
        self.assertIs(self.collector.TeleopDataCollector, factory)
        self.assertIsNone(self.robot.gripper_client)

    def test_official_local_controller_uses_binary_mark7_without_sensor_observations(self):
        controller = self.local.NN_controller(robot={0: self.robot}, camera={"left": self.camera, "right": self.camera})
        controller.robot_config = deepcopy(controller.robot_config)
        controller.robot_config.robot_params[0]["home_pos"] = [0] * 6
        controller.task_config = deepcopy(controller.task_config)
        controller.task_config.extra_config.control_post_process_fn = lambda action: action
        policy = self.local.NN_policy.__new__(self.local.NN_policy)
        policy.task_config = controller.task_config
        policy.n_robots = 1
        policy.use_gripper = True
        policy.gripper_mode = self.local.GripperMode.BINARY
        policy.control_mode = self.local.ControlMode.TASK_SPACE
        policy.image_crop = {}
        policy.image_resize = Resize((8, 8))
        policy.device = "cpu"
        shape = {"observation.prev_gripper_command": [1]}
        actions = [torch.tensor([[0, 0, 0, *np.eye(3).reshape(-1), value]]) for value in (0.8, 0.2)]
        policy.policy = Mock(config=SimpleNamespace(input_shapes=shape), _action_queue=[],
                             select_action=Mock(side_effect=[dict(actions=a, success_probability=None) for a in actions]))
        controller.nn_policy = policy
        shape["observation.grasp_state"] = [1]
        with self.assertRaisesRegex(ValueError, "sensors"):
            bind_local_mark7_policy(controller, self.mark7)
        del shape["observation.grasp_state"]
        bind_local_mark7_policy(controller, self.mark7)
        policy.reset()
        controller._control_triggered = True
        fake_time = SimpleNamespace(time=Mock(side_effect=[0, 0, 0, 0, 0.05, 0.05, 0.05, 1]), sleep=Mock())
        with patch.object(self.local, "time", fake_time), patch.multiple(
                controller, exec_start_movement=Mock(), exec_finish_movement=Mock(), exec_soft_stop=Mock()):
            controller._nn_control_fn(duration=0.1)
        self.assertEqual([set(call.args[0]) for call in policy.policy.select_action.call_args_list], [set(shape)] * 2)
        self.assertEqual(self.endpoint.movetelel_abs.call_count, 2)
        self.assertEqual(self.transport.write.call_count, 4)
        self.assertEqual(self.mark7.last_written_command, 0)
        self.assertEqual(self.robot.get_gripper_state(), dict(gripper_pos=None, grasp_state=None))
