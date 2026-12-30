import copy
from contextlib import ExitStack, redirect_stdout
from dataclasses import asdict, replace
from functools import partial
import importlib
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import signal
import sys
from threading import Event, current_thread, main_thread
import unittest
from unittest.mock import Mock, patch

import grpc
import h5py
import numpy as np
from neuromeka import IndyDCP3, StopCategory, common_msgs, control_msgs
from neuromeka.proto import config_msgs, rtde_msgs

from scripts.act.mark7 import Mark7Client, SerialTransport
from scripts.act.xbox import EvdevXbox, XboxDevice, XboxSample


POSE = [100., 200., 300., 0., 0., 0.]
NEUTRAL = (0.,) * 7
EVDEV_CONNECT = EvdevXbox.connect


class DeadlineExceeded(grpc.RpcError):
    def code(self):
        return grpc.StatusCode.DEADLINE_EXCEEDED

    def __str__(self):
        return self.code().name


class FakeRpc:
    def __init__(self):
        # Use the installed SDK methods and protobufs, without constructing any channel.
        self.sdk = IndyDCP3.__new__(IndyDCP3)
        for channel in ("boot", "control", "device", "config", "rtde", "cri"):
            setattr(self.sdk, f"{channel}_channel", None)
        self.calls = []
        self.mode = common_msgs.OP_IDLE
        self.method = control_msgs.TELE_TASK_ABSOLUTE
        self.joints = [0.] * 6
        self.fail = {}
        self.stuck = False
        self.connected = True
        self.sim_mode = False
        self.robot_model = "Indy7"
        self.control_version = "3.3.2-GA12 [2026.09.15]"
        self.tcp = POSE.copy()
        self.servos, self.brakes = [True] * 6, [False] * 6
        self.sdk.control = SimpleNamespace(**{name: partial(self.call, name) for name in (
            "StartTeleOp", "StopTeleOp", "StopMotion", "GetTeleOpState", "MoveTeleL", "MoveTeleJ",
            "MoveJ", "GetControlInfo")})
        self.sdk.rtde = SimpleNamespace(**{name: partial(self.call, name) for name in (
            "GetControlData", "GetMotionData", "GetServoData")})
        self.sdk.config = SimpleNamespace(**{name: partial(self.call, name) for name in (
            "SetTeleOpParams", "GetTeleOpParams")})

    def call(self, name, request, *, timeout):
        self.calls.append((name, request, timeout))
        if name in self.fail:
            return self.fail[name]()
        if name == "GetControlData":
            return rtde_msgs.ControlData(op_state=self.mode, is_robot_connected=self.connected,
                                         sim_mode=self.sim_mode, p=self.tcp, q=self.joints,
                                         pdot=[0.] * 6, qdot=[0.] * 6)
        if name == "GetControlInfo":
            return control_msgs.ControlInfo(robot_model=self.robot_model, control_version=self.control_version,
                                            response=common_msgs.Response(code=0))
        if name == "GetServoData":
            return rtde_msgs.ServoData(servo_actives=self.servos, brake_actives=self.brakes)
        if name == "GetMotionData":
            return rtde_msgs.MotionData(is_in_motion=self.stuck, motion_queue_size=int(self.stuck))
        if name == "GetTeleOpState":
            return control_msgs.TeleOpState(mode=control_msgs.TELE_RAW, method=self.method)
        if name == "GetTeleOpParams":
            return config_msgs.TeleOpParams(smooth_factor=.7, cutoff_freq=10., error_gain=9.)
        if name == "StartTeleOp":
            self.mode = common_msgs.TELE_OP
        if name in ("StopTeleOp", "StopMotion") and not self.stuck:
            self.mode = common_msgs.OP_IDLE
        if name == "MoveJ":
            self.joints = list(request.target.j_target)
        return common_msgs.Response(code=0)

    @property
    def sent(self):
        return [name for name, _, _ in self.calls if not name.startswith("Get")]


class TaskAbsoluteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Keep the existing integration tests' independent module stubs isolated.
        for name in ("scripts.act.task_absolute", "data_collector.collector",
                     "communication.robot", "helper.controller_utils"):
            if name not in sys.modules:
                cls.addClassCleanup(sys.modules.pop, name, None)
        cls.task = importlib.import_module("scripts.act.task_absolute")
        cls.collector = importlib.import_module("data_collector.collector")
        cls.robot_module = importlib.import_module("communication.robot")
        cls.forbidden = Mock(side_effect=AssertionError("Hardware construction forbidden"))
        for obj, name in ((cls.robot_module, "RobotClient"), (cls.collector, "RealsenseCamHandler"),
                          (EvdevXbox, "connect"), (SerialTransport, "__init__"), (IndyDCP3, "__init__")):
            p = patch.object(obj, name, cls.forbidden)
            p.start()
            cls.addClassCleanup(p.stop)
        cls.addClassCleanup(cls.forbidden.assert_not_called)

    def setUp(self):
        readback = patch.object(self.task, "_ARM_READBACK_S", .02)
        readback.start()
        self.addCleanup(readback.stop)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.rpc = FakeRpc()
        self.robot = self.robot_module.Robot.__new__(self.robot_module.Robot)
        self.robot.robot_client, self.robot.gripper_client = self.rpc.sdk, None
        self.sample = XboxSample(1., NEUTRAL)
        self.source = Mock(read=Mock(side_effect=lambda: self.sample))
        self.config = copy.deepcopy(self.collector.DATA_COLLECTOR_CONFIGS["default"])
        self.config.task_config.data_config.data_dir = str(self.tmp)
        self.config.task_config.data_config.data_viz_dir = str(self.tmp)
        self.xbox = XboxDevice(self.source, control_dt=self.config.robot_config.control_dt,
                               max_pos_speed=0.02, max_rot_speed=0.2, speed_level=5, clock=lambda: 1.)
        self.transport = Mock(write=Mock(side_effect=len))
        self.gripper = Mark7Client(self.transport)
        self.camera = Mock(_thread_running=True, get_all=Mock(return_value={
            "rgb": np.zeros((8, 8, 3), dtype=np.uint8), "intrinsics": np.eye(3),
            "depth": np.zeros((8, 8), dtype=np.float32),
        }))
        self.limits = self.task.TaskLimits(tcp_min_mm=(50, 150, 250), tcp_max_mm=(150, 250, 350),
                                          linear_mm_s=25, angular_deg_s=15, vel_ratio=.2, acc_ratio=.5,
                                          rpc_s=.2, settle_s=.045, approved=True)
        self.addCleanup(self.stop_mocks)
        self.viz = patch.object(self.collector.TeleopDataCollector, "visualize_last_data", autospec=True)
        self.viz.start()

    def stop_mocks(self):
        self.viz.stop()

    def open_session(self, *, release_trace=None, joint_controller=None, work_start_route=None):
        return self.task.guarded_xbox_scheduler(self.config, robot=self.robot, xbox=self.xbox,
                                               mark7=self.gripper, limits=self.limits,
                                               lock_path=self.tmp / "test.lock", camera={"wrist": self.camera},
                                               release_trace=release_trace, joint_controller=joint_controller,
                                               work_start_route=work_start_route)

    def joint_fixture(self, *, j4=120., qp=False):
        from scripts.act.joint_teleop import IncrementalJointQP, JointTeleop
        from test_act_ik_precheck import MODEL, LIMITS

        dt = self.config.robot_config.control_dt
        model = (IncrementalJointQP(MODEL, LIMITS, max_translation_mm=self.limits.linear_mm_s * dt,
                                    max_rotation_deg=self.limits.angular_deg_s * dt)
                 if qp else JointTeleop(MODEL, LIMITS))
        self.rpc.joints = [-10.71, -20.91, -120.74, j4, -52.4, 9.43]
        self.rpc.tcp = model.pose(self.rpc.joints).tolist()
        self.rpc.method = control_msgs.TELE_JOINT_ABSOLUTE
        xyz = np.array(self.rpc.tcp[:3])
        self.limits = replace(self.limits, tcp_min_mm=tuple(xyz - 10), tcp_max_mm=tuple(xyz + 10), vel_ratio=.1)
        self.xbox.translation_reference = "measured_tcp"
        return model

    def arm(self, scheduler, *, axes=NEUTRAL):
        scheduler.poll_operator()
        self.sample = XboxSample(1., axes, share=True)
        scheduler.poll_operator()

    def episode(self, scheduler, *tail):
        samples = iter((XboxSample(1., NEUTRAL), XboxSample(1., NEUTRAL, record=True), *tail))

        def read():
            sample = next(samples, None)
            if sample is None:
                if not scheduler._soft_stopping:
                    raise AssertionError("Unexpected Xbox sample request outside Soft Stop")
                return XboxSample(1., NEUTRAL)
            if isinstance(sample, Exception):
                raise sample
            return sample

        self.source.read.side_effect = read
        return scheduler.exec_collection()

    def expect_normal_replay(self, *, recording_reads):
        sent = self.rpc.sent
        self.assertEqual(sent[:2], ["StopTeleOp", "StartTeleOp"])
        self.assertEqual(sent[-1], "StopTeleOp")
        self.assertGreaterEqual(len(sent[2:-1]), 3)
        self.assertTrue(all(name == "MoveTeleL" for name in sent[2:-1]))
        move_indices = [index for index, (name, _, _) in enumerate(self.rpc.calls) if name == "MoveTeleL"]
        first, second, *_ = move_indices
        self.assertEqual([name for name, _, _ in self.rpc.calls[first + 1:second]], recording_reads)
        last_goal = self.rpc.calls[second][1]
        for index in move_indices[2:]:
            self.assertEqual(self.rpc.calls[index][1], last_goal)
        self.assertEqual([name for name, _, _ in self.rpc.calls[move_indices[-1] + 1:]],
                         ["StopTeleOp", "GetControlData", "GetMotionData"])

    def expect_unsaved(self, scheduler):
        self.assertFalse(scheduler.pending_episode)
        self.assertFalse(scheduler.key("s"))
        self.assertEqual(scheduler.data_collector.traj_len, 0)
        self.assertEqual(list(self.tmp.rglob("*.h5")), [])

    def test_disarmed_menu_keyboard_and_raw_move_are_blocked(self):
        with self.open_session() as scheduler:
            self.sample = XboxSample(1., (0, -1, 0, 0, 0, 0, 0), record=True)
            scheduler.poll_operator()
            self.assertFalse(scheduler.key("2"))
            self.assertFalse(scheduler.key("3"))
            with self.assertRaisesRegex(RuntimeError, "Unauthorized"):
                self.robot.tele_move(POSE, mode="task_abs")
            self.assertEqual(self.rpc.sent, [])

    def test_arm_requires_neutral_and_confirmed_mode(self):
        with self.open_session() as scheduler:
            self.arm(scheduler, axes=(0, 0, 1, 1, 0, 0, 0))
            self.assertEqual(scheduler.phase, "disarmed")
            self.assertEqual(self.rpc.sent, [])
            self.sample = XboxSample(1., NEUTRAL)
            self.arm(scheduler)
            self.assertEqual(scheduler.phase, "armed")
            self.assertTrue(self.xbox.motion_permitted)
            with self.assertRaisesRegex(RuntimeError, "Unauthorized"):
                self.robot.tele_move(POSE, mode="task_abs")
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp"])

    def test_trial_checks_each_manual_arm_against_initial_idle_read(self):
        from tools.diagnostics.release_trace import ReleaseTrace

        start = self.task.ArmStart((1., 2., 3., 4., 5., 6.), .5)
        self.limits = replace(self.limits, arm_start=start)
        trace = ReleaseTrace()
        with self.open_session(release_trace=trace) as scheduler:
            before = len(self.rpc.calls)
            self.arm(scheduler)
            self.assertEqual([name for name, _, _ in self.rpc.calls[before:]],
                             ["GetControlData", "GetMotionData"])
            self.assertEqual(scheduler.phase, "disarmed")
            self.assertFalse(self.xbox.motion_permitted)
            self.assertIn("J6 differs by 6.00", scheduler.episode_result)

            self.rpc.joints = [1., 2., 3., 4.5, 5., 6.]
            scheduler.poll_operator()  # Previously rejected Share is still held.
            self.assertEqual(self.rpc.sent, [])
            self.sample = XboxSample(1., NEUTRAL)
            self.arm(scheduler)
            self.assertEqual(scheduler.phase, "armed")
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp"])
            self.sample = XboxSample(1., NEUTRAL)
            self.arm(scheduler)  # Second Share disarms.
            self.rpc.joints[3] = 4.51
            self.sample = XboxSample(1., NEUTRAL)
            self.arm(scheduler)
            self.assertEqual(scheduler.phase, "disarmed")
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "StopTeleOp"])
        trace_path = self.tmp / "arm.json"
        trace.save(trace_path)
        events = [e for e in json.loads(trace_path.read_text())["teleop_events"] if e["event"] == "arm_start_pose"]
        self.assertEqual([(e["stage"], e["accepted"]) for e in events],
                         [("request", False), ("request", True), ("before_start", True), ("request", False)])
        self.assertEqual(events[1]["measured_q_deg"][3], 4.5)
        self.assertEqual(events[1]["target_q_deg"], list(start.joints_deg))
        self.assertEqual(events[1]["tolerance_deg"], .5)

    def test_trial_rejects_invalid_joint_observation_before_any_command(self):
        self.limits = replace(self.limits, arm_start=self.task.ArmStart((0.,) * 6, .5))
        self.rpc.joints = [float("nan")] * 6
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertEqual(scheduler.phase, "fault")
            self.assertEqual(self.rpc.sent, [])
            self.assertFalse(self.xbox.motion_permitted)

    def expect_changed_start_pose_after_reset(self, attempt):
        self.limits = replace(self.limits, arm_start=self.task.ArmStart((0.,) * 6, .5))

        def stop_teleop():
            self.rpc.mode = common_msgs.OP_IDLE
            if self.rpc.sent.count("StopTeleOp") == attempt:
                self.rpc.joints[4] = 5.
            return common_msgs.Response(code=0)

        self.rpc.fail["StopTeleOp"] = stop_teleop
        self.rpc.fail["StartTeleOp"] = lambda: common_msgs.Response(code=0)  # Remain Idle to exercise the retry.
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertEqual(scheduler.phase, "fault")
            self.assertIn("Work start pose changed during ARM", scheduler.error)
            self.assertIn("J5 differs", scheduler.error)
            self.assertFalse(self.xbox.motion_permitted)
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), attempt - 1)
            self.assertNotIn("MoveTeleL", self.rpc.sent)
            self.assertNotIn("MoveJ", self.rpc.sent)

    def test_trial_checks_existing_idle_state_after_first_arm_reset(self):
        self.expect_changed_start_pose_after_reset(1)

    def test_trial_checks_existing_idle_state_after_arm_retry_reset(self):
        self.expect_changed_start_pose_after_reset(2)

    def expect_failed_arm(self):
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertEqual(scheduler.phase, "fault")
            self.assertFalse(self.xbox.motion_permitted)
            self.assertFalse(scheduler.key("3"))
            self.assertNotIn("MoveTeleL", self.rpc.sent)

    def test_arm_rejection_does_not_enable_output(self):
        self.rpc.fail["StartTeleOp"] = lambda: common_msgs.Response(code=23, msg="denied")
        self.expect_failed_arm()

    def test_arm_readback_requires_task_absolute(self):
        self.rpc.method = control_msgs.TELE_JOINT_ABSOLUTE
        self.expect_failed_arm()

    def test_arm_retries_once_if_acknowledged_but_readback_stays_idle(self):
        def start():
            self.assertFalse(self.xbox.motion_permitted)
            if self.rpc.sent.count("StartTeleOp") == 2:
                self.rpc.mode = common_msgs.TELE_OP
            return common_msgs.Response(code=0)

        self.rpc.fail["StartTeleOp"] = start
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertEqual(scheduler.phase, "armed")
            self.assertTrue(self.xbox.motion_permitted)
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "StopTeleOp", "StartTeleOp"])

    def test_arm_retries_a_transient_teleop_readback_before_granting_permission(self):
        from tools.diagnostics.release_trace import ReleaseTrace

        trace = ReleaseTrace()
        self.limits = replace(self.limits, settle_s=.3)
        now = 0.
        started = []

        def advance(seconds):
            nonlocal now
            now += seconds

        def start():
            self.assertFalse(self.xbox.motion_permitted)
            started.append(now)
            self.rpc.mode = common_msgs.TELE_OP
            advance(.03)  # ACK is delivered after the request was sent.
            return common_msgs.Response(code=0)

        def state():
            if len(started) == 1 and now - started[0] >= .1:
                self.rpc.mode = common_msgs.OP_IDLE
            return rtde_msgs.ControlData(op_state=self.rpc.mode, is_robot_connected=True, p=POSE)

        self.rpc.fail.update(StartTeleOp=start, GetControlData=state)
        with self.task.guarded_xbox_scheduler(
                self.config, robot=self.robot, xbox=self.xbox, mark7=self.gripper,
                limits=self.limits, lock_path=self.tmp / "test.lock", camera={"wrist": self.camera},
                release_trace=trace) as scheduler, patch.object(self.task, "_ARM_READBACK_S", .2), \
                patch.object(self.task, "monotonic", lambda: now), patch.object(self.task, "sleep", advance):
            self.arm(scheduler)
            self.assertEqual(scheduler.phase, "armed")
            self.assertTrue(self.xbox.motion_permitted)
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "StopTeleOp", "StartTeleOp"])
            self.assertGreaterEqual(started[1] - started[0], .23)
            self.assertGreaterEqual(now - started[1], .23)

        path = self.tmp / "teleop.json"
        trace.save(path)
        events = json.loads(path.read_text())["teleop_events"]
        self.assertEqual([event["op_state"] for event in events if event["event"] == "arm_readback"],
                         [common_msgs.TELE_OP, common_msgs.OP_IDLE, common_msgs.TELE_OP])
        self.assertEqual([event["reason"] for event in events if event["event"] == "stop_request"][:2],
                         ["arm_reset", "arm_retry"])

    def test_arm_reset_rejection_blocks_start_teleop(self):
        self.rpc.fail["StopTeleOp"] = lambda: common_msgs.Response(code=23, msg="denied")
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertEqual(scheduler.phase, "fault")
            self.assertFalse(self.xbox.motion_permitted)
            self.assertFalse(scheduler.stop_confirmed)
            self.assertIn("StopTeleOp rejected", scheduler.error)
            self.assertEqual(self.rpc.sent, ["StopTeleOp"])

    def test_team_arm_inactive_then_idle_retries_once_and_accepts_a_new_manual_arm(self):
        def inactive_then_idle():
            self.assertFalse(self.xbox.motion_permitted)
            self.rpc.mode = common_msgs.OP_IDLE
            return control_msgs.TeleOpState(mode=control_msgs.TELE_INACTIVE, method=control_msgs.TELE_JOINT_RELATIVE)

        self.rpc.fail["GetTeleOpState"] = inactive_then_idle
        with self.open_team_session(operational=True) as scheduler:
            scheduler._auto_arm_pending = True
            scheduler.poll_operator()
            self.assertEqual(scheduler.phase, "disarmed", scheduler.error)
            self.assertTrue(scheduler.stop_confirmed)
            self.assertIsNone(scheduler.error)
            self.assertFalse(self.xbox.motion_permitted)
            self.assertFalse(scheduler._auto_arm_pending)
            self.assertTrue(scheduler._manual_disarm)
            self.assertEqual([call for call in self.rpc.sent if call != "SetTeleOpParams"],
                             ["StopTeleOp", "StartTeleOp", "StopTeleOp", "StartTeleOp", "StopTeleOp"])

            del self.rpc.fail["GetTeleOpState"]
            scheduler.poll_operator()
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 2)
            self.arm(scheduler)
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 3)
            self.assertEqual(scheduler.phase, "armed", scheduler.error)
            self.assertEqual(scheduler.episode_result, "")
            self.assertNotIn("MoveTeleJ", self.rpc.sent)

    def test_team_arm_inactive_with_wrong_method_then_idle_still_faults(self):
        def wrong_method_then_idle():
            self.rpc.mode = common_msgs.OP_IDLE
            return control_msgs.TeleOpState(mode=control_msgs.TELE_INACTIVE, method=control_msgs.TELE_JOINT_ABSOLUTE)

        self.rpc.fail["GetTeleOpState"] = wrong_method_then_idle
        with self.open_team_session(operational=True) as scheduler:
            self.assertFalse(scheduler._arm())
            self.assertEqual(scheduler.phase, "fault")
            self.assertEqual(scheduler.error, "Joint Relative mode unconfirmed")
            self.assertFalse(self.xbox.motion_permitted)
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 1)

    def test_arm_idle_retry_is_bounded_and_fault_blocks_another_request(self):
        self.rpc.fail["StartTeleOp"] = lambda: common_msgs.Response(code=0)
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertEqual(scheduler.phase, "fault")
            self.assertTrue(scheduler.stop_confirmed)
            self.assertFalse(self.xbox.motion_permitted)
            self.assertEqual(scheduler.error, "Task Absolute mode unconfirmed")
            self.sample = XboxSample(1., NEUTRAL)
            self.arm(scheduler)
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "StopTeleOp", "StartTeleOp", "StopTeleOp"])

    def test_start_deadline_names_rpc_and_does_not_retry_start(self):
        self.rpc.fail["StartTeleOp"] = Mock(side_effect=DeadlineExceeded())
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertEqual(scheduler.phase, "fault")
            self.assertTrue(scheduler.stop_confirmed)
            self.assertFalse(self.xbox.motion_permitted)
            self.assertIn("StartTeleOp: StatusCode.DEADLINE_EXCEEDED (deadline 0.2 s)", scheduler.error)
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "StopTeleOp"])

    def test_collector_rechecks_transient_idle_without_restarting_teleop(self):
        transient = iter((common_msgs.OP_IDLE,))

        def read_control_state():
            return rtde_msgs.ControlData(op_state=next(transient, self.rpc.mode), is_robot_connected=True,
                                         p=POSE, q=[0.] * 6, pdot=[0.] * 6, qdot=[0.] * 6)

        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.rpc.fail["GetControlData"] = read_control_state
            self.assertTrue(self.episode(scheduler, XboxSample(1., NEUTRAL), XboxSample(1., NEUTRAL, record=True)))
            self.expect_normal_replay(recording_reads=["GetControlData", "GetTeleOpState"])

    def test_collector_does_not_restart_when_mode_is_lost_after_arm(self):
        with self.open_session() as scheduler, redirect_stdout(StringIO()) as output:
            self.arm(scheduler)
            self.rpc.mode = common_msgs.OP_IDLE
            self.assertFalse(scheduler.exec_collection())
            self.assertEqual(scheduler.phase, "fault")
            self.assertTrue(scheduler.stop_confirmed)
            self.assertIn("Task Absolute mode lost before Collector entry", scheduler.error)
            self.assertIn("'op_state': 5", scheduler.error)
            self.assertNotIn("ARM verified", output.getvalue())
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "StopTeleOp"])

    def test_share_disarms_during_collector_entry_recheck(self):
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.rpc.mode = common_msgs.OP_IDLE
            self.source.read.side_effect = iter((XboxSample(1., NEUTRAL), XboxSample(1., NEUTRAL, share=True)))
            self.assertFalse(scheduler.exec_collection())
            self.assertEqual(scheduler.phase, "disarmed")
            self.assertTrue(scheduler.stop_confirmed)
            self.assertIsNone(scheduler.error)
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "StopTeleOp"])

    def test_arm_timeout_logs_state_changes_without_extra_rpcs(self):
        self.limits = replace(self.limits, settle_s=.065)
        self.rpc.method = control_msgs.TELE_JOINT_ABSOLUTE
        active_states = iter((common_msgs.OP_IDLE, common_msgs.TELE_OP, common_msgs.TELE_OP, common_msgs.TELE_OP))

        def read_control_state():
            mode = next(active_states) if self.rpc.mode == common_msgs.TELE_OP else self.rpc.mode
            return rtde_msgs.ControlData(op_state=mode, is_robot_connected=True, p=POSE)

        self.rpc.fail["GetControlData"] = read_control_state
        now = 0.

        def advance(seconds):
            nonlocal now
            now += seconds

        with self.open_session() as scheduler, self.assertLogs(self.task.__name__, level="WARNING") as log:
            with patch.object(self.task, "monotonic", lambda: now), patch.object(self.task, "sleep", advance):
                self.arm(scheduler)
            self.assertEqual(scheduler.phase, "fault")
            self.assertEqual(scheduler.error, "Task Absolute mode unconfirmed")
            self.assertTrue(scheduler.stop_confirmed)

        names = [name for name, _, _ in self.rpc.calls]
        self.assertEqual(names[names.index("StartTeleOp"):], [
            "StartTeleOp", "GetControlData", "GetControlData", "GetTeleOpState", "GetControlData", "GetTeleOpState",
            "GetControlData", "GetTeleOpState", "StopTeleOp", "GetControlData", "GetMotionData",
        ])
        self.assertEqual(len(log.output), 6)
        self.assertIn("request mode=10 method=0", log.output[0])
        self.assertIn("response code='0' msg=''", log.output[1])
        self.assertIn("'op_state': 5, 'op_state_ok': False, 'mode': 'skipped'", log.output[2])
        self.assertIn("+20.0 ms state", log.output[3])
        self.assertIn("'mode': 10, 'mode_ok': True, 'method': 10, 'method_ok': False", log.output[3])
        self.assertIn("+65.0 ms failed error=Task Absolute mode unconfirmed last_state=", log.output[4])
        self.assertIn("idle_stop_confirmed=True", log.output[5])

    def test_ga12_false_flag_keeps_original_value_and_stops_normally(self):
        self.rpc.connected = False
        with patch.object(self.task, "version", return_value="3.4.2.2"), \
                self.assertLogs(self.task.__name__, level="WARNING") as log, self.open_session() as scheduler:
            self.assertIs(scheduler.get_robot_data()["is_robot_connected"], False)
            self.assertEqual(self.rpc.sent, [])
            self.arm(scheduler)
            self.assertTrue(self.episode(scheduler, XboxSample(1., NEUTRAL), XboxSample(1., NEUTRAL, record=True)))
            self.expect_normal_replay(recording_reads=["GetControlData", "GetTeleOpState", "GetServoData"])
            self.assertTrue(scheduler.stop_confirmed)
            self.assertIs(scheduler.get_robot_data()["is_robot_connected"], False)
        self.assertIn("is_robot_connected=False", log.output[0])
        self.assertTrue(all(timeout == .2 for _, _, timeout in self.rpc.calls))

    def test_false_flag_rejects_other_combinations_and_simulation(self):
        self.rpc.connected = False
        cases = (
            ("3.4.2.1", "Indy7", "3.3.2-GA12", False),
            ("3.4.2.2", "Indy12", "3.3.2-GA12", False),
            ("3.4.2.2", "Indy7", "3.3.2-GA11", False),
            ("3.4.2.2", "Indy7", "3.3.2-GA12 [2026.09.16]", False),
            ("3.4.2.2", "Indy7", "3.3.2-GA12", True),
        )
        for sdk, model, firmware, simulated in cases:
            with self.subTest(sdk=sdk, model=model, firmware=firmware, simulated=simulated):
                self.rpc.robot_model, self.rpc.control_version, self.rpc.sim_mode = model, firmware, simulated
                with patch.object(self.task, "version", return_value=sdk), \
                        self.assertRaisesRegex(RuntimeError, "Connected physical controller"), self.open_session():
                    self.fail("Unexpected session")
                self.assertEqual(self.rpc.sent, [])

    def test_ga12_arm_rechecks_controller_identity(self):
        self.rpc.connected = False
        self.rpc.control_version = "3.3.2-GA12"
        with patch.object(self.task, "version", return_value="3.4.2.2"), self.open_session() as scheduler:
            self.rpc.control_version = "3.3.2-GA11"
            self.arm(scheduler)
            self.assertIn("identity no longer matches", scheduler.error)
            self.assertEqual(self.rpc.sent, [])

    def test_ga12_false_flag_does_not_bypass_motion_queue(self):
        self.rpc.connected = False
        self.rpc.stuck = True
        with patch.object(self.task, "version", return_value="3.4.2.2"), \
                self.assertRaisesRegex(RuntimeError, "queued motion"), self.open_session():
            self.fail("Unexpected session")
        self.assertEqual(self.rpc.sent, [])

    def expect_ga12_drive_arm_refused(self, message):
        self.rpc.connected = False
        with patch.object(self.task, "version", return_value="3.4.2.2"), self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertFalse(self.xbox.motion_permitted)
            self.assertEqual(scheduler.phase, "fault")
            self.assertEqual(self.rpc.sent, [])
            self.assertIn(message, scheduler.error)

    def test_ga12_inactive_servo_blocks_arm(self):
        self.rpc.servos[0] = False
        self.expect_ga12_drive_arm_refused("six active servos")

    def test_ga12_engaged_brake_blocks_arm(self):
        self.rpc.brakes[0] = True
        self.expect_ga12_drive_arm_refused("six released brakes")

    def test_ga12_servo_rpc_failure_blocks_arm(self):
        self.rpc.fail["GetServoData"] = Mock(side_effect=DeadlineExceeded())
        self.expect_ga12_drive_arm_refused("DEADLINE_EXCEEDED")

    def test_ga12_drive_fault_stops_without_replaying_goal(self):
        self.rpc.connected = False

        def move_once():
            self.rpc.brakes[0] = True
            return common_msgs.Response(code=0)

        self.rpc.fail["MoveTeleL"] = move_once
        with patch.object(self.task, "version", return_value="3.4.2.2"), self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertFalse(self.episode(scheduler, XboxSample(1., NEUTRAL)))
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleL", "StopTeleOp"])
            self.assertEqual(scheduler.phase, "fault")
            self.assertTrue(scheduler.stop_confirmed)
            self.expect_unsaved(scheduler)

    def test_strict_session_does_not_switch_policy_when_flag_drops(self):
        with self.open_session() as scheduler:
            self.rpc.connected = False
            self.arm(scheduler)
            self.assertEqual(scheduler.phase, "fault")
            self.assertEqual(self.rpc.sent, [])
            self.assertNotIn("GetControlInfo", [name for name, _, _ in self.rpc.calls])

    def test_normal_episode_uses_sdk_deadlines_and_official_hdf5(self):
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertTrue(self.episode(scheduler,
                                         XboxSample(1., (0, -1, 0, 0, 0, 0, 0), grasp=True),
                                         XboxSample(1., NEUTRAL, record=True)))
            self.assertTrue(scheduler.stop_confirmed)
            self.assertEqual(scheduler.phase, "disarmed")
            self.assertFalse(self.xbox.motion_permitted)
            self.expect_normal_replay(recording_reads=["GetControlData", "GetTeleOpState"])
            self.assertTrue(all(deadline == .2 for _, _, deadline in self.rpc.calls))
            start, *moves = [req for name, req, _ in self.rpc.calls if name in ("StartTeleOp", "MoveTeleL")]
            self.assertEqual((start.mode, start.method), (control_msgs.TELE_RAW, 0))
            self.assertTrue(all(req.method == 0 for req in moves))
            for goal in moves:
                self.assertAlmostEqual(goal.vel_ratio, self.limits.vel_ratio)
                self.assertAlmostEqual(goal.acc_ratio, self.limits.acc_ratio)
            self.assertAlmostEqual(moves[-1].tpos[0], 100.5)
            self.assertTrue(scheduler.key("s"))
            with h5py.File(next(self.tmp.rglob("*.h5")), "r") as raw:
                self.assertEqual(raw["tele_abs_control_0"].shape, (2, 6))
                np.testing.assert_array_equal(raw["gripper_command_0"][:], [[1], [0]])
            self.assertFalse(scheduler.key("s"))
        self.source.close.assert_called_once()
        self.transport.close.assert_called_once()

    def test_tracking_limit_saves_sent_targets_without_extra_sdk_reads(self):
        self.xbox.max_pos_speed = .2
        self.xbox.speed_level = 10
        tracking = self.task.TrackingLimit(15., 35., 3., 10.)
        self.limits = replace(self.limits, linear_mm_s=200., vel_ratio=.10, tracking_limit=tracking)
        forward = XboxSample(1., (0, -1, 0, 0, 0, 0, 0))
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertTrue(self.episode(scheduler, *([forward] * 6), XboxSample(1., NEUTRAL),
                                         XboxSample(1., NEUTRAL, record=True)), scheduler.error)
            frame_count = scheduler.data_collector.traj_len
            self.assertEqual(frame_count, 8)
            indices = [i for i, (name, _, _) in enumerate(self.rpc.calls) if name == "MoveTeleL"]
            goals = np.array([list(self.rpc.calls[i][1].tpos) for i in indices], dtype=np.float32)
            np.testing.assert_array_equal(goals[:3, 0], [100., 110., 120.])
            self.assertLess(goals[3, 0] - goals[2, 0], 10.)
            self.assertLessEqual(goals[-1, 0], 135.)
            np.testing.assert_array_equal(goals[frame_count - 1:],
                                          np.repeat(goals[frame_count - 2:frame_count - 1],
                                                    len(goals) - frame_count + 1, axis=0))
            for start, end in zip(indices[:frame_count - 1], indices[1:frame_count]):
                self.assertEqual([name for name, _, _ in self.rpc.calls[start + 1:end]],
                                 ["GetControlData", "GetTeleOpState"])
            self.assertTrue(scheduler.stop_confirmed)
            self.assertTrue(scheduler.key("s"))
            with h5py.File(next(self.tmp.rglob("*.h5")), "r") as raw:
                np.testing.assert_array_equal(raw["tele_abs_control_0"][:], goals[:frame_count])

    def test_measured_translation_profile_saves_acked_hold_without_extra_reads(self):
        profile = Path(__file__).resolve().parents[1] / "scripts/act/measured-translation-trial.json"
        spec, self.limits = self.task.load_operation(profile)
        self.xbox = XboxDevice(self.source, control_dt=self.config.robot_config.control_dt,
                               clock=lambda: 1., **spec["xbox"])
        self.xbox.speed_level = 5
        forward = XboxSample(1., (0, -1, 0, 0, 0, 0, 0))

        def ack_move():
            # On release the measured TCP is far from the last ACK in two axes.
            if self.rpc.sent.count("MoveTeleL") == 3:
                self.rpc.tcp[:2] = [117., 216.]
            return common_msgs.Response(code=0)

        self.rpc.fail["MoveTeleL"] = ack_move
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertTrue(self.episode(scheduler, forward, forward, XboxSample(1., NEUTRAL),
                                         XboxSample(1., NEUTRAL, record=True)), scheduler.error)
            indices = [i for i, (name, _, _) in enumerate(self.rpc.calls) if name == "MoveTeleL"]
            goals = np.array([self.rpc.calls[i][1].tpos for i in indices], dtype=np.float32)
            np.testing.assert_array_equal(goals[:3, 0], [100., 105., 105.])
            np.testing.assert_array_equal(goals[3:], np.tile([111., 208., *POSE[2:]], (len(goals) - 3, 1)))
            for start, end in zip(indices[:3], indices[1:4]):
                self.assertEqual([name for name, _, _ in self.rpc.calls[start + 1:end]],
                                 ["GetControlData", "GetTeleOpState"])
            self.assertTrue(scheduler.stop_confirmed)
            self.assertTrue(scheduler.key("s"))
            with h5py.File(next(self.tmp.rglob("*.h5")), "r") as raw:
                np.testing.assert_array_equal(raw["tele_abs_control_0"][:], goals[:4])

    def test_disarm_drops_episode_without_resending(self):
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertFalse(self.episode(scheduler, XboxSample(1., NEUTRAL, share=True)))
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleL", "StopTeleOp"])
            self.assertTrue(scheduler.stop_confirmed)
            self.assertEqual(scheduler.phase, "disarmed")
            self.expect_unsaved(scheduler)

    def test_tracking_stall_stops_before_next_send_and_discards_episode(self):
        self.check_tracking_stall_stops_episode()

    def test_measured_stall_on_sustained_input_with_fixed_ack(self):
        self.xbox.translation_reference = "measured_tcp"
        event = self.check_tracking_stall_stops_episode()
        self.assertEqual(event["target_excursion_mm"], 0.)
        self.assertEqual(event["min_measured_translation_step_mm"], .5)

    def check_tracking_stall_stops_episode(self, joint_controller=None):
        from scripts.act.recording_timing import RecordingTiming
        from tools.diagnostics.release_trace import ReleaseTrace

        self.rpc.connected = False  # Exercise the GA12 drive checks on every accepted goal.
        self.limits = replace(self.limits, detect_tracking_stall=True)
        trace = ReleaseTrace()
        self.xbox.input_observer = trace.observe_input
        timing = RecordingTiming(self.tmp, {})
        now = 10.

        def advance(seconds):
            nonlocal now
            now += seconds

        clock = SimpleNamespace(time=lambda: now, sleep=advance)
        with self.task.guarded_xbox_scheduler(
                self.config, robot=self.robot, xbox=self.xbox, mark7=self.gripper, limits=self.limits,
                lock_path=self.tmp / "test.lock", camera={"wrist": self.camera}, release_trace=trace,
                recording_timing=timing, joint_controller=joint_controller) as scheduler:
            self.arm(scheduler)
            active = XboxSample(1., (0, -1, 0, 0, 0, 0, 0))
            with patch.object(self.task, "monotonic", clock.time), patch.object(self.task, "sleep", advance), \
                    patch.object(self.collector, "time", clock):
                self.assertFalse(self.episode(scheduler, *([active] * 60)))
            self.assertEqual(scheduler.phase, "fault")
            self.assertIn("tracking stall", scheduler.error)
            self.assertTrue(scheduler.stop_confirmed)
            self.assertFalse(self.xbox.motion_permitted)
            self.assertFalse(scheduler._arm())
            self.expect_unsaved(scheduler)
            self.assertEqual(timing.rows, [])
            names = [name for name, _, _ in self.rpc.calls]
            method = "MoveTeleL" if joint_controller is None else "MoveTeleJ"
            moves = [i for i, name in enumerate(names) if name == method]
            for i, j in zip(moves, moves[1:]):
                self.assertEqual(names[i+1:j], ["GetControlData", "GetTeleOpState", "GetServoData"])
            self.assertEqual(names[moves[-1]+1:], ["GetControlData", "GetTeleOpState", "GetServoData",
                                                  "StopTeleOp", "GetControlData", "GetMotionData"])
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 1)
            self.assertNotIn("MoveJ", self.rpc.sent)

        path = self.tmp / "trace.json"
        trace.save(path)
        report = json.loads(path.read_text())
        attempt, = report["collection_attempts"]
        self.assertTrue(attempt["idle_stop_confirmed"])
        self.assertEqual(attempt["final_phase"], "fault")
        event, = [row for row in report["teleop_events"] if row["event"] == "tracking_stall"]
        self.assertTrue(event["translation"])
        self.assertTrue(event["readback"]["method_ok"])
        self.assertGreaterEqual(event["window_end_s"] - event["window_start_s"], 1.5)
        np.testing.assert_allclose(event["measured_tcp_mm_deg"], self.rpc.tcp, atol=4e-5, rtol=0)
        self.assertEqual(event["ack_at_s"], report["frames"][-1]["response_at_s"])
        self.assertEqual(event["last_acked_target_mm_deg"], report["frames"][-1]["target_tcp_mm_deg"])
        return event

    def test_tracking_stall_requires_continuous_active_demand_and_stationary_feedback(self):
        from scripts.act.tracking_stall import TrackingStallDetector

        for case in ("neutral", "fine", "deceleration", "limited", "joint_motion", "clock_gap",
                     "late_ack", "rotation"):
            with self.subTest(case=case):
                detector = TrackingStallDetector(.05)
                hits = []
                for i in range(60):
                    t = i * .05 + (i // 15 if case == "clock_gap" else 0)
                    goal = np.array(POSE)
                    pose = np.array(POSE)
                    joints = np.zeros(6)
                    goal[0] += 10. + i * .5
                    if case == "fine":
                        goal[0] = POSE[0] + i * .015
                    if case == "limited":
                        goal[0] = POSE[0] + 15. + min(1., i * .5)
                    if case == "deceleration":
                        pose[0] += 15 * (1 - (1 - i / 60) ** 2)
                    if case == "joint_motion":
                        joints[2] = i * .05
                    if case == "rotation":
                        goal[0] = pose[0]
                        pose[5] = 179.99 if i % 2 else -180.01
                        goal[5] = -177. + i * .2
                    event = detector.observe(pose, joints, requested_at=t, observed_at=t+.001, in_teleop=True)
                    if event:
                        hits.append(event)
                    ack = t + (.06 if case == "late_ack" and i % 15 == 0 else .003)
                    detector.acknowledge(goal, active=case != "neutral", sent_at=t+.002, ack_at=ack)
                if case == "rotation":
                    self.assertTrue(hits)
                    self.assertTrue(all(hit["rotation"] and not hit["translation"] for hit in hits))
                else:
                    self.assertEqual(hits, [])

    def test_measured_stall_requires_sustained_effective_input_error_and_stationarity(self):
        from scripts.act.tracking_stall import TrackingStallDetector

        for case in ("neutral_or_clipped", "fine", "interrupted", "tracking", "moving"):
            with self.subTest(case=case):
                detector = TrackingStallDetector(.05)
                for i in range(60):
                    t = i * .05
                    pose = np.array(POSE)
                    if case == "moving":
                        pose[0] += i * .1
                    event = detector.observe(pose, [0.] * 6, requested_at=t, observed_at=t+.001,
                                             in_teleop=True)
                    self.assertIsNone(event)
                    step = .1 if case == "fine" else 1.
                    if case == "neutral_or_clipped" or (case == "interrupted" and i % 12 == 0):
                        step = 0.
                    goal = pose.copy()
                    goal[0] += .1 if case == "tracking" else 1.
                    detector.acknowledge(goal, active=True, measured_step_mm=step,
                                         sent_at=t+.002, ack_at=t+.003)

    def test_tracking_stall_on_menu_blocks_first_soft_stop_resend(self):
        self.limits = replace(self.limits, detect_tracking_stall=True)

        def terminal_observation(*args, **kwargs):
            return {"translation": True} if self.rpc.sent.count("MoveTeleL") == 2 else None

        with self.open_session() as scheduler, patch.object(
                self.task.TrackingStallDetector, "observe", side_effect=terminal_observation):
            self.arm(scheduler)
            self.assertFalse(self.episode(scheduler, XboxSample(1., NEUTRAL), XboxSample(1., NEUTRAL, record=True)))
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleL", "MoveTeleL", "StopTeleOp"])
            self.assertIn("tracking stall", scheduler.error)
            self.assertEqual(scheduler.phase, "fault")
            self.expect_unsaved(scheduler)

    def test_disconnection_before_first_soft_stop_send_discards_episode(self):
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertFalse(self.episode(scheduler, XboxSample(1., NEUTRAL),
                                          XboxSample(1., NEUTRAL, record=True), OSError("unplugged during stop")))
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleL", "MoveTeleL", "StopTeleOp"])
            self.assertIn("unplugged during stop", scheduler.error)
            self.expect_unsaved(scheduler)

    def test_share_cancels_soft_stop_without_fault_or_save(self):
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertFalse(self.episode(scheduler, XboxSample(1., NEUTRAL),
                                          XboxSample(1., NEUTRAL, record=True), XboxSample(1., NEUTRAL, share=True)))
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleL", "MoveTeleL", "StopTeleOp"])
            self.assertEqual(scheduler.phase, "disarmed")
            self.assertTrue(scheduler.stop_confirmed)
            self.expect_unsaved(scheduler)

    def test_first_recorded_goal_has_no_project_sleep_and_changing_goals_keep_spacing(self):
        with self.open_session() as scheduler:
            self.arm(scheduler)
            pauses = []
            goal_pauses = []

            def trace_send():
                goal_pauses.append(list(pauses))
                return common_msgs.Response(code=0)

            self.rpc.fail["MoveTeleL"] = trace_send
            with patch.object(self.task, "monotonic", return_value=1.), patch.object(self.task, "sleep", pauses.append):
                self.assertTrue(self.episode(scheduler, XboxSample(1., (0, -1, 0, 0, 0, 0, 0)),
                                             XboxSample(1., NEUTRAL, record=True)))
            self.assertEqual(goal_pauses[0], [])
            self.assertEqual(goal_pauses[1], [self.xbox.control_dt])
            self.assertEqual(goal_pauses[-1], goal_pauses[1])

    def test_first_target_still_compares_against_fresh_measured_tcp(self):
        with self.open_session() as scheduler:
            self.arm(scheduler)
            update = scheduler.data_collector.update_data_buffer

            def after_observation(**data):
                self.rpc.tcp[0] += 2.  # The first goal still uses the recorded start pose.
                return update(**data)

            with patch.object(scheduler.data_collector, "update_data_buffer", side_effect=after_observation):
                self.assertFalse(self.episode(scheduler))
            self.assertIn("per-period displacement", scheduler.error)
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "StopTeleOp"])
            self.expect_unsaved(scheduler)

    def test_disconnection_stops_and_cannot_auto_rearm(self):
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertFalse(self.episode(scheduler, OSError("unplugged")))
            self.assertIn("unplugged", scheduler.error)
            self.assertTrue(scheduler.stop_confirmed)
            self.source.read.side_effect = lambda: self.sample
            self.sample = XboxSample(1., NEUTRAL)
            self.arm(scheduler)
            self.assertEqual(scheduler.phase, "fault")
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleL", "StopTeleOp"])
            self.expect_unsaved(scheduler)

    def test_stale_snapshot_stops(self):
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertFalse(self.episode(scheduler, XboxSample(0., NEUTRAL)))
            self.assertIn("Stale", scheduler.error)
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleL", "StopTeleOp"])
            self.expect_unsaved(scheduler)

    def test_evdev_descriptor_failure_precedes_ioctls(self):
        from evdev import ecodes
        from select import POLLHUP

        device = Mock(fd=123)
        probe = EvdevXbox(device, ecodes)
        device.capabilities.return_value = {ecodes.EV_ABS: probe.axes,
                                            ecodes.EV_KEY: list(probe.buttons.values())}
        poller = Mock(poll=Mock(return_value=[(123, POLLHUP)]))
        with patch("evdev.InputDevice", return_value=device), patch("scripts.act.xbox.poll", return_value=poller):
            source = EVDEV_CONNECT("fake-xbox")
            with self.assertRaisesRegex(OSError, "descriptor"):
                source.read()
        device.absinfo.assert_not_called()
        device.active_keys.assert_not_called()

    def check_send_failure(self, fail, message):
        self.rpc.fail["MoveTeleL"] = fail
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertFalse(self.episode(scheduler, XboxSample(1., NEUTRAL)))
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleL", "StopTeleOp"])
            self.assertEqual(scheduler.phase, "fault")
            self.assertTrue(scheduler.stop_confirmed)
            self.assertIn(message, scheduler.error)
            self.expect_unsaved(scheduler)
            self.transport.write.assert_not_called()

    def test_sdk_rejects_goal(self):
        self.check_send_failure(lambda: common_msgs.Response(code=39, msg="rejected"), "39")

    def test_grpc_deadline_still_attempts_stop(self):
        self.check_send_failure(Mock(side_effect=DeadlineExceeded()), "MoveTeleL: StatusCode.DEADLINE_EXCEEDED")

    def test_sdk_exception_still_attempts_stop(self):
        self.check_send_failure(Mock(side_effect=OSError("transport error")), "transport error")

    def test_mark7_error_stops_before_next_goal(self):
        self.transport.write.side_effect = OSError("serial write failed")
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertFalse(self.episode(scheduler, XboxSample(1., NEUTRAL)))
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleL", "StopTeleOp"])
            self.assertIn("serial write failed", scheduler.error)
            self.expect_unsaved(scheduler)

    def check_invalid_target(self, goal, message):
        self.config.task_config.extra_config.control_post_process_fn = lambda _: goal
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertFalse(self.episode(scheduler, XboxSample(1., NEUTRAL)))
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "StopTeleOp"])
            self.assertIn(message, scheduler.error)
            self.expect_unsaved(scheduler)

    def test_nonfinite_tcp_is_not_sent(self):
        self.check_invalid_target([np.nan, *POSE[1:]], "finite")

    def test_workspace_is_enforced(self):
        self.check_invalid_target([151., *POSE[1:]], "workspace")

    def test_disabled_workspace_allows_omitted_bounds_and_preserves_sdk_stop(self):
        config = self.tmp / "operation.json"
        options = asdict(self.limits)
        for name in ("enforce_tcp_bounds", "tcp_min_mm", "tcp_max_mm"):
            options.pop(name)
        spec = {"wired_usb_confirmed": True, "limits": options}
        config.write_text(json.dumps(spec))
        with self.assertRaisesRegex(ValueError, "required when enforce_tcp_bounds"):
            self.task.load_operation(config)

        options["enforce_tcp_bounds"] = False
        config.write_text(json.dumps(spec))
        _, self.limits = self.task.load_operation(config)
        self.rpc.tcp = [151., *POSE[1:]]
        np.testing.assert_array_equal(self.limits.pose(self.rpc.tcp), self.rpc.tcp)
        with self.assertRaisesRegex(ValueError, "finite"):
            self.limits.pose([np.nan, *POSE[1:]])
        self.check_send_failure(lambda: common_msgs.Response(code=39, msg="rejected"), "39")

    def test_rotation_step_is_enforced(self):
        self.check_invalid_target([*POSE[:5], 12.], "displacement")

    def test_full_yaw_at_trial_limit_is_not_rejected_by_roundoff(self):
        self.limits = replace(self.limits, linear_mm_s=200., angular_deg_s=28.65)
        self.xbox.max_pos_speed = 0.2
        self.xbox.max_rot_speed = 0.5
        self.xbox.speed_level = 10
        self.rpc.tcp[3:] = [168.65009423, 1.53463917, 15.90675594]
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.assertTrue(self.episode(scheduler, XboxSample(1., (0, 0, 0, 0, -1, 0, 0)),
                                         XboxSample(1., NEUTRAL, record=True)))
            self.assertTrue(scheduler.stop_confirmed)
            self.assertIsNone(scheduler.error)

    def test_translation_step_is_enforced_inside_workspace(self):
        self.check_invalid_target([102., *POSE[1:]], "displacement")

    def test_stop_confirmation_failure_uses_cat2_and_latches_fault(self):
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.rpc.stuck = True
            self.assertFalse(self.episode(scheduler, XboxSample(1., NEUTRAL, share=True)))
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleL", "StopTeleOp", "StopMotion"])
            req = next(req for name, req, _ in self.rpc.calls if name == "StopMotion")
            self.assertEqual(req.category, StopCategory.CAT2)
            self.assertFalse(scheduler.stop_confirmed)
            self.assertEqual(scheduler.phase, "fault")
            self.assertIn("CAT2 Idle unconfirmed", scheduler.error)
            self.expect_unsaved(scheduler)

    def test_sigterm_finishes_via_supported_stop(self):
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.rpc.fail["MoveTeleL"] = lambda: scheduler._signal(signal.SIGTERM, None)
            with self.assertRaises(KeyboardInterrupt):
                self.episode(scheduler)
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleL", "StopTeleOp"])
            self.assertTrue(scheduler.stop_confirmed)
            self.assertTrue(scheduler.shutdown)
            self.expect_unsaved(scheduler)

    def test_keyboard_interrupt_finishes_via_supported_stop(self):
        with self.open_session() as scheduler:
            self.arm(scheduler)
            self.rpc.fail["MoveTeleL"] = Mock(side_effect=KeyboardInterrupt())
            with self.assertRaises(KeyboardInterrupt):
                self.episode(scheduler)
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleL", "StopTeleOp"])
            self.assertTrue(scheduler.stop_confirmed)
            self.expect_unsaved(scheduler)

    def test_home_requires_approval_and_keyboard_two_cannot_arm(self):
        self.assertIsNone(self.limits.home)
        with self.open_session() as scheduler:
            self.assertFalse(scheduler.key("1"))
            self.assertEqual(self.rpc.sent, [])

    def test_approved_home_uses_official_movej_without_arming(self):
        self.limits = replace(self.limits, home=self.task.Home((1, 2, 3, 4, 5, 6), 5, 10, .1, .1))
        with self.open_session() as scheduler:
            before_home = len(self.rpc.calls)
            self.assertTrue(scheduler.key("2"))
            self.assertFalse(scheduler.key("3"))
            self.assertEqual(self.rpc.sent, ["MoveJ"])
            self.assertEqual([name for name, _, _ in self.rpc.calls[before_home:]], [
                "GetControlData", "GetMotionData", "GetControlData", "GetMotionData",
                "MoveJ", "GetControlData", "GetMotionData",
            ])
            self.assertTrue(scheduler.stop_confirmed)
            self.assertFalse(self.xbox.motion_permitted)
            self.assertEqual(self.rpc.joints, [1, 2, 3, 4, 5, 6])

    def test_home_and_p1_allow_releasing_an_accepted_chord_in_either_order(self):
        self.limits = replace(self.limits, home=self.task.Home((1, 2, 3, 4, 5, 6), 5, 10, .1, .1), enable_p1=True)
        neutral = XboxSample(1., NEUTRAL)
        with self.open_session() as scheduler:
            for index, (chord, released) in enumerate((
                    (XboxSample(1., NEUTRAL, view=True, y=True), XboxSample(1., NEUTRAL, view=True)),
                    (XboxSample(1., NEUTRAL, view=True, x=True), XboxSample(1., NEUTRAL, x=True))), 1):
                self.source.read.side_effect = [neutral, chord, chord, released, released, neutral]
                scheduler.poll_operator()
                scheduler.poll_operator()
                scheduler.poll_operator()
                self.assertEqual(self.rpc.sent, ["MoveJ"] * index)
                self.assertTrue(scheduler.stop_confirmed)
                self.assertEqual(scheduler.phase, "disarmed")

    def test_home_still_rejects_non_neutral_stick_before_send(self):
        self.limits = replace(self.limits, home=self.task.Home((1, 2, 3, 4, 5, 6), 5, 10, .1, .1))
        neutral = XboxSample(1., NEUTRAL)
        chord = XboxSample(1., NEUTRAL, view=True, y=True)
        moved = XboxSample(1., (1., 0, 0, 0, 0, 0, 0), view=True)
        with self.open_session() as scheduler:
            self.source.read.side_effect = [neutral, chord, chord, moved]
            scheduler.poll_operator()
            scheduler.poll_operator()
            self.assertEqual(self.rpc.sent, [])
            self.assertIn("not neutral", scheduler.error)

    def test_p1_is_disabled_in_existing_home_configuration(self):
        self.limits = replace(self.limits, home=self.task.Home((1, 2, 3, 4, 5, 6), 5, 10, .1, .1))
        with self.open_session() as scheduler:
            scheduler.poll_operator()
            self.sample = XboxSample(1., NEUTRAL, view=True, x=True)
            scheduler.poll_operator()
            self.assertEqual(self.rpc.sent, [])

    def test_p1_reuses_home_movej_and_preserves_normal_home(self):
        home = self.task.Home((1, 2, 3, 4, 5, 6), 5, 10, .1, .1)
        self.limits = replace(self.limits, home=home, enable_p1=True)
        with self.open_session() as scheduler:
            scheduler.poll_operator()
            self.sample = XboxSample(1., NEUTRAL, x=True)
            scheduler.poll_operator()
            self.assertEqual(self.rpc.sent, [])
            self.sample = XboxSample(1., NEUTRAL, view=True, x=True)
            scheduler.pending_episode = True
            scheduler.poll_operator()
            self.assertEqual(self.rpc.sent, [])
            scheduler.pending_episode = False
            self.sample = XboxSample(1., NEUTRAL)
            scheduler.poll_operator()
            before_move = len(self.rpc.calls)
            self.sample = XboxSample(1., NEUTRAL, view=True, x=True)
            scheduler.poll_operator()
            self.assertEqual([name for name, _, _ in self.rpc.calls[before_move:]], [
                "GetControlData", "GetMotionData", "GetControlData", "GetMotionData",
                "MoveJ", "GetControlData", "GetMotionData",
            ])
            np.testing.assert_allclose(self.rpc.joints, [
                -44.0722, 21.528700000000004, -137.1074, 114.03868843814436, -49.61294711838193,
                55.97122738243202,
            ], rtol=0, atol=1e-5)
            self.assertEqual(scheduler.phase, "disarmed")
            self.assertTrue(scheduler.stop_confirmed)
            self.assertFalse(self.xbox.motion_permitted)
            scheduler.poll_operator()  # Holding the chord does not launch a second move.
            self.assertEqual(self.rpc.sent, ["MoveJ"])
            self.sample = XboxSample(1., NEUTRAL)
            scheduler.poll_operator()
            self.sample = XboxSample(1., NEUTRAL, view=True, y=True)
            scheduler.poll_operator()
            self.assertEqual(self.rpc.joints, [1, 2, 3, 4, 5, 6])
            self.assertEqual(self.rpc.sent, ["MoveJ", "MoveJ"])

    def test_trial_profiles_lock_work_start_routes_but_allow_arm_after_teaching(self):
        profiles = Path(self.task.__file__).parent
        for name in ("work-start-trial.json", "work-start-home-speed-trial.json"):
            _, limits = self.task.load_operation(profiles / name)
            self.assertFalse(limits.arm_start.movej_from_joints_deg)
            self.assertFalse(limits.arm_start.movej_exit_targets)
        self.limits = limits
        with self.open_session() as scheduler:
            scheduler.poll_operator()
            self.sample = XboxSample(1., NEUTRAL, view=True, grasp=True)
            scheduler.poll_operator()
            self.assertEqual(self.rpc.sent, [])
            self.assertEqual(scheduler.phase, "disarmed")

            self.rpc.joints = list(limits.arm_start.joints_deg)
            self.sample = XboxSample(1., NEUTRAL)
            scheduler.poll_operator()
            self.assertFalse(scheduler.key("1"))
            self.assertFalse(scheduler.key("2"))
            self.sample = XboxSample(1., NEUTRAL, view=True, x=True)
            scheduler.poll_operator()
            self.assertEqual(self.rpc.sent, [])
            self.assertEqual(scheduler.phase, "disarmed")

            self.sample = XboxSample(1., NEUTRAL)
            self.arm(scheduler)
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp"])
            self.assertTrue(self.xbox.motion_permitted)

    def test_work_start_requires_explicit_origins_and_exit_names(self):
        for options in ({"movej_from_joints_deg": True}, {"movej_from_joints_deg": [[0.] * 5]},
                        {"movej_from_joints_deg": [[False] * 6]}, {"movej_from_joints_deg": [[np.nan] * 6]},
                        {"movej_exit_targets": "home"}, {"movej_exit_targets": ["anywhere"]}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.task.ArmStart((0.,) * 6, .5, **options)

    def test_commissioning_opens_only_the_selected_5_5_route_for_this_session(self):
        from scripts.act.collect import load_record_profile

        base_path = Path(self.task.__file__).with_name("work-start-trial.json")
        locked = json.loads(base_path.read_text())
        # Endpoints of the reviewed Home-to-work-start joint sweep.
        self.assertEqual(locked["limits"]["home"]["joints_deg"],
                         [0.005221, 40.003174, -129.99664, 90.00087, 0.000435, 90.507])
        self.assertEqual(locked["limits"]["arm_start"]["joints_deg"],
                         [43.849361, 22.962401, -137.340755, 66.737001, 48.938397, 123.705194])
        for direction in ("from-home", "to-home"):
            with self.subTest(direction=direction):
                path, spec, limits = load_record_profile(None, direction)
                self.assertEqual(path.resolve(), base_path.resolve())
                self.assertEqual((limits.home.vel_ratio, limits.home.acc_ratio), (5, 5))
                expected = copy.deepcopy(locked)
                routes = expected["limits"]["arm_start"]
                if direction == "from-home":
                    routes["movej_from_joints_deg"] = [expected["limits"]["home"]["joints_deg"]]
                else:
                    routes["movej_exit_targets"] = ["home"]
                self.assertEqual(spec, expected)
                self.assertEqual(limits.arm_start.movej_from_joints_deg,
                                 tuple(tuple(q) for q in routes["movej_from_joints_deg"]))
                self.assertEqual(limits.arm_start.movej_exit_targets, tuple(routes["movej_exit_targets"]))
        self.assertEqual(load_record_profile(base_path, None)[1], locked)
        with self.assertRaises(ValueError):
            load_record_profile(base_path.with_name("work-start-home-speed-trial.json"), "from-home")
        changed = self.tmp / "changed-template.json"
        for section, key, value in (("home", "vel_ratio", 16.), ("arm_start", "tolerance_deg", 1.),
                                    ("home", "joints_deg", [1., *locked["limits"]["home"]["joints_deg"][1:]]),
                                    ("arm_start", "joints_deg", [44., *locked["limits"]["arm_start"]["joints_deg"][1:]]),
                                    ("arm_start", "movej_exit_targets", ["p1"])):
            with self.subTest(section=section, changed=key), patch("scripts.act.collect.WORK_START_TRIAL", changed):
                template = copy.deepcopy(locked)
                template["limits"][section][key] = value
                changed.write_text(json.dumps(template))
                with self.assertRaises(ValueError):
                    load_record_profile(None, "from-home")

    def test_commissioning_entry_from_p1_needs_manual_home_then_view_a(self):
        from scripts.act.collect import _save_record_trace, load_record_profile
        from tools.diagnostics.release_trace import ReleaseTrace

        _, spec, self.limits = load_record_profile(None, "from-home")
        self.rpc.joints = list(self.task._P1_JOINTS_DEG)
        neutral = XboxSample(1., NEUTRAL)
        enter = XboxSample(1., NEUTRAL, view=True, grasp=True)
        trace = ReleaseTrace()
        with self.open_session(release_trace=trace) as scheduler:
            scheduler.poll_operator()
            self.sample = enter
            scheduler.poll_operator()
            self.assertEqual(self.rpc.sent, [])
            self.sample = neutral
            self.assertTrue(scheduler.key("1"))
            scheduler.poll_operator()
            self.sample = enter
            scheduler.poll_operator()
            scheduler.poll_operator()
            self.sample = neutral
            self.assertFalse(scheduler.key("1"))
            self.assertEqual(self.rpc.sent, ["MoveJ", "MoveJ"])
            moves = [msg for name, msg, _ in self.rpc.calls if name == "MoveJ"]
            for move, q in zip(moves, (self.limits.home.joints_deg, self.limits.arm_start.joints_deg)):
                np.testing.assert_allclose(move.target.j_target, q, rtol=0, atol=1e-5)
                self.assertEqual((move.vel_ratio, move.acc_ratio), (5, 5))
            self.assertEqual(scheduler.phase, "disarmed")
            self.assertFalse(self.xbox.motion_permitted)
        path = self.tmp / "trace.json"
        _save_record_trace(trace, path, "from-home", spec, True)
        arrivals = [e for e in json.loads(path.read_text())["teleop_events"] if e["event"] == "work_start_movej_reached"]
        self.assertEqual([e["target"] for e in arrivals], ["Work start"])
        np.testing.assert_allclose(arrivals[0]["measured_q_deg"], self.limits.arm_start.joints_deg,
                                   rtol=0, atol=1e-5)
        _, saved_spec, saved_limits = load_record_profile(self.tmp / "trace.from-home.candidate.json", None)
        self.assertEqual(saved_spec, spec)
        self.assertEqual(saved_limits, self.limits)

    def test_return_candidate_requires_correct_arrival_and_clean_exit_and_preserves_files(self):
        from scripts.act.collect import _save_record_trace, load_record_profile
        from tools.diagnostics.release_trace import ReleaseTrace

        _, spec, self.limits = load_record_profile(None, "to-home")
        trace = ReleaseTrace()
        self.rpc.joints = list(self.limits.arm_start.joints_deg)
        with self.open_session(release_trace=trace) as scheduler:
            self.assertTrue(scheduler.key("1"))
            self.assertEqual(self.rpc.sent, ["MoveJ"])
            self.assertTrue(scheduler.stop_confirmed)
            self.assertEqual(scheduler.phase, "disarmed")
        for stem, direction, evidence, clean in (("return", "to-home", trace, True),
                                                 ("fault", "to-home", trace, False),
                                                 ("opposite", "from-home", trace, True),
                                                 ("missing", "to-home", ReleaseTrace(), True)):
            with self.subTest(stem=stem):
                path = self.tmp / f"{stem}.json"
                _save_record_trace(evidence, path, direction, spec, clean)
                self.assertTrue(path.is_file())
                self.assertEqual(path.with_suffix(f".{direction}.candidate.json").exists(), stem == "return")

        existing = self.tmp / "preserve.to-home.candidate.json"
        existing.write_text("prior operator file")
        _save_record_trace(trace, self.tmp / "preserve.json", "to-home", spec, True)
        self.assertEqual(existing.read_text(), "prior operator file")

    def test_field_copy_allows_manually_requested_round_trips_after_both_directions_pass(self):
        from scripts.act.collect import load_record_profile

        _, entry, _ = load_record_profile(None, "from-home")
        _, exit_spec, _ = load_record_profile(None, "to-home")
        entry["limits"]["arm_start"]["movej_exit_targets"] = exit_spec["limits"]["arm_start"]["movej_exit_targets"]
        field = self.tmp / "verified-field.json"
        field.write_text(json.dumps(entry))
        _, _, self.limits = load_record_profile(field, None)
        self.rpc.joints = list(self.limits.home.joints_deg)
        with self.open_session() as scheduler:
            for _ in range(2):
                for button in ("grasp", "y"):
                    self.sample = XboxSample(1., NEUTRAL)
                    scheduler.poll_operator()
                    self.sample = XboxSample(1., NEUTRAL, view=True, **{button: True})
                    scheduler.poll_operator()
            self.assertEqual(self.rpc.sent, ["MoveJ"] * 4)
            np.testing.assert_allclose(self.rpc.joints, self.limits.home.joints_deg, rtol=0, atol=1e-5)
            self.assertEqual(scheduler.phase, "disarmed")
            self.assertFalse(self.xbox.motion_permitted)

    def test_default_record_selects_native_team_and_home_only(self):
        from scripts.act import collect

        for options, sdk_ratios in (([], (.8, 1.)), (["--team-qp", "low"], (.1, .5))):
            with (self.subTest(options=options), patch.object(sys, "argv", ["act record", "--gui", *options]),
                  patch.object(sys.stdin, "isatty", return_value=True),
                  patch("scripts.act.recorder_gui.RecorderWindow") as window,
                  patch.object(collect, "load_work_start_route") as trial_route,
                  patch.object(collect, "_collect") as record):
                window.return_value.run.side_effect = lambda callback: callback()
                collect.main()
                args, _, limits, _ = record.call_args.args
                self.assertEqual(args.joint_solver, "team_qp")
                self.assertEqual((limits.vel_ratio, limits.acc_ratio), sdk_ratios)
                self.assertEqual(limits.home.joints_deg, collect._REVIEWED_HOME)
                self.assertEqual((limits.home.vel_ratio, limits.home.acc_ratio, limits.home.tolerance_deg),
                                 (40., 10., .5))
                self.assertFalse(limits.enable_p1)
                self.assertIsNone(limits.arm_start)
                self.assertEqual(args.movej_work_start.joints_deg, collect._REVIEWED_WORK_START)
                self.assertEqual(args.movej_work_start.movej_exit_targets, ())
                trial_route.assert_not_called()

    def test_team_startup_auto_arms_only_after_neutral_and_sends_no_motion(self):
        with self.open_team_session(operational=True) as session:
            dispatches = 0

            def read_controller():
                nonlocal dispatches
                if self.source.read.call_count == 1:
                    return XboxSample(1., (1., 0., 0., 0., 0., 0., 0.))
                if self.source.read.call_count == 2:
                    self.assertEqual(self.rpc.sent, [])
                if session.phase == "armed":
                    dispatches += 1
                    return XboxSample(1., NEUTRAL, share=dispatches == 2)
                return XboxSample(1., NEUTRAL)

            self.source.read.side_effect = read_controller

            def end_session():
                if session.stop_confirmed and session.phase == "disarmed" and dispatches >= 2:
                    return signal.SIGTERM
                self.assertLess(self.source.read.call_count, 80, "Startup did not reach neutral teleop")

            self.assertTrue(session.run(lambda: "", pending_signal=end_session), session.error)
            self.assertEqual(dispatches, 2)
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 1)
            self.assertNotIn("MoveTeleJ", self.rpc.sent)
            self.assertNotIn("MoveJ", self.rpc.sent)
            self.transport.write.assert_not_called()

    def test_team_home_ignores_controls_then_arms_on_neutral_unless_manually_disarmed(self):
        home = self.task.Home((1, 2, 3, 4, 5, 6), 16, 5, .5, .15)
        self.limits = replace(self.limits, home=home)
        neutral = XboxSample(1., NEUTRAL)
        chord = XboxSample(1., NEUTRAL, view=True, y=True)

        def move_home():
            # Ordinary inputs first appear after MoveJ. The confirmation reads
            # this exact sample before the simulated operator releases the controls.
            self.sample = XboxSample(1., (1., 0., 0., 0., 1., 0., 0.),
                                     view=True, y=True, rb=True, record=True, grasp=True)
            self.rpc.joints = list(home.joints_deg)
            return common_msgs.Response(code=0)

        self.rpc.fail["MoveJ"] = move_home
        with self.open_team_session(operational=True) as session:
            self.arm(session)
            self.assertEqual(session.phase, "armed", session.error)
            self.sample = chord
            self.assertFalse(session.exec_collection())
            self.assertEqual(session.phase, "disarmed", session.error)
            self.assertTrue(session.stop_confirmed)
            session.poll_operator()  # Motion and buttons remain held after arrival.
            self.assertEqual(session.phase, "disarmed")
            self.assertEqual(self.rpc.sent.count("MoveJ"), 1)
            self.sample = neutral
            session.poll_operator()
            self.assertEqual(session.phase, "armed", session.error)
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 2)
            self.assertNotIn("MoveTeleJ", self.rpc.sent)
            self.transport.write.assert_not_called()
            self.assertAlmostEqual(self.xbox.translation_speed * 1000, 30.)
            self.assertFalse(self.xbox.recording_active)
            self.expect_unsaved(session)

            self.sample = XboxSample(1., NEUTRAL, share=True)
            self.assertFalse(session.exec_collection())
            self.sample = neutral
            session.poll_operator()
            self.sample = chord
            session.poll_operator()  # Manual Home is still available while disarmed.
            self.sample = neutral
            session.poll_operator()
            self.assertEqual(session.phase, "disarmed", session.error)
            self.assertEqual(self.rpc.sent.count("MoveJ"), 2)
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 2)

    def test_team_home_share_interrupts_movej_and_prevents_auto_arm(self):
        self.limits = replace(self.limits, home=self.task.Home((1, 2, 3, 4, 5, 6), 16, 5, .5, .15))

        def stop_during_move():
            self.sample = XboxSample(1., NEUTRAL, share=True)
            return common_msgs.Response(code=0)

        self.rpc.fail["MoveJ"] = stop_during_move
        with self.open_team_session(operational=True) as session:
            self.arm(session)
            self.sample = XboxSample(1., NEUTRAL, view=True, y=True)
            self.assertFalse(session.exec_collection())
            self.assertTrue(session.stop_confirmed, session.error)
            self.assertEqual(self.rpc.sent[-2:], ["MoveJ", "StopMotion"])
            request, = [req for name, req, _ in self.rpc.calls if name == "StopMotion"]
            self.assertEqual(request.category, StopCategory.CAT2)
            self.sample = XboxSample(1., NEUTRAL)
            session.poll_operator()
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 1)
            self.transport.write.assert_not_called()
            self.expect_unsaved(session)

    def test_qp_view_a_uses_default_home_entry_and_arm_is_independent(self):
        from scripts.act import collect

        model = self.joint_fixture(qp=True)
        with (patch.object(sys, "argv", ["act record", "--gui", "--trial-qp"]),
              patch.object(sys.stdin, "isatty", return_value=True),
              patch("scripts.act.recorder_gui.RecorderWindow") as window, patch.object(collect, "_collect") as record):
            window.return_value.run.side_effect = lambda callback: callback()
            collect.main()
        args, _, self.limits, _ = record.call_args.args
        route = args.movej_work_start
        _, _, commissioned = collect.load_record_profile(None, "from-home")
        self.assertEqual((self.limits.home, route), (commissioned.home, commissioned.arm_start))
        self.assertIsNone(self.limits.arm_start)
        self.assertEqual(collect.load_work_start_route(None, self.limits, "192.0.2.1"), (self.limits, None))
        with self.assertRaisesRegex(ValueError, "robot IP"):
            collect.load_work_start_route(collect.QP_WORK_START_ROUTE, self.limits, "192.0.2.1")
        chord = XboxSample(1., NEUTRAL, view=True, grasp=True)
        with self.open_session(joint_controller=model, work_start_route=route) as session:
            self.arm(session)  # Current measured joints are neither Home nor the work start.
            self.assertEqual(session.phase, "armed")
            self.sample = XboxSample(1., NEUTRAL)
            self.arm(session)
            self.assertEqual(session.phase, "disarmed")
            self.sample = XboxSample(1., NEUTRAL)
            session.poll_operator()
            self.sample = chord
            session.poll_operator()
            self.assertNotIn("MoveJ", self.rpc.sent)
            self.assertIn("requires Home", session.episode_result)
            self.rpc.joints = list(self.limits.home.joints_deg)
            self.sample = XboxSample(1., NEUTRAL)
            session.poll_operator()
            self.sample = chord
            session.poll_operator()
            self.assertEqual(session.phase, "disarmed")
            self.assertTrue(session.stop_confirmed)
            np.testing.assert_allclose(self.rpc.joints, route.joints_deg, rtol=0, atol=1e-5)
            self.sample = XboxSample(1., NEUTRAL)
            session.poll_operator()
            self.sample = XboxSample(1., NEUTRAL, view=True, y=True)
            session.poll_operator()  # The selected entry profile contains no reverse permission.
            self.assertEqual(self.rpc.sent.count("MoveJ"), 1)
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 1)

    def test_approved_work_start_round_trip_requires_separate_requests(self):
        from tools.diagnostics.release_trace import ReleaseTrace

        home = self.task.Home((1, 2, 3, 4, 5, 6), 5, 10, .1, .1)
        start = self.task.ArmStart((6, 5, 4, 3, 2, 1), .25,
                                   movej_from_joints_deg=(home.joints_deg,), movej_exit_targets=("home",))
        self.limits = replace(self.limits, home=home, enable_p1=True, arm_start=start)
        self.rpc.joints = list(home.joints_deg)
        self.rpc.joints[0] += .25
        chord = XboxSample(1., NEUTRAL, view=True, grasp=True)
        trace = ReleaseTrace()
        with self.open_session(release_trace=trace) as scheduler:
            scheduler.poll_operator()
            scheduler.pending_episode = True
            self.sample = chord
            scheduler.poll_operator()
            scheduler.pending_episode = False
            scheduler.poll_operator()
            self.assertEqual(self.rpc.sent, [])

            self.sample = XboxSample(1., NEUTRAL)
            scheduler.poll_operator()
            self.sample = chord
            scheduler.poll_operator()
            scheduler.poll_operator()
            self.assertEqual(self.rpc.sent, ["MoveJ"])
            self.assertEqual(self.rpc.joints, list(start.joints_deg))
            self.assertTrue(scheduler.stop_confirmed)
            self.assertEqual(scheduler.phase, "disarmed")
            self.assertFalse(self.xbox.motion_permitted)
            self.assertEqual(scheduler.robot_config.robot_params[scheduler.robot_ids[0]]["home_pos"],
                             list(home.joints_deg))
            self.sample = XboxSample(1., NEUTRAL)
            scheduler.poll_operator()
            self.sample = XboxSample(1., NEUTRAL, view=True, x=True)
            scheduler.poll_operator()
            self.assertEqual(self.rpc.sent, ["MoveJ"])
            self.sample = XboxSample(1., NEUTRAL)
            self.assertTrue(scheduler.key("1"))
            self.assertEqual(self.rpc.joints, list(home.joints_deg))
            self.assertEqual(self.rpc.sent, ["MoveJ", "MoveJ"])
            self.assertEqual(scheduler.phase, "disarmed")
            self.assertFalse(self.xbox.motion_permitted)
            self.transport.write.assert_not_called()
        path = self.tmp / "movej.json"
        trace.save(path)
        self.assertEqual([move["target"] for move in json.loads(path.read_text())["home_moves"]],
                         ["Work start", "Home"])

    def test_work_start_rechecks_origin_on_final_movej_idle_read(self):
        home = self.task.Home((0,) * 6, 5, 10, .1, .1)
        start = self.task.ArmStart((1, 2, 3, 4, 5, 6), .5,
                                   movej_from_joints_deg=(home.joints_deg,), movej_exit_targets=("home",))
        self.limits = replace(self.limits, home=home, arm_start=start)
        with self.open_session() as scheduler:
            def drift_after_idle_read():
                self.rpc.joints[3] += .51
                del self.rpc.fail["GetMotionData"]
                return rtde_msgs.MotionData()

            for origin, chord in ((home.joints_deg, XboxSample(1., NEUTRAL, view=True, grasp=True)),
                                  (start.joints_deg, XboxSample(1., NEUTRAL, view=True, y=True))):
                with self.subTest(origin=origin):
                    self.rpc.joints = list(origin)
                    self.sample = XboxSample(1., NEUTRAL)
                    scheduler.poll_operator()
                    self.rpc.fail["GetMotionData"] = drift_after_idle_read
                    self.sample = chord
                    scheduler.poll_operator()
                    self.assertAlmostEqual(self.rpc.joints[3], origin[3] + .51)
                    self.assertEqual(self.rpc.sent, [])
                    self.assertEqual(scheduler.phase, "disarmed")
                    self.assertFalse(self.xbox.motion_permitted)
            self.sample = XboxSample(1., NEUTRAL)
            self.assertTrue(scheduler.key("1"))  # An independent Home request at an ordinary source.
            self.assertEqual(self.rpc.sent, ["MoveJ"])
            self.assertEqual(self.rpc.joints, list(home.joints_deg))

    def test_p1_exit_permission_does_not_authorize_reverse_route(self):
        home = self.task.Home((0,) * 6, 5, 10, .1, .1)
        start = self.task.ArmStart((1, 2, 3, 4, 5, 6), .5, movej_exit_targets=("p1",))
        self.limits = replace(self.limits, home=home, enable_p1=True, arm_start=start)
        self.rpc.joints = list(start.joints_deg)
        with self.open_session() as scheduler:
            scheduler.poll_operator()
            self.assertFalse(scheduler.key("1"))
            self.sample = XboxSample(1., NEUTRAL, view=True, x=True)
            scheduler.poll_operator()
            np.testing.assert_allclose(self.rpc.joints, self.task._P1_JOINTS_DEG, rtol=0, atol=1e-5)
            self.sample = XboxSample(1., NEUTRAL)
            scheduler.poll_operator()
            self.sample = XboxSample(1., NEUTRAL, view=True, grasp=True)
            scheduler.poll_operator()
            self.assertEqual(self.rpc.sent, ["MoveJ"])
            self.assertEqual(scheduler.phase, "disarmed")

    def test_work_start_arrival_must_meet_arm_tolerance(self):
        from tools.diagnostics.release_trace import ReleaseTrace

        home = self.task.Home((0,) * 6, 5, 10, 1., .04)
        start = self.task.ArmStart((1, 2, 3, 4, 5, 6), .1, movej_from_joints_deg=(home.joints_deg,))
        self.limits = replace(self.limits, home=home, arm_start=start)

        def miss_work_start():
            self.rpc.joints = list(start.joints_deg)
            self.rpc.joints[3] += .2
            return common_msgs.Response(code=0)

        self.rpc.fail["MoveJ"] = miss_work_start
        trace = ReleaseTrace()
        with self.open_session(release_trace=trace) as scheduler:
            scheduler.poll_operator()
            self.sample = XboxSample(1., NEUTRAL, view=True, grasp=True)
            scheduler.poll_operator()
            self.assertEqual(self.rpc.sent, ["MoveJ", "StopMotion"])
            self.assertEqual(scheduler.phase, "fault")
            self.assertTrue(scheduler.stop_confirmed)
            self.assertFalse(self.xbox.motion_permitted)
        failed, = [e for e in trace.save(self.tmp / "movej.json")["teleop_events"]
                   if e["event"] == "work_start_movej_failed"]
        self.assertIn("target and Idle unconfirmed", failed["error"])
        self.assertTrue(failed["idle_stop_confirmed"])

    def test_work_start_reports_xbox_input_that_interrupted_movej(self):
        from scripts.act.collect import load_work_start_route, MEASURED_TRANSLATION_PROFILE
        from tools.diagnostics.release_trace import ReleaseTrace

        spec, limits = self.task.load_operation(MEASURED_TRANSLATION_PROFILE)
        self.limits, route = load_work_start_route(None, limits, spec["devices"]["ip"])
        self.rpc.joints = list(self.limits.home.joints_deg)
        axes = (0., .5, 0., 0., 0., 0., 0.)

        def move_then_stick_input():
            self.sample = XboxSample(1., axes)
            return common_msgs.Response(code=0)

        self.rpc.fail["MoveJ"] = move_then_stick_input
        trace = ReleaseTrace()
        with self.open_session(release_trace=trace, work_start_route=route) as session:
            session.poll_operator()
            self.sample = XboxSample(1., NEUTRAL, view=True, grasp=True)
            session.poll_operator()
            self.assertEqual(self.rpc.sent, ["MoveJ", "StopMotion"])
        event = trace.save(self.tmp / "input.json")["teleop_events"][-1]
        self.assertEqual(event["event"], "work_start_movej_failed")
        self.assertEqual(event["error"], "Xbox during Work start: input not neutral")
        self.assertEqual(tuple(event["last_valid_xbox_sample"]["axes"]), axes)
        self.assertTrue(event["idle_stop_confirmed"])

    def test_managed_recorder_buttons_save_resume_discard_and_protect_files(self):
        from scripts.act.collect import _gui_key, collection_config
        from scripts.act.dataset import CAMERAS, Dataset, TASK, create_dataset, totals, validate
        from scripts.act.recorder_gui import RecorderWindow
        from scripts.act.recording_timing import RecordingTiming

        dataset_id = create_dataset(self.tmp, "Basket")
        resumed = Dataset(self.tmp, dataset_id)
        try:
            with self.assertRaises(BlockingIOError):
                Dataset(self.tmp, dataset_id)
        finally:
            resumed.close()
        window = RecorderWindow(self.tmp)
        self.camera.get_all.return_value["rgb"] = np.zeros((480, 640, 3), dtype=np.uint8)
        self.camera.last_read = None
        cameras = dict.fromkeys(CAMERAS, self.camera)
        home = self.task.Home((0, 0, 0, 0, 0, 0), 5, 10, .1, .1)

        def create_viz(collector):
            number = collector.traj_num - 1
            (Path(collector.DATA_VIZ_DIR) / f"{number}_cam1.mp4").write_bytes(b"test visualization")

        self.collector.TeleopDataCollector.visualize_last_data.side_effect = create_viz
        with ExitStack() as writer:
            dataset = Dataset(self.tmp, dataset_id)
            writer.callback(dataset.close)
            timing = RecordingTiming(dataset.path / "timing", cameras)
            self.xbox.recorder_action = lambda: window.take_button(timing.rows)
            with self.task.guarded_xbox_scheduler(
                collection_config(dataset.path), robot=self.robot, xbox=self.xbox,
                mark7=self.gripper, limits=replace(self.limits, home=home),
                lock_path=self.tmp / "test.lock", camera=cameras, recording_timing=timing,
            ) as session:
                self.assertTrue(session.select_dataset(dataset))
                window.buttons.put(("record", timing.rows))
                self.assertFalse(session.exec_collection())
                self.assertEqual(self.rpc.sent, [])
                self.assertEqual(window.take_button(timing.rows), "record")

                def record():
                    self.source.read.side_effect = lambda: self.sample
                    self.sample = XboxSample(1., NEUTRAL)
                    self.arm(session)
                    responses = iter(("record", "record", None, "stop"))

                    def button():
                        window.buttons.put((next(responses), timing.rows))
                        return window.take_button(timing.rows)

                    samples = iter((XboxSample(1., (1., 0., 0., 0., 0., 0., 0.)), XboxSample(1., NEUTRAL)))
                    self.source.read.side_effect = lambda: next(samples, XboxSample(1., NEUTRAL))
                    with patch.object(self.xbox, "recorder_action", side_effect=button):
                        self.assertTrue(session.exec_collection())
                    self.assertTrue(session.stop_confirmed)
                    self.assertEqual(session.data_collector.traj_len, 2)

                record()
                window.commands.put(("create", "Blocked while pending"))
                self.assertEqual(_gui_key(window, session, writer, self.tmp), "")
                self.assertEqual(len(list(self.tmp.glob("*/manifest.json"))), 1)
                window.commands.put(("save", timing.rows))
                self.assertTrue(session.key(_gui_key(window, session, writer, self.tmp)))
                self.assertEqual(dataset.next_episode, 1)
                self.assertEqual(totals(dataset.manifest)[:2], (1, 2))
                self.assertEqual(dataset.manifest["episodes"][0]["start_pose"], "home")
                self.assertEqual(dataset.manifest["episodes"][0]["visualizations"],
                                 [f"viz/{TASK}/0_cam1.mp4"])
                self.assertEqual(len(validate(dataset.path)), 1)
                first = dataset.path / "data" / TASK / "0.h5"
                first_data = first.read_bytes()
                writer.close()
                dataset = Dataset(self.tmp, dataset_id)
                writer.callback(dataset.close)
                self.assertTrue(session.select_dataset(dataset))
                self.assertEqual(session.data_collector.traj_num, 1)
                record()
                collision = first.with_name("1.h5")
                collision.write_bytes(b"original")
                self.assertFalse(session.key("s"))
                self.assertEqual(collision.read_bytes(), b"original")
                self.assertTrue(session.pending_episode)
                collision.unlink()
                window.commands.put(("discard", timing.rows))
                self.assertTrue(session.key(_gui_key(window, session, writer, self.tmp)))
                self.assertEqual(dataset.next_episode, 1)
                self.assertFalse(collision.exists())
                record()
                self.assertTrue(session.key("s"))
                self.assertEqual([e["episode"] for e in dataset.manifest["episodes"]], [0, 1])
                self.assertEqual(first.read_bytes(), first_data)
                window.commands.put(("create", "Second dataset"))
                self.assertEqual(_gui_key(window, session, writer, self.tmp), "")
                self.assertEqual(session.dataset.manifest["name"], "Second dataset")
                self.assertEqual(session.data_collector.traj_num, 0)
                window.commands.put(("select", dataset_id))
                self.assertEqual(_gui_key(window, session, writer, self.tmp), "")
                self.assertEqual(session.data_collector.traj_num, 2)

    def test_old_operation_json_preserves_p1_opt_in(self):
        config = self.tmp / "old.json"
        limits = asdict(self.limits)
        limits.pop("enable_p1")
        limits["enable_candidate_a"] = True
        config.write_text(json.dumps({"wired_usb_confirmed": True, "limits": limits}))
        self.assertTrue(self.task.load_operation(config)[1].enable_p1)
        limits["enable_p1"] = False
        config.write_text(json.dumps({"wired_usb_confirmed": True, "limits": limits}))
        self.assertFalse(self.task.load_operation(config)[1].enable_p1)

    def test_gui_main_thread_interrupt_stops_collector_waiting_for_menu(self):
        from scripts.act.recorder_gui import RecorderWindow

        window = RecorderWindow(self.tmp)
        waiting, interrupted = Event(), Event()
        previous_handler = signal.getsignal(signal.SIGINT)

        def collect():
            self.assertIsNot(current_thread(), main_thread())
            with self.open_session() as scheduler:
                self.arm(scheduler)
                self.sample = XboxSample(1., NEUTRAL)
                read_frame = scheduler.collect_buffer

                def first_frame():
                    waiting.set()
                    self.assertTrue(interrupted.wait(2))
                    return read_frame()

                with patch.object(scheduler, "collect_buffer", side_effect=first_frame):
                    ok = scheduler.run(lambda: "", pending_signal=lambda: window.pending_signal)
                return ok, scheduler.stop_confirmed, scheduler.pending_episode

        def view(start_worker, _worker_finished):
            self.assertIs(current_thread(), main_thread())
            start_worker()
            try:
                self.assertTrue(waiting.wait(2))
                signal.raise_signal(signal.SIGINT)
            finally:
                interrupted.set()

        with patch.object(window, "_window", side_effect=view):
            self.assertEqual(window.run(collect), (False, True, False))
        self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "StopTeleOp"])
        self.assertIs(signal.getsignal(signal.SIGINT), previous_handler)

    def test_unapproved_limits_never_call_sdk_and_lock_is_exclusive(self):
        self.limits = replace(self.limits, approved=False)
        with self.assertRaises(ValueError), self.open_session():
            self.fail("unapproved")
        self.assertEqual(self.rpc.calls, [])
        self.limits = replace(self.limits, approved=True)
        with self.open_session():
            with self.assertRaises(BlockingIOError), self.open_session():
                self.fail("second owner")

    def test_initial_teleop_is_not_stopped_or_taken_over(self):
        self.rpc.mode = common_msgs.TELE_OP
        with self.assertRaisesRegex(RuntimeError, "Idle"), self.open_session():
            self.fail("unexpected takeover")
        self.assertEqual(self.rpc.sent, [])

    def test_discard_only_without_camera_or_mark7(self):
        from helper.config_utils import CAMERA_CONFIG

        self.config.task_config.camera_config = CAMERA_CONFIG(cam_params={})
        self.config.data_to_collect["camera"] = {}
        with self.task.guarded_xbox_scheduler(
                self.config, robot=self.robot, xbox=self.xbox, mark7=None,
                limits=self.limits, lock_path=self.tmp / "test.lock") as scheduler:
            self.arm(scheduler)
            self.assertTrue(self.episode(scheduler, XboxSample(1., NEUTRAL), XboxSample(1., NEUTRAL, record=True)))
            self.source.read.side_effect = lambda: self.sample
            keys = iter(("s", "", "e"))

            def read_key():
                try:
                    return next(keys)
                except StopIteration:
                    scheduler._signal(signal.SIGINT, None)

            with redirect_stdout(StringIO()) as output:
                self.assertTrue(scheduler.run(read_key, allow_save=False))
            self.assertEqual(output.getvalue(), "Not saved\n")
            self.expect_normal_replay(recording_reads=["GetControlData", "GetTeleOpState"])
            self.expect_unsaved(scheduler)

    def test_release_trace_reuses_the_official_recording_frames_and_sdk_calls(self):
        from tools.diagnostics.release_trace import ReleaseTrace

        trace = ReleaseTrace()
        self.xbox.input_observer = trace.observe_input
        profile = (0., -1., 0., 0., 0., 0., 0.)
        trace_path = self.tmp / "trace.json"
        camera_reads = []

        def read_camera():
            camera_reads.append(self.task.monotonic())
            return self.camera.get_all.return_value

        self.camera.get_all.side_effect = read_camera
        with self.task.guarded_xbox_scheduler(
                self.config, robot=self.robot, xbox=self.xbox, mark7=self.gripper,
                limits=self.limits, lock_path=self.tmp / "test.lock", camera={"wrist": self.camera},
                release_trace=trace) as scheduler:
            self.arm(scheduler)
            self.assertTrue(self.episode(scheduler, XboxSample(1., profile, raw_axes=(0, -100, 0, 0, 0, 0, 0)),
                                         XboxSample(1., NEUTRAL), XboxSample(1., NEUTRAL, record=True)),
                            scheduler.error)
            self.assertFalse(trace_path.exists())

        trace.save(trace_path)
        report = json.loads(trace_path.read_text())
        initial, active, neutral = report["frames"]
        for row in report["frames"]:
            self.assertLessEqual(row["frame_at_s"], row["observation_requested_at_s"])
            self.assertLessEqual(row["observation_requested_at_s"], row["observation_at_s"])
            self.assertTrue(any(row["observation_at_s"] <= at <= row["sent_at_s"] for at in camera_reads))
        self.assertEqual([initial["frame"], active["frame"], neutral["frame"]], [1, 2, 3])
        self.assertEqual(active["xbox"]["raw_axes"][1], -100)
        self.assertEqual(active["translation_input"], [1., 0., 0.])
        self.assertNotEqual(initial["target_tcp_mm_deg"], active["target_tcp_mm_deg"])
        self.assertEqual(active["measured_tcp_mm_deg"], initial["measured_tcp_mm_deg"])
        self.assertEqual(active["op_state"], common_msgs.TELE_OP)
        self.assertTrue(active["teleop_readback"]["method_ok"])
        self.assertEqual(active["target_tcp_mm_deg"], neutral["target_tcp_mm_deg"])
        self.assertEqual(neutral["measured_tcp_mm_deg"], POSE)
        self.assertEqual(neutral["measured_joints_deg"], [0.] * 6)
        self.assertGreater(neutral["position_error_mm"], 0.)
        self.assertFalse(report["releases"][0]["target_changed_after_neutral"])
        self.assertGreaterEqual(neutral["response_at_s"], neutral["sent_at_s"])
        attempt, = report["collection_attempts"]
        self.assertEqual(attempt["send_attempts"], 3)
        self.assertEqual(attempt["accepted_moves"], 3)
        self.assertEqual(attempt["buffered_frames_before_disposition"], 3)
        self.assertEqual(report["motion_reads"][-1]["motion_queue_size"], 0)
        moves = [index for index, (name, _, _) in enumerate(self.rpc.calls) if name == "MoveTeleL"]
        for start, end in zip(moves[:2], moves[1:3]):
            self.assertEqual([name for name, _, _ in self.rpc.calls[start + 1:end]],
                             ["GetControlData", "GetTeleOpState"])

    def test_fault_snapshot_keeps_rpc_intervals_on_partial_firmware_support(self):
        from tools.diagnostics.task_absolute_check import inspect_sdk

        sdk = Mock(spec=IndyDCP3)
        for channel in ("rtde", "control", "config", "device"):
            setattr(sdk, channel, Mock())
        for name in dir(IndyDCP3):
            if name.startswith("get_"):
                getattr(sdk, name).return_value = {}
        sdk.get_joint_limit_config.side_effect = RuntimeError("UNIMPLEMENTED")
        sdk.get_safety_limits.return_value = {"joint_upper_limits": [175.] * 6}
        output = StringIO()
        with patch("neuromeka.IndyDCP3", return_value=sdk), redirect_stdout(output):
            inspect_sdk("test", .5, fault_details=True)
        report = json.loads(output.getvalue())
        self.assertIn("UNIMPLEMENTED", report["read_errors"]["joint_limits"])
        self.assertEqual(report["safety_limits"]["joint_upper_limits"][3], 175.)
        for key, start in report["requested_host_s"].items():
            self.assertLessEqual(start, report["observed_host_s"][key])
        self.assertTrue(all(call[0].startswith("get_") for call in sdk.method_calls))

    def test_release_trace_separates_joint_request_fk_ack_and_observation(self):
        from tools.diagnostics.release_trace import ReleaseTrace

        trace = ReleaseTrace()
        trace.begin_episode()
        measured = np.array(POSE)
        requested = measured + [3., 0., 0., 0., 0., 0.]
        q = np.array([.123456789, 2., 3., 4., 5., 6.], dtype=np.float32)
        for tick, (mm, reply) in enumerate(((1., {"code": "0"}), (2., {"code": "9"}), (3., None))):
            fk_pose = measured + [mm, 0., 0., 0., 0., 0.]
            trace.observe_frame(tick, tick + .001, measured, [0.] * 6, requested_at=tick,
                                qdes=None if tick == 0 else [float(tick)] * 6)
            trace.record_send(tick + .002, None if reply is None else tick + .003, fk_pose, reply,
                              requested_tcp=requested, joint_target=q, solve_s=.0007)
        requested[0] = q[0] = fk_pose[0] = -1.
        trace.finish_episode(frames=3, phase="fault", error="test", stop_confirmed=True)
        report = trace.save(self.tmp / "joint-attempts.json")
        self.assertIn("MoveTeleJ", report["scope"])
        frames = report["frames"]
        self.assertEqual([row["acked"] for row in frames], [True, False, False])
        self.assertEqual([row["sdk_code"] for row in frames], ["0", "9", None])
        self.assertEqual([row["controller_qdes_deg"] for row in frames], [None, [1.] * 6, [2.] * 6])
        self.assertEqual([row["target_tcp_mm_deg"][0] for row in frames], [101., 102., 103.])
        self.assertEqual([row["position_error_mm"] for row in frames], [None, 1., 1.])
        for row in frames:
            self.assertEqual(row["requested_tcp_mm_deg"][0], 103.)
            self.assertEqual(row["measured_tcp_mm_deg"], POSE)
            self.assertEqual(row["target_joints_deg"][0], float(np.float32(.123456789)))
            self.assertEqual(row["solve_s"], .0007)
        self.assertEqual(report["collection_attempts"][0]["accepted_moves"], 1)

    def test_joint_sdk_ack_fk_roundtrips_through_rgb_hdf5_and_act_preprocessing(self):
        self.check_joint_recording(self.joint_fixture(), "exact_ik")

    def test_qp_ack_fk_roundtrips_through_rgb_hdf5_and_act_preprocessing(self):
        self.check_joint_recording(self.joint_fixture(j4=175., qp=True), "mobility_qp")

    def test_team_relative_ack_and_neutral_hold_roundtrip_through_rgb_hdf5(self):
        from scripts.act.collect import collection_config
        from scripts.act.dataset import CAMERAS, TASK, validate
        from scripts.act.recording_timing import RecordingTiming
        from scripts.act.team_joint import TeamJointTeleop

        model = self.joint_fixture()
        origin = np.array([-10.5, -21., -120.5, 120., -52.5, 9.5])
        self.limits = replace(self.limits, linear_mm_s=200., angular_deg_s=28.65)
        self.rpc.joints = origin.tolist()
        self.rpc.tcp = model.pose(origin).tolist()
        self.rpc.method = control_msgs.TELE_JOINT_RELATIVE
        train = self.tmp / "train"
        config = collection_config(train)
        config.robot_config.control_dt = self.xbox.control_dt = 1. / 30.
        cameras = {name: Mock(_thread_running=True, last_read=None, get_all=Mock(return_value={
            "rgb": np.full((480, 640, 3), i, np.uint8), "intrinsics": np.eye(3),
        })) for i, name in enumerate(CAMERAS, 1)}
        timing = RecordingTiming(train / "timing", cameras, control_dt_s=config.robot_config.control_dt)
        timing.directory.mkdir(parents=True)
        with self.task.guarded_xbox_scheduler(
                config, robot=self.robot, xbox=self.xbox, mark7=self.gripper, limits=self.limits,
                lock_path=self.tmp / "test.lock", camera=cameras, joint_controller=model,
                team_controller=TeamJointTeleop(), recording_timing=timing) as session:
            self.arm(session)
            self.assertEqual(session.phase, "armed", session.error)
            # Allow measured feedback to differ from the relative command's fixed ARM origin.
            self.rpc.joints[0] += .2
            self.rpc.tcp = model.pose(self.rpc.joints).tolist()
            left = (1., 0., 0., 0., 0., 0., 0.)
            before_ack = []

            def acknowledge_move():
                before_ack.append((self.gripper.last_written_command, session.data_collector.traj_len,
                                   len(timing.rows)))
                return common_msgs.Response(code=0)

            self.rpc.fail["MoveTeleJ"] = acknowledge_move
            self.assertTrue(self.episode(session, XboxSample(1., NEUTRAL, grasp=True),
                                         XboxSample(1., left), XboxSample(1., left),
                                         XboxSample(1., NEUTRAL, open=True),
                                         XboxSample(1., NEUTRAL, record=True)), session.error)
            self.assertEqual(before_ack, [(0, 0, 0), (0, 1, 1)])
            self.assertEqual(self.gripper.last_written_command, 1)
            self.assertTrue(session.stop_confirmed)
            self.assertEqual(session.phase, "disarmed")
            self.assertEqual(session.data_collector.traj_len, 3)
            self.assertTrue(session.key("s"), session.error)
        start, = [req for name, req, _ in self.rpc.calls if name == "StartTeleOp"]
        self.assertEqual((start.mode, start.method), (control_msgs.TELE_RAW, control_msgs.TELE_JOINT_RELATIVE))
        moves = [req for name, req, _ in self.rpc.calls if name == "MoveTeleJ"]
        self.assertEqual(len(moves), 2)  # first/last neutral and Menu must not send another target
        self.assertTrue(all(req.method == control_msgs.TELE_JOINT_RELATIVE for req in moves))
        motions = [name for name in self.rpc.sent if name != "SetTeleOpParams"]
        self.assertEqual(motions[-1], "StopTeleOp")
        self.assertNotIn("MoveTeleL", self.rpc.sent)
        configured, restored = [req for name, req, _ in self.rpc.calls if name == "SetTeleOpParams"]
        np.testing.assert_allclose([configured.smooth_factor, configured.cutoff_freq, configured.error_gain],
                                   [.5, 8., 10.])
        np.testing.assert_allclose([restored.smooth_factor, restored.cutoff_freq, restored.error_gain],
                                   [.7, 10., 9.])
        self.assertNotEqual(list(moves[0].jpos), list(moves[1].jpos))
        self.assertGreater(self.transport.write.call_count, 0)
        expected = np.array([model.pose(origin + req.jpos, reference_tcp=self.rpc.tcp)
                             for req in (moves[0], moves[1], moves[1])], dtype=np.float32)
        self.assertEqual(len(validate(train)), 1)
        meta = json.loads((train / "timing/0.json").read_text())
        self.assertEqual(meta["control_dt_s"], 1. / 30.)
        active1, active2, neutral = meta["frames"]
        self.assertLess(active1["arm_accepted_host_s"], active2["arm_accepted_host_s"])
        self.assertIsNone(neutral["arm_sent_host_s"])
        self.assertIsNone(neutral["arm_accepted_host_s"])
        self.assertEqual(neutral["action_source_ack_host_s"], active2["arm_accepted_host_s"])
        with h5py.File(train / "data" / TASK / "0.h5") as raw:
            np.testing.assert_array_equal(raw["tele_abs_control_0"][:], expected)
            np.testing.assert_array_equal(raw["p_0"][:], np.tile(np.float32(self.rpc.tcp), (3, 1)))
        self.check_preprocessed_actions(train, expected, [[0.], [0.], [1.]])

    def open_team_session(self, *, release_trace=None, operational=False, recording_timing=None):
        from scripts.act.team_joint import TeamJointTeleop

        model = self.joint_fixture()
        self.limits = replace(self.limits, linear_mm_s=200., angular_deg_s=28.65)
        self.rpc.method = control_msgs.TELE_JOINT_RELATIVE
        self.config.robot_config.control_dt = self.xbox.control_dt = 1. / 30.
        return self.task.guarded_xbox_scheduler(
            self.config, robot=self.robot, xbox=self.xbox, mark7=self.gripper, limits=self.limits,
            lock_path=self.tmp / "test.lock", camera={"wrist": self.camera}, release_trace=release_trace,
            joint_controller=model, team_controller=TeamJointTeleop(), operational_team=operational,
            recording_timing=recording_timing)

    def test_operational_teleop_keeps_moving_outside_capture_and_saves_the_prior_ack(self):
        from scripts.act.collect import collection_config
        from scripts.act.dataset import CAMERAS, Dataset, TASK, create_dataset, validate
        from scripts.act.recording_timing import RecordingTiming
        from scripts.act.team_joint import TeamJointTeleop

        model = self.joint_fixture()
        origin = np.array(self.rpc.joints)
        self.rpc.method = control_msgs.TELE_JOINT_RELATIVE
        home = self.task.Home(tuple(origin), 16., 5., .5, .1)
        self.limits = replace(self.limits, home=home, linear_mm_s=200., angular_deg_s=28.65,
                              vel_ratio=.8, acc_ratio=1.)
        dataset = Dataset(self.tmp, create_dataset(self.tmp, "Basket"))
        self.addCleanup(dataset.close)
        config = collection_config(dataset.path)
        config.robot_config.control_dt = self.xbox.control_dt = 1/30
        cameras = {name: Mock(_thread_running=True, last_read=None, get_all=Mock(return_value={
            "rgb": np.zeros((480, 640, 3), np.uint8), "intrinsics": np.eye(3),
        })) for name in CAMERAS}
        timing = RecordingTiming(dataset.path / "timing", cameras, control_dt_s=1/30)
        lateral = (1., 0., 0., 0., 0., 0., 0.)
        with self.task.guarded_xbox_scheduler(
                config, robot=self.robot, xbox=self.xbox, mark7=self.gripper, limits=self.limits,
                lock_path=self.tmp / "test.lock", camera=cameras, joint_controller=model,
                team_controller=TeamJointTeleop(), recording_timing=timing, operational_team=True) as session:
            self.assertTrue(session.select_dataset(dataset))
            self.assertTrue(session._arm())

            def samples():
                yield XboxSample(1., lateral, open=True)
                self.assertEqual(self.rpc.sent.count("MoveTeleJ"), 1)
                self.assertEqual(self.gripper.last_written_command, 1)
                self.assertEqual((len(timing.rows), session.data_collector.traj_len), (0, 0))
                cameras[CAMERAS[0]].get_all.assert_not_called()
                self.rpc.joints[0] = origin[0] + .51
                yield XboxSample(1., lateral, record=True)
                self.assertFalse(self.xbox.recording_active)
                self.assertEqual(self.rpc.sent.count("MoveTeleJ"), 2)
                self.assertEqual(session.episode_result, "Home Position으로 이동한 후 녹화를 시작하세요. (View+Y)")
                self.rpc.joints[0] = origin[0] + .49
                yield XboxSample(1., NEUTRAL)
                yield XboxSample(1., NEUTRAL, record=True)
                self.assertTrue(self.xbox.recording_active)
                self.assertEqual(len(timing.rows), 1)
                self.assertEqual(self.rpc.sent.count("MoveTeleJ"), 2)
                yield XboxSample(1., lateral, grasp=True)
                yield XboxSample(1., NEUTRAL, record=True)

            self.source.read.side_effect = samples()
            self.assertTrue(session.exec_collection(), session.error)
            self.assertEqual((session.phase, session.stop_confirmed), ("disarmed", True))
            self.assertNotIn("MoveJ", self.rpc.sent)
            self.source.read.side_effect = lambda: XboxSample(1., NEUTRAL)
            raw = dataset.path / "data" / TASK / "0.h5"
            raw.write_bytes(b"existing")
            self.assertTrue(session.key("s"))
            session._finish_save(wait=True)
            self.assertTrue(session.pending_episode)
            self.assertEqual(raw.read_bytes(), b"existing")
            raw.unlink()  # Remove only the simulated collision in this temporary dataset.
            self.assertTrue(session.key("s"), session.error)
            session._finish_save(wait=True)
            self.assertEqual(session.episode_result, "Episode 1 saved.")
            self.assertTrue(session._auto_arm_pending)
            session.poll_operator()
            self.assertEqual(session.phase, "armed", session.error)
        moves = [req for name, req, _ in self.rpc.calls if name == "MoveTeleJ"]
        self.assertEqual(len(moves), 3)
        self.assertTrue(all(req.method == control_msgs.TELE_JOINT_RELATIVE for req in moves))
        uninterrupted = TeamJointTeleop()
        uninterrupted.reset(origin)
        expected_moves = []
        for axes in (lateral, lateral, NEUTRAL, NEUTRAL, lateral):
            candidate = uninterrupted.prepare(XboxSample(1., axes), 1.0)
            if candidate is not None:
                expected_moves.append(candidate.astype(np.float32))
                uninterrupted.accept(candidate)
        np.testing.assert_array_equal([req.jpos for req in moves], expected_moves)
        expected = np.array([model.pose(origin + req.jpos, reference_tcp=self.rpc.tcp)
                             for req in moves[-2:]], dtype=np.float32)
        with h5py.File(dataset.path / "data" / TASK / "0.h5") as data:
            np.testing.assert_array_equal(data["tele_abs_control_0"][:], expected)
            np.testing.assert_array_equal(data["gripper_command_0"][:, 0], [1., 0.])
        metadata = json.loads((timing.directory / "0.json").read_text())
        first, second = metadata["frames"]
        self.assertIsNone(first["arm_sent_host_s"])
        self.assertEqual(first["action_source_ack_host_s"], metadata["initial_action_ack_host_s"])
        self.assertIsNotNone(second["arm_accepted_host_s"])
        self.assertEqual(dataset.next_episode, 1)
        self.assertEqual(dataset.manifest["episodes"][0]["episode"], 0)
        self.assertEqual(len(validate(dataset.path)), 1)

    def test_home_after_recording_preserves_pending_frames_through_save(self):
        from scripts.act.recording_timing import RecordingTiming

        origin = (-10.71, -20.91, -120.74, 120., -52.4, 9.43)
        self.limits = replace(self.limits, home=self.task.Home(origin, 35., 10., .5, .15))
        chord = XboxSample(1., NEUTRAL, view=True, y=True)
        y_held = XboxSample(1., NEUTRAL, y=True)
        neutral = XboxSample(1., NEUTRAL)
        left = XboxSample(1., (1., 0., 0., 0., 0., 0., 0.))
        self.camera.last_read = None
        timing = RecordingTiming(self.tmp / "timing", {"wrist": self.camera}, control_dt_s=1/30)
        timing.directory.mkdir()
        with self.open_team_session(operational=True, recording_timing=timing) as session:
            self.assertTrue(session._arm())
            # Try Home before the first joint ACK and again after the left stick created a row.
            self.assertTrue(self.episode(session, chord, y_held, left, chord, y_held,
                                         XboxSample(1., NEUTRAL, record=True)), session.error)
            self.assertEqual(self.rpc.sent.count("MoveTeleJ"), 1)
            self.assertNotIn("MoveJ", self.rpc.sent)
            self.assertEqual(session.data_collector.traj_len, 3)

            frames = copy.deepcopy(session.data_collector.traj)
            pending_rows = timing.rows
            recorded_rows = copy.deepcopy(pending_rows)
            self.rpc.joints[0] += 3.
            self.source.read.side_effect = lambda: self.sample
            self.sample = chord
            session.poll_operator()
            move, = [req for name, req, _ in self.rpc.calls if name == "MoveJ"]
            np.testing.assert_allclose(move.target.j_target, origin, rtol=0, atol=1e-5)
            self.assertEqual((move.vel_ratio, move.acc_ratio), (35., 10.))
            self.assertEqual(session.phase, "disarmed")
            self.assertTrue(session.stop_confirmed)
            self.assertTrue(session.pending_episode)
            session.poll_operator()  # Holding the chord must not send another Home.
            self.assertEqual(self.rpc.sent.count("MoveJ"), 1)
            self.assertEqual(session.phase, "disarmed")
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 1)
            self.assertIs(timing.rows, pending_rows)  # GUI decisions identify this Episode by its rows.
            self.assertEqual(timing.rows, recorded_rows)
            self.assertEqual(session.data_collector.traj_len, len(recorded_rows))
            for key, data in frames.items():
                np.testing.assert_array_equal(session.data_collector.traj[key], data, err_msg=key)

            self.assertTrue(session.key("s"), session.error)
            session._finish_save(wait=True)
            with h5py.File(Path(session.data_collector.DATA_DIR) / "0.h5") as data:
                np.testing.assert_array_equal(data["tele_abs_control_0"][:],
                                              np.asarray(frames["tele_abs_control_0"], dtype=np.float32))
            self.assertEqual(json.loads((timing.directory / "0.json").read_text())["frames"], recorded_rows)
            session.poll_operator()  # The held chord cannot replay after saving or satisfy neutral ARM.
            self.assertEqual(session.phase, "disarmed")
            self.assertEqual(self.rpc.sent.count("MoveJ"), 1)
            self.sample = neutral
            session.poll_operator()
            self.assertEqual(session.phase, "armed")
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 2)

    def test_operational_discard_rearms_but_free_teleop_fault_latches(self):
        origin = (-10.71, -20.91, -120.74, 120., -52.4, 9.43)
        self.limits = replace(self.limits, home=self.task.Home(origin, 16., 5., .5, .1))
        left = XboxSample(1., (1., 0., 0., 0., 0., 0., 0.))
        with self.open_team_session(operational=True) as session:
            self.assertTrue(session._arm())
            self.assertTrue(self.episode(session, left, XboxSample(1., NEUTRAL, record=True)), session.error)
            self.source.read.side_effect = lambda: XboxSample(1., NEUTRAL, view=True, y=True)
            session.poll_operator()
            self.assertEqual(self.rpc.sent.count("MoveJ"), 1)
            self.assertTrue(session.pending_episode)
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 1)
            self.source.read.side_effect = lambda: XboxSample(1., NEUTRAL)
            session.poll_operator()
            self.assertEqual(session.phase, "disarmed")
            self.assertTrue(session.key("e"))
            session.poll_operator()
            self.assertEqual(session.phase, "armed", session.error)
            self.assertFalse(self.xbox.recording_active)
            self.assertTrue(self.episode(session, left, XboxSample(1., NEUTRAL, record=True)))
            self.source.read.side_effect = lambda: self.sample
            self.arm(session)
            self.assertEqual(session.phase, "armed")
            before_discard = self.rpc.sent
            self.assertTrue(session.key("e"))
            self.assertEqual(session.phase, "armed")
            self.assertEqual(self.rpc.sent, before_discard)
            self.rpc.fail["MoveTeleJ"] = lambda: common_msgs.Response(code=39, msg="rejected")
            self.source.read.side_effect = [left]
            self.assertFalse(session.exec_collection())
            self.assertEqual(session.phase, "fault")
            self.assertTrue(session.stop_confirmed)
            self.assertFalse(session._auto_arm_pending)
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 3)
            self.expect_unsaved(session)

    def test_pending_teleop_and_gui_save_keep_the_recorded_episode_and_current_arm(self):
        from scripts.act.recording_timing import RecordingTiming

        origin = (-10.71, -20.91, -120.74, 120., -52.4, 9.43)
        self.limits = replace(self.limits, home=self.task.Home(origin, 16., 5., .5, .1))
        left = (1., 0., 0., 0., 0., 0., 0.)
        right = (-1., 0., 0., 0., 0., 0., 0.)
        self.camera.last_read = None
        timing = RecordingTiming(self.tmp / "timing", {"wrist": self.camera}, control_dt_s=1/30)
        timing.directory.mkdir()
        with self.open_team_session(operational=True, recording_timing=timing) as session:
            self.assertTrue(session._arm())
            self.assertTrue(self.episode(session, XboxSample(1., left), XboxSample(1., NEUTRAL, record=True)))
            expected = copy.deepcopy(session.data_collector.traj)
            expected_timing = copy.deepcopy(timing.rows)
            captured_images = self.camera.get_all.call_count
            self.source.read.side_effect = lambda: self.sample
            self.arm(session)
            self.assertEqual(session.phase, "armed", session.error)
            self.assertTrue(session.pending_episode)

            writing, allow_write, written = Event(), Event(), Event()
            write = session._save_episode
            save_ticks = 0
            requested_save = False

            def slow_save(*args, **kwargs):
                self.assertIsNot(current_thread(), main_thread())
                writing.set()
                self.assertTrue(allow_write.wait(3), "Teleop stalled in the file writer")
                result = write(*args, **kwargs)
                written.set()
                return result

            def operator():
                nonlocal save_ticks
                self.assertIs(current_thread(), main_thread())
                self.assertLess(self.source.read.call_count, 90, "Recorder stopped dispatching Episode decisions")
                if session.phase != "armed" or not session._collection_triggered:
                    return XboxSample(1., NEUTRAL)
                self.assertFalse(self.xbox.recording_active)
                if session.saving_episode:
                    save_ticks += 1
                    if save_ticks >= 3:
                        self.assertTrue(writing.is_set())
                        self.assertEqual(self.gripper.last_written_command, 0)
                        allow_write.set()
                    return XboxSample(1., right, grasp=True, record=save_ticks >= 2)
                if session.pending_episode:
                    return XboxSample(1., left, open=True, record=True)
                self.assertTrue(written.is_set())
                return XboxSample(1., NEUTRAL, share=True)

            def save_button():
                nonlocal requested_save
                if not requested_save and session.pending_episode and self.rpc.sent.count("MoveTeleJ") >= 2:
                    self.assertEqual(self.gripper.last_written_command, 1)
                    requested_save = True
                    return "s"
                return ""

            deadline = self.task.monotonic() + 5

            def quit_after_share():
                self.assertLess(self.task.monotonic(), deadline, "Recorder stopped processing operator inputs")
                if written.is_set() and session.phase == "disarmed":
                    return signal.SIGTERM

            xbox_reset = self.xbox.reset

            def reset_on_controller():
                self.assertIs(current_thread(), main_thread(), "The writer reset the live Xbox")
                xbox_reset()

            self.source.read.side_effect = operator
            with (patch.object(session, "_save_episode", side_effect=slow_save),
                  patch.object(self.xbox, "reset", side_effect=reset_on_controller)):
                self.assertTrue(session.run(lambda: "", read_gui_key=save_button, pending_signal=quit_after_share),
                                session.error)
            self.assertGreaterEqual(save_ticks, 3)
            self.assertGreaterEqual(self.rpc.sent.count("MoveTeleJ"), 4)
            self.assertEqual(self.camera.get_all.call_count, captured_images)
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 2)
            self.assertEqual(self.rpc.sent.count("StopTeleOp"), 4)  # Two ARM preparations, Menu, final Share.
            with h5py.File(Path(session.data_collector.DATA_DIR) / "0.h5") as saved:
                for key in ("tele_abs_control_0", "q_0", "p_0", "images.rgb.wrist"):
                    np.testing.assert_array_equal(saved[key][:], np.asarray(expected[key], dtype=saved[key].dtype))
                np.testing.assert_array_equal(saved["gripper_command_0"][:, 0], expected["gripper_command_0"])
            self.assertEqual(json.loads((timing.directory / "0.json").read_text())["frames"], expected_timing)

    def test_manual_arm_and_disarm_while_writer_is_busy(self):
        origin = (-10.71, -20.91, -120.74, 120., -52.4, 9.43)
        self.limits = replace(self.limits, home=self.task.Home(origin, 16., 5., .5, .1))
        left = XboxSample(1., (1., 0., 0., 0., 0., 0., 0.))
        writing, allow_write = Event(), Event()

        with self.open_team_session(operational=True) as session:
            self.assertTrue(session._arm())
            self.assertTrue(self.episode(session, left, XboxSample(1., NEUTRAL, record=True)))
            self.source.read.side_effect = lambda: self.sample
            write = session._save_episode

            def save(*args, **kwargs):
                writing.set()
                self.assertTrue(allow_write.wait(3))
                return write(*args, **kwargs)

            with patch.object(session, "_save_episode", side_effect=save):
                self.assertTrue(session.key("s"))
                try:
                    self.assertTrue(writing.wait(2))
                    self.arm(session)
                    self.assertEqual(session.phase, "armed", session.error)
                    self.source.read.side_effect = [left, XboxSample(1., NEUTRAL, share=True)]
                    session.exec_collection()
                    self.assertEqual(session.phase, "disarmed", session.error)
                    self.assertTrue(session.saving_episode)
                finally:
                    allow_write.set()
                    session._finish_save(wait=True)
            self.source.read.side_effect = lambda: XboxSample(1., NEUTRAL)
            session.poll_operator()
            self.assertFalse(session._auto_arm_pending)
            self.assertEqual(session.phase, "disarmed")
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 2)

    def test_homepos_single_move_and_digit_stop_without_recorder(self):
        import fcntl
        import pty
        from time import monotonic
        import tty
        from evdev import ecodes
        from scripts.act import collect, homepos

        master, terminal = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, terminal)
        tty.setcbreak(terminal)
        (self.tmp / ".act_deploy").mkdir()
        self.source.device.info.bustype = ecodes.BUS_USB
        self.source.read.side_effect = lambda: replace(self.sample, timestamp=monotonic())
        with (patch.object(collect, "ROOT", self.tmp),
              patch.object(os, "tcgetpgrp", return_value=os.getpgrp()),
              patch.object(EvdevXbox, "connect", return_value=self.source),
              patch.object(Mark7Client, "connect") as connect,
              patch.object(self.robot_module, "RobotClient", side_effect=lambda **kw: copy.copy(self.rpc.sdk))):
            with (self.tmp / ".act_deploy/task_absolute.lock").open("a") as owner:
                fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaises(BlockingIOError):
                    homepos.run(terminal)
            self.sample = replace(self.sample, axes=(1., 0., 0., 0., 0., 0., 0.))
            self.assertNotEqual(homepos.run(terminal), 0)
            self.assertEqual(self.rpc.sent, [])
            self.sample = replace(self.sample, axes=NEUTRAL)
            self.assertEqual(homepos.run(terminal), 0)
            self.assertEqual(self.rpc.sent, ["MoveJ"])
            np.testing.assert_allclose(self.rpc.joints, collect._REVIEWED_HOME, atol=1e-4)
            self.rpc.calls.clear()
            self.rpc.joints = list(collect._REVIEWED_WORK_START)
            self.assertNotEqual(homepos.run(terminal), 0)
            self.assertEqual(self.rpc.sent, [])
            self.rpc.joints = [0.] * 6
            os.write(master, b"9")
            self.assertNotEqual(homepos.run(terminal), 0)
            self.assertEqual(self.rpc.sent, [])
            for digit in "0123456789":
                def after_send():
                    os.write(master, digit.encode())
                    return common_msgs.Response(code=0)

                self.rpc.calls.clear()
                self.rpc.fail["MoveJ"] = after_send
                self.assertNotEqual(homepos.run(terminal), 0)
                self.assertEqual(self.rpc.sent, ["MoveJ", "StopMotion"])
                stop = next(req for name, req, _ in self.rpc.calls if name == "StopMotion")
                self.assertEqual(stop.category, StopCategory.CAT2)
            connect.assert_not_called()

    def test_gripopen_only_opens_mark7_under_control_lock(self):
        import fcntl
        from scripts.act import collect, gripopen

        (self.tmp / ".act_deploy").mkdir()
        with (patch.object(gripopen, "ROOT", self.tmp),
              patch.object(Mark7Client, "connect", return_value=self.gripper) as connect,
              patch.object(self.gripper, "MoveGripper", wraps=self.gripper.MoveGripper) as move):
            with (self.tmp / ".act_deploy/task_absolute.lock").open("a") as owner:
                fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaises(BlockingIOError):
                    gripopen.run()
                connect.assert_not_called()
            gripopen.run()
            connect.assert_called_once_with(json.loads(collect.OPERATION_PROFILE.read_text())["devices"]["mark7_port"])
            move.assert_called_once_with(1)
            self.assertEqual(self.gripper.last_written_command, 1)
            self.transport.close.assert_called_once()

    def test_gripopen_closes_on_write_error(self):
        from scripts.act import gripopen

        (self.tmp / ".act_deploy").mkdir()
        self.transport.write.side_effect = OSError("serial write failed")
        with (patch.object(gripopen, "ROOT", self.tmp),
              patch.object(Mark7Client, "connect", return_value=self.gripper),
              self.assertRaisesRegex(OSError, "serial write failed")):
            gripopen.run()
        self.transport.close.assert_called_once()

    def test_share_stops_pending_home_and_discard_does_not_rearm(self):
        origin = (-10.71, -20.91, -120.74, 120., -52.4, 9.43)
        self.limits = replace(self.limits, home=self.task.Home(origin, 35., 10., .5, .15))
        left = XboxSample(1., (1., 0., 0., 0., 0., 0., 0.))

        def interrupt_home():
            self.sample = XboxSample(1., NEUTRAL, share=True)
            return common_msgs.Response(code=0)

        self.rpc.fail["MoveJ"] = interrupt_home
        with self.open_team_session(operational=True) as session:
            self.assertTrue(session._arm())
            self.assertTrue(self.episode(session, left, XboxSample(1., NEUTRAL, record=True)))
            self.source.read.side_effect = lambda: self.sample
            self.sample = XboxSample(1., NEUTRAL, view=True, y=True)
            session.poll_operator()
            self.assertEqual(self.rpc.sent[-2:], ["MoveJ", "StopMotion"])
            self.assertTrue(session.pending_episode)
            self.assertTrue(session.stop_confirmed, session.error)
            self.sample = XboxSample(1., NEUTRAL)
            self.assertTrue(session.key("e"))
            session.poll_operator()
            self.assertEqual(session.phase, "disarmed")
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 1)

    def test_pending_home_protective_stop_leaves_episode_available_until_saved(self):
        origin = (-10.71, -20.91, -120.74, 120., -52.4, 9.43)
        self.limits = replace(self.limits, home=self.task.Home(origin, 35., 10., .5, .15))
        left = XboxSample(1., (1., 0., 0., 0., 0., 0., 0.))
        queued_keys = []

        def collision_during_home():
            queued_keys.extend(["e", ""])  # A discard typed during MoveJ must be drained.
            self.rpc.mode = common_msgs.OP_COLLISION
            return common_msgs.Response(code=0)

        self.rpc.fail["MoveJ"] = collision_during_home
        with self.open_team_session(operational=True) as session:
            self.assertTrue(session._arm())
            self.assertTrue(self.episode(session, left, XboxSample(1., NEUTRAL, record=True)))
            action = np.asarray(session.data_collector.traj["tele_abs_control_0"], dtype=np.float32)
            self.source.read.side_effect = lambda: XboxSample(1., NEUTRAL, view=True, y=True)
            fault_polls = 0

            def operator_key():
                nonlocal fault_polls
                self.assertLess(self.source.read.call_count, 80, "Pending Home did not finish")
                if queued_keys:
                    return queued_keys.pop(0)
                if session.phase == "fault":
                    fault_polls += 1
                    self.assertLessEqual(fault_polls, 2)
                    self.assertTrue(session.pending_episode)
                    return "s" if fault_polls == 2 else ""
                return ""

            self.assertFalse(session.run(operator_key, pending_signal=lambda: None), session.error)
            self.assertEqual(fault_polls, 2)
            self.assertEqual(self.rpc.sent[-2:], ["MoveJ", "StopMotion"])
            self.assertEqual(self.rpc.sent.count("StartTeleOp"), 1)
            self.assertEqual(session.phase, "fault")
            with h5py.File(Path(session.data_collector.DATA_DIR) / "0.h5") as data:
                np.testing.assert_array_equal(data["tele_abs_control_0"][:], action)

    def test_team_relative_gripper_only_then_menu_stops_without_empty_episode(self):
        from tools.diagnostics.release_trace import ReleaseTrace

        trace = ReleaseTrace()
        with self.open_team_session(release_trace=trace) as session:
            self.arm(session)
            self.assertEqual(session.phase, "armed", session.error)
            self.assertFalse(self.episode(session, XboxSample(1., NEUTRAL, open=True),
                                          XboxSample(1., NEUTRAL, grasp=True),
                                          XboxSample(1., NEUTRAL, record=True)))
            self.assertEqual(self.gripper.last_written_command, 0)
            self.assertEqual(session.phase, "disarmed", session.error)
            self.assertTrue(session.stop_confirmed)
            self.assertNotIn("MoveTeleJ", self.rpc.sent)
            self.assertEqual(self.rpc.sent.count("StopTeleOp"), 2)  # ARM preparation and Menu
            self.expect_unsaved(session)
        events = trace.save(self.tmp / "gripper.json")["teleop_events"]
        self.assertEqual([e["gripper_command"] for e in events if e["event"] == "gripper_before_first_joint_ack"],
                         [1, 0])

    def test_team_relative_menu_stop_refusal_uses_cat2_and_discards(self):
        with self.open_team_session() as session:
            self.arm(session)
            self.assertEqual(session.phase, "armed", session.error)
            self.rpc.fail["StopTeleOp"] = lambda: common_msgs.Response(code=39, msg="stop rejected")
            self.assertFalse(self.episode(session, XboxSample(1., (1., 0., 0., 0., 0., 0., 0.)),
                                          XboxSample(1., NEUTRAL, record=True)))
            self.assertEqual(self.rpc.sent[-3:], ["MoveTeleJ", "StopTeleOp", "StopMotion"])
            req, = [req for name, req, _ in self.rpc.calls if name == "StopMotion"]
            self.assertEqual(req.category, StopCategory.CAT2)
            self.assertTrue(session.stop_confirmed)
            self.assertEqual(session.phase, "fault")
            self.assertIn("39", session.error)
            self.expect_unsaved(session)

    def test_team_relative_rejected_move_stops_and_discards(self):
        from tools.diagnostics.release_trace import ReleaseTrace

        self.rpc.fail["MoveTeleJ"] = lambda: common_msgs.Response(code=39, msg="rejected")
        trace = ReleaseTrace()
        with self.open_team_session(release_trace=trace) as session:
            self.arm(session)
            self.assertEqual(session.phase, "armed", session.error)
            self.assertFalse(self.episode(session, XboxSample(1., (1., 0., 0., 0., 0., 0., 0.), grasp=True)))
            # Neither the initial neutral Menu nor the rejected simultaneous grasp writes Mark7.
            self.transport.write.assert_not_called()
            self.assertEqual(session.phase, "fault")
            self.assertTrue(session.stop_confirmed)
            self.assertIn("39", session.error)
            motions = [name for name in self.rpc.sent if name != "SetTeleOpParams"]
            self.assertEqual(motions[-2:], ["MoveTeleJ", "StopTeleOp"])
            self.expect_unsaved(session)
        attempt, = trace.save(self.tmp / "rejected.json")["collection_attempts"]
        self.assertEqual((attempt["send_attempts"], attempt["accepted_moves"]), (1, 0))

    def check_joint_recording(self, model, solver):
        from scripts.act.collect import collection_config
        from scripts.act.dataset import CAMERAS, TASK, validate
        from scripts.act.recording_timing import RecordingTiming
        from tools.diagnostics.release_trace import ReleaseTrace

        cameras = {
            name: Mock(_thread_running=True, get_all=Mock(return_value={
                "rgb": np.full((480, 640, 3), index, np.uint8), "intrinsics": np.eye(3),
            })) for index, name in enumerate(CAMERAS, start=1)
        }
        train = self.tmp / "train"
        for camera in cameras.values():
            camera.last_read = None
        timing = RecordingTiming(train / "timing", cameras, action_source="fk_of_acked_move_tele_j",
                                 joint_solver=solver)
        timing.directory.mkdir(parents=True)
        trace = ReleaseTrace()
        with self.task.guarded_xbox_scheduler(
                collection_config(train), robot=self.robot, xbox=self.xbox, mark7=self.gripper, limits=self.limits,
                lock_path=self.tmp / "test.lock", camera=cameras, joint_controller=model, release_trace=trace,
                recording_timing=timing) as session:
            self.arm(session)
            self.assertEqual(session.phase, "armed", session.error)
            with self.assertRaises(RuntimeError):
                self.robot.tele_move(self.rpc.joints, mode="joint_abs")
            self.assertTrue(self.episode(session, XboxSample(1., (0., -1., 0., 0., 0., 0., 0.), grasp=True),
                                         XboxSample(1., NEUTRAL, record=True)), session.error)
            self.assertEqual(session.phase, "disarmed")
            self.assertTrue(session.stop_confirmed)
            self.assertEqual(session.data_collector.traj_len, 2)
            self.assertTrue(session.key("s"), session.error)
        trace_rows = trace.save(self.tmp / "trace.json")["frames"]
        self.assertEqual(len(trace_rows), 2)
        start, = [req for name, req, _ in self.rpc.calls if name == "StartTeleOp"]
        self.assertEqual((start.mode, start.method), (control_msgs.TELE_RAW, control_msgs.TELE_JOINT_ABSOLUTE))
        wire = [(request, deadline) for name, request, deadline in self.rpc.calls if name == "MoveTeleJ"]
        self.assertGreater(len(wire), len(trace_rows))
        self.assertNotIn("MoveTeleL", self.rpc.sent)
        move_indices = [i for i, (name, _, _) in enumerate(self.rpc.calls) if name == "MoveTeleJ"]
        self.assertEqual([name for name, _, _ in self.rpc.calls[move_indices[0]+1:move_indices[1]]],
                         ["GetControlData", "GetTeleOpState"])
        self.assertTrue(all(request == wire[1][0] for request, _ in wire[2:]))  # Exact Soft Stop resend.
        self.assertGreater(self.transport.write.call_count, 0)
        expected = []
        for (request, deadline), frame in zip(wire[:2], trace_rows, strict=True):
            self.assertEqual((request.method, deadline), (control_msgs.TELE_JOINT_ABSOLUTE, self.limits.rpc_s))
            self.assertAlmostEqual(request.vel_ratio, self.limits.vel_ratio)
            self.assertAlmostEqual(request.acc_ratio, self.limits.acc_ratio)
            self.assertEqual(frame["teleop_readback"]["method"], control_msgs.TELE_JOINT_ABSOLUTE)
            self.assertTrue(frame["acked"])
            np.testing.assert_array_equal(frame["target_joints_deg"], request.jpos)
            expected.append(model.pose(request.jpos, reference_tcp=frame["requested_tcp_mm_deg"]))
        expected = np.array(expected, dtype=np.float32)
        self.assertEqual(len(validate(train)), 1)
        metadata = json.loads((train / "timing/0.json").read_text())
        self.assertEqual(metadata["action_source"], "fk_of_acked_move_tele_j")
        self.assertEqual(metadata["joint_solver"], solver)
        if solver == "mobility_qp":
            from tools.diagnostics.release_trace import _pose_delta
            # At J4's upper bound, compensating the attitude must yield to the requested +X.
            requested = trace_rows[-1]["requested_tcp_mm_deg"]
            self.assertGreater(expected[-1, 0], trace_rows[0]["target_tcp_mm_deg"][0])
            self.assertGreater(_pose_delta(requested, expected[-1])[1], 1e-3)
        with h5py.File(train / "data" / TASK / "0.h5") as raw:
            sample = {key: value[:] for key, value in raw.items()}
        np.testing.assert_array_equal(sample["tele_abs_control_0"], expected)
        np.testing.assert_array_equal(sample["p_0"], np.tile(np.float32(self.rpc.tcp), (2, 1)))
        self.assertGreater(np.linalg.norm(expected[-1, :3] - sample["p_0"][-1, :3]), .01)
        self.check_preprocessed_actions(train, expected, [[1.], [0.]])

    def check_preprocessed_actions(self, train, expected, gripper_commands):
        from scripts.act.dataset import CAMERAS, TASK

        # The official CLI locates data relative to its installed helpers; stage them as in prepare_training.sh.
        root = Path(__file__).resolve().parents[1]
        official = root / "external/neuromeka-il/train"
        shutil.copytree(official / "nrmk_il/src", train / "src")
        process = subprocess.run([root / ".venv_act/bin/python", "-B", official / "preprocess.py", "--task", TASK],
                                 env={**os.environ, "PYTHONPATH": str(train / "src")}, capture_output=True, text=True)
        self.assertEqual(process.returncode, 0, process.stderr)
        with h5py.File(train / "processed_data" / TASK / "0.h5") as data:
            processed = {key: value[:] for key, value in data.items()}
        np.testing.assert_allclose(processed["action.end_pos"], expected[:, :3] / 1000)
        # Official preprocessing multiplies raw float32 degrees by pi, then divides by 180.
        expected_rpy_rad = expected[:, 3:] * np.pi / 180.
        np.testing.assert_allclose(processed["action.end_ori"][:, 0],
                                   [self.task.rpy_matrix(rpy) for rpy in expected_rpy_rad], atol=2e-7)
        np.testing.assert_array_equal(processed["action.gripper_command"], gripper_commands)
        for index, name in enumerate(CAMERAS, start=1):
            self.assertTrue((processed[f"observation.images.rgb.{name}"] == index).all())

    def test_joint_acknowledged_stationary_tracking_uses_existing_stall_fault(self):
        event = self.check_tracking_stall_stops_episode(joint_controller=self.joint_fixture())
        self.assertEqual(event["readback"]["method"], control_msgs.TELE_JOINT_ABSOLUTE)

    def test_qp_acknowledged_stationary_tracking_uses_existing_stall_fault(self):
        event = self.check_tracking_stall_stops_episode(joint_controller=self.joint_fixture(qp=True))
        self.assertEqual(event["readback"]["method"], control_msgs.TELE_JOINT_ABSOLUTE)

    def test_qp_neutral_holds_the_last_wire_target_while_feedback_catches_up(self):
        from tools.diagnostics.release_trace import ReleaseTrace, _pose_delta

        model = self.joint_fixture(qp=True)
        trace = ReleaseTrace()
        moves = 0

        def follow_after_release():
            nonlocal moves
            moves += 1
            if moves > 7:
                self.rpc.joints = list(self.rpc.calls[-1][1].jpos)
                self.rpc.tcp = model.pose(self.rpc.joints).tolist()
            return common_msgs.Response(code=0)

        self.rpc.fail["MoveTeleJ"] = follow_after_release
        tilt = XboxSample(1., (0., 0., 0., 0., 0., 1., 0.))
        neutral = XboxSample(1., NEUTRAL)
        with self.open_session(joint_controller=model, release_trace=trace) as session:
            self.arm(session)
            self.assertTrue(self.episode(session, *([tilt] * 6), *([neutral] * 4),
                                         XboxSample(1., NEUTRAL, record=True)), session.error)
        rows = trace.save(self.tmp / "tilt.json")["frames"]
        last_active = rows[6]
        reference = last_active["requested_tcp_mm_deg"]
        budget = self.limits.angular_deg_s * self.config.robot_config.control_dt
        self.assertGreater(_pose_delta(reference, last_active["measured_tcp_mm_deg"])[1], budget)
        self.assertGreater(_pose_delta(last_active["target_tcp_mm_deg"], rows[0]["target_tcp_mm_deg"])[1], .01)
        for previous, row in zip(rows, rows[1:]):
            self.assertTrue(row["acked"])
            self.assertLessEqual(_pose_delta(previous["target_tcp_mm_deg"], row["target_tcp_mm_deg"])[1],
                                 budget + 1e-5)
        for row in rows[7:]:
            self.assertLess(_pose_delta(reference, row["requested_tcp_mm_deg"])[1], 1e-5)
            self.assertEqual(row["target_joints_deg"], last_active["target_joints_deg"])
            self.assertLess(_pose_delta(row["target_tcp_mm_deg"], last_active["target_tcp_mm_deg"])[0], 1e-8)

    def test_joint_full_speed_step_survives_wire_rounding_at_work_start(self):
        from tools.diagnostics.release_trace import ReleaseTrace

        model = self.joint_fixture()
        self.rpc.joints = [43.85224533, 22.96246910, -137.34217834, 66.73754120, 48.93903351, 123.70583344]
        self.rpc.tcp = model.pose(self.rpc.joints).tolist()
        xyz = np.array(self.rpc.tcp[:3])
        self.limits = replace(self.limits, tcp_min_mm=tuple(xyz - 20), tcp_max_mm=tuple(xyz + 20), linear_mm_s=200)
        self.xbox.max_pos_speed = .2
        self.xbox.speed_level = 10
        trace = ReleaseTrace()
        with self.open_session(joint_controller=model, release_trace=trace) as session:
            self.arm(session)
            self.assertTrue(self.episode(session, XboxSample(1., (0., 0., 1., 0., 0., 0., 0.)),
                                         XboxSample(1., NEUTRAL, record=True)), session.error)
        start, moving = trace.save(self.tmp / "joint-at-limit.json")["frames"]
        delta = np.subtract(moving["target_tcp_mm_deg"][:3], start["target_tcp_mm_deg"][:3])
        self.assertGreater(delta[2], 9.99)
        self.assertLessEqual(np.linalg.norm(delta), 10. + 1e-8)

    def test_joint_neutral_remains_at_measured_q_after_first_ack(self):
        self.check_initial_neutral_hold(self.joint_fixture())

    def test_qp_neutral_remains_at_measured_q_after_first_ack(self):
        self.check_initial_neutral_hold(self.joint_fixture(qp=True))

    def check_initial_neutral_hold(self, model):
        self.rpc.tcp[0] += .25
        self.rpc.tcp[3] += .08
        seed = np.asarray(self.rpc.joints, dtype=np.float32)
        with self.open_session(joint_controller=model) as session:
            self.arm(session)
            self.assertTrue(self.episode(session, XboxSample(1., NEUTRAL), XboxSample(1., NEUTRAL),
                                         XboxSample(1., NEUTRAL, record=True)), session.error)
            self.assertEqual(session.data_collector.traj_len, 3)
        commands = [req for name, req, _ in self.rpc.calls if name == "MoveTeleJ"]
        self.assertGreaterEqual(len(commands), 3)
        for req in commands:
            np.testing.assert_array_equal(req.jpos, seed)

    def test_joint_unreachable_holds_until_neutral_and_inward_without_drift(self):
        from tools.diagnostics.release_trace import ReleaseTrace

        # On this fixture +X needs J4 above its upper bound, while -X has a continuous solution.
        model = self.joint_fixture(j4=174.999)
        self.limits = replace(self.limits, detect_tracking_stall=True)
        trace = ReleaseTrace()
        outward = XboxSample(1., (0., -1., 0., 0., 0., 0., 0.))
        inward = XboxSample(1., (0., 1., 0., 0., 0., 0., 0.))
        with self.open_session(release_trace=trace, joint_controller=model) as session:
            self.arm(session)
            self.assertTrue(self.episode(session, *([outward] * 35), XboxSample(1., NEUTRAL), inward,
                                         XboxSample(1., NEUTRAL, record=True)), session.error)
            self.assertTrue(session.stop_confirmed)
            self.assertTrue(session.key("e"))
            self.expect_unsaved(session)
        rows = trace.save(self.tmp / "joint-hold.json")["frames"]
        first, holds, released, recovery = rows[0], rows[1:-2], rows[-2], rows[-1]
        self.assertEqual(len(holds), 35)  # Duration exceeds the normal stall window.
        for row in holds:
            self.assertTrue(row["acked"])
            self.assertTrue(row["ik_hold_reason"])
            self.assertEqual(row["target_joints_deg"], first["target_joints_deg"])
            np.testing.assert_allclose(row["requested_tcp_mm_deg"][:3],
                                       np.add(first["target_tcp_mm_deg"][:3], [.5, 0, 0]), atol=1e-4, rtol=0)
        np.testing.assert_allclose(released["target_tcp_mm_deg"], first["target_tcp_mm_deg"], atol=1e-4, rtol=0)
        np.testing.assert_allclose(recovery["target_tcp_mm_deg"][:3],
                                   np.add(first["target_tcp_mm_deg"][:3], [-.5, 0, 0]), atol=1e-4, rtol=0)
        self.assertLess(recovery["target_joints_deg"][3], first["target_joints_deg"][3])

    def test_joint_mode_loss_blocks_next_command_and_discards(self):
        model = self.joint_fixture()

        def ack_then_change_method():
            self.rpc.method = control_msgs.TELE_TASK_ABSOLUTE
            return common_msgs.Response(code=0)

        self.rpc.fail["MoveTeleJ"] = ack_then_change_method
        with self.open_session(joint_controller=model) as session:
            self.arm(session)
            self.assertFalse(self.episode(session, XboxSample(1., (0., -1., 0., 0., 0., 0., 0.))))
            self.assertEqual(session.phase, "fault")
            self.assertTrue(session.stop_confirmed)
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleJ", "StopTeleOp"])
            self.expect_unsaved(session)

    def test_joint_rejected_command_is_traced_and_episode_discarded(self):
        from tools.diagnostics.release_trace import ReleaseTrace

        trace = ReleaseTrace()
        model = self.joint_fixture()
        self.rpc.fail["MoveTeleJ"] = lambda: common_msgs.Response(code=39, msg="rejected")
        with self.open_session(release_trace=trace, joint_controller=model) as session:
            self.arm(session)
            self.assertFalse(self.episode(session, XboxSample(1., NEUTRAL)))
            self.assertEqual(session.phase, "fault")
            self.assertTrue(session.stop_confirmed)
            self.assertIn("39", session.error)
            self.assertEqual(self.rpc.sent, ["StopTeleOp", "StartTeleOp", "MoveTeleJ", "StopTeleOp"])
            self.transport.write.assert_not_called()
            self.expect_unsaved(session)
        frame, = trace.save(self.tmp / "joint-rejected.json")["frames"]
        self.assertFalse(frame["acked"])
        self.assertIsNotNone(frame["response_at_s"])

    def test_release_trace_reports_relative_rotation_motion_and_truncation(self):
        from tools.diagnostics.release_trace import ReleaseTrace

        trace = ReleaseTrace(capacity=4)
        trace.begin_episode()
        steps = [(0, False, 178., 178.), (1, False, 179., 178.), (2, True, -179., -179.),
                 (3, True, -179., -178.5), (4, True, -179., -178.5)]
        for second, neutral, goal, actual in steps:
            pose = np.array([0., 0., 0., 0., 0., actual])
            trace.observe_frame(second, second + .1, pose, [0.] * 6)
            trace.observe_input(XboxSample(second + .2, NEUTRAL), np.zeros(3), np.array([0., 0., not neutral]))
            target = np.array([0., 0., 0., 0., 0., goal])
            trace.record_send(second + .3, second + .4, target, {"code": "0"})
        trace_path = self.tmp / "trace.json"
        trace.save(trace_path)
        report = json.loads(trace_path.read_text())
        self.assertEqual(report["dropped_frames"], 1)
        self.assertAlmostEqual(report["frames"][1]["rotation_error_deg"], 2., places=4)
        release = report["releases"][0]
        self.assertEqual(release["first_neutral_observed_at_s"], 2.2)
        self.assertEqual(release["last_target_change_at_s"], 2.3)
        self.assertTrue(release["target_changed_after_neutral"])
        self.assertAlmostEqual(release["observed_motion_after_target_fixed_s"], .7)
        self.assertAlmostEqual(release["quiet_tail_after_neutral_s"], 1.)

    def test_release_trace_measures_home_from_existing_pose_reads(self):
        from tools.diagnostics.release_trace import ReleaseTrace

        self.limits = replace(self.limits, home=self.task.Home((1, 2, 3, 4, 5, 6), 6, 5, .1, .1))
        trace = ReleaseTrace(profile={"movej": {"vel_ratio": 6, "acc_ratio": 5}})

        def move():
            self.rpc.tcp = [POSE[0] + 10, *POSE[1:]]
            self.rpc.joints = [1., 2., 3., 4., 5., 6.]
            return common_msgs.Response(code=0)

        self.rpc.fail["MoveJ"] = move
        with self.task.guarded_xbox_scheduler(
                self.config, robot=self.robot, xbox=self.xbox, mark7=self.gripper,
                limits=self.limits, lock_path=self.tmp / "home.lock", camera={"wrist": self.camera},
                release_trace=trace) as scheduler:
            before = len(self.rpc.calls)
            self.assertTrue(scheduler.key("1"))
            self.assertEqual([name for name, _, _ in self.rpc.calls[before:]], [
                "GetControlData", "GetMotionData", "GetControlData", "GetMotionData",
                "MoveJ", "GetControlData", "GetMotionData",
            ])
            self.assertEqual(scheduler.phase, "disarmed")

        trace_path = self.tmp / "home.json"
        trace.save(trace_path)
        report = json.loads(trace_path.read_text())
        home, = report["home_moves"]
        self.assertEqual(home["target"], "Home")
        start, end = home["samples"]
        self.assertAlmostEqual(home["sampled_peak_tcp_mm_s"] * (end["observed_at_s"] - start["observed_at_s"]), 10.)

    def test_motion_diagnostic_rejects_unapproved_file_before_opening_devices(self):
        from tools.diagnostics.task_absolute_check import check_motion

        config = self.tmp / "unapproved.json"
        config.write_text('{"wired_usb_confirmed": true, "limits": {"approved": false}}')
        with self.assertRaisesRegex(ValueError, "approval"):
            check_motion("no-network", "no-device", None, config)
