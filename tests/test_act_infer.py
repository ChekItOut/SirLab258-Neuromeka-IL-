"""Check the official inference loop against fake devices."""

from io import StringIO
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import grpc
import numpy as np
from helper.extra_utils import NN_CONTROL_STATE, ROBOT_STATE
from neuromeka import StopCategory, control_msgs

from scripts.act.infer import _config, _Controller, _InferenceTrace, _TaskRobot, _TracedPolicy
from scripts.act.infer_field_trace import sample_controller
from scripts.act.task_absolute import Home, TaskLimits


class _DeadlineExpired(grpc.RpcError):
    def code(self):
        return grpc.StatusCode.DEADLINE_EXCEEDED


class InferenceBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.limits = TaskLimits(None, None, 100, 2, 0.05, 0.5, 0.05, 0.1,
                                 enforce_tcp_bounds=False, approved=True, home=Home([0] * 6, 5, 5, 0.5, 1))
        self.disarm = Event()
        self.ack = {"code": "0"}
        self.mode = ROBOT_STATE.IDLE
        self.sdk = Mock()
        self.sdk.get_robot_data.side_effect = lambda: {
            "op_state": self.mode, "q": [0.0] * 6, "qdot": [0.0] * 6,
            "p": [290., -3., 460., 0., 0., 0.], "pdot": [0.0] * 6,
            "is_robot_connected": True, "sim_mode": False,
        }
        self.sdk.get_motion_data.return_value = {
            "is_in_motion": False, "is_stopping": False, "motion_queue_size": 0,
        }
        self.sdk.get_teleop_state.return_value = {
            "mode": control_msgs.TELE_RAW, "method": control_msgs.TELE_TASK_ABSOLUTE,
        }
        self.sdk.start_teleop.side_effect = lambda **_: self._set_mode(ROBOT_STATE.TELE_OP)
        self.sdk.stop_teleop.side_effect = lambda: self._set_mode(ROBOT_STATE.IDLE)
        self.sdk.stop_motion.side_effect = lambda **_: self._set_mode(ROBOT_STATE.IDLE)
        self.sdk.movetelel_abs.return_value = self.ack
        with patch("communication.robot.RobotClient", return_value=self.sdk):
            self.arm = _TaskRobot("offline", self.limits, self.disarm)
        robot, task = _config(Path("offline"), {"devices": {"ip": "offline"}}, self.limits)
        camera = Mock(get_all=Mock(return_value={"rgb": np.zeros((2, 2, 3)), "intrinsics": np.eye(3)}))
        self.controller = _Controller(robot, task, self.arm, dict.fromkeys(["cam1", "cam2"], camera))
        self.gripper = self.arm.gripper_client = Mock(gripper_pos=None, is_grasping=None)
        self.target = [264., -19., 459., 0., 0., 0.]
        self.action = {"robot_action_0": np.array(self.target), "gripper_action_0": 1,
                       "control_state": NN_CONTROL_STATE.TASK_IN_PROGRESS}
        self.controller.nn_policy = Mock(use_gripper=True, return_value=self.action)

    def _set_mode(self, mode):
        self.mode = mode
        return self.ack

    def _execute(self):
        with patch("scripts.act.infer._ARM_READBACK_S", 0):
            self.controller.exec_nn_control(0.04)
            try:
                self.assertTrue(self.controller.finished.wait(2))
            finally:
                self.controller.exec_nn_control_stop()

    def test_run_sends_absolute_target_and_stops(self):
        self.sdk.start_teleop.assert_not_called()
        self.sdk.movetelel_abs.assert_not_called()
        self._execute()
        self.assertIsNone(self.controller.error)
        self.sdk.start_teleop.assert_called_once_with(method=control_msgs.TELE_TASK_ABSOLUTE)
        self.sdk.movetelel_abs.assert_called_with(tpos=self.target, vel_ratio=0.05, acc_ratio=0.5)
        self.gripper.MoveGripperWThread.assert_called_with(gripper_value=1)
        self.assertEqual(self.mode, ROBOT_STATE.IDLE)
        self.assertGreaterEqual(self.sdk.stop_teleop.call_count, 2)

    def test_disarm_during_policy_call_prevents_send(self):
        def predict(**_):
            self.disarm.set()
            return self.action

        self.controller.nn_policy.side_effect = predict
        self._execute()
        self.assertIsNone(self.controller.error)
        self.sdk.movetelel_abs.assert_not_called()
        self.gripper.MoveGripperWThread.assert_not_called()
        self.assertEqual(self.mode, ROBOT_STATE.IDLE)

    def test_motion_rejection_skips_gripper_and_uses_cat2_if_stop_rejected(self):
        self.sdk.movetelel_abs.return_value = {"code": "1"}
        self.sdk.stop_teleop.side_effect = [self.ack, {"code": "1"}]
        self._execute()
        self.assertIn("MoveTeleL rejected", self.controller.error)
        self.assertIn("CAT2 stop confirmed", self.controller.error)
        self.sdk.movetelel_abs.assert_called_once()
        self.gripper.MoveGripperWThread.assert_not_called()
        self.sdk.stop_motion.assert_called_once_with(stop_category=StopCategory.CAT2)
        self.assertEqual(self.mode, ROBOT_STATE.IDLE)

    def test_unconfirmed_mode_stops_before_first_target(self):
        self.sdk.get_teleop_state.return_value["method"] = control_msgs.TELE_JOINT_ABSOLUTE
        self._execute()
        self.assertIn("mode unconfirmed", self.controller.error)
        self.sdk.movetelel_abs.assert_not_called()
        self.gripper.MoveGripperWThread.assert_not_called()
        self.assertEqual(self.mode, ROBOT_STATE.IDLE)

    def test_move_deadline_disarms_without_resend(self):
        rpc = self.sdk.control.stub.MoveTeleL
        rpc.side_effect = _DeadlineExpired()
        self.sdk.movetelel_abs.side_effect = lambda **_: self.sdk.control.MoveTeleL(None)
        self._execute()
        self.assertIn("DEADLINE_EXCEEDED", self.controller.error)
        rpc.assert_called_once_with(None, timeout=self.limits.rpc_s)
        self.gripper.MoveGripperWThread.assert_not_called()
        self.assertEqual(self.mode, ROBOT_STATE.IDLE)

    def test_optional_trace_records_chunk_observation_and_ack_separately_from_soft_stop(self):
        stream = StringIO()
        trace = _InferenceTrace(stream, {"checkpoint": "offline"})
        self.arm.trace = trace
        policy = _TracedPolicy.__new__(_TracedPolicy)
        policy.trace = trace
        policy.policy = SimpleNamespace(_action_queue=[])
        policy.use_gripper = True
        policy.reset = Mock()
        self.controller.nn_policy = policy

        def predict(**_):
            policy.policy._action_queue.append(1)
            return self.action

        with patch("scripts.act.infer.NN_policy.__call__", side_effect=predict):
            self._execute()
        self.assertIsNone(self.controller.error)
        trace.save()
        frames = json.loads(stream.getvalue())["frames"]
        first = frames[0]
        self.assertEqual(first["phase"], "policy")
        self.assertTrue(first["chunk_start"])
        self.assertEqual(first["observed_tcp_mm_deg"], [290., -3., 460., 0., 0., 0.])
        self.assertEqual(first["sdk_target_tcp_mm_deg"], self.target)
        self.assertTrue(first["sdk_acknowledged"])
        stamps = [first[k] for k in ("observation_host_s", "policy_started_host_s", "policy_finished_host_s",
                                    "sdk_sent_host_s", "sdk_reply_host_s")]
        self.assertEqual(stamps, sorted(stamps))
        self.assertEqual(frames[-1]["phase"], "soft_stop")
        self.assertTrue(frames[-1]["sdk_acknowledged"])
        self.assertNotIn("chunk_start", frames[-1])
        self.assertNotIn("observed_q_deg", first)
        self.assertNotIn("send_gate", first)

    def test_labeled_field_trace_reuses_observation_and_send_gate_reads(self):
        self.mode = ROBOT_STATE.TELE_OP
        self.arm.owns_teleop = True
        trace = self.arm.trace = _InferenceTrace(StringIO(), {}, basket_position="right")
        self.sdk.get_robot_data.reset_mock()
        self.sdk.get_teleop_state.reset_mock()
        self.arm.get_state()
        self.arm.tele_move(self.target)

        row = trace.rows[0]
        self.assertEqual(row["observed_q_deg"], [0.] * 6)
        self.assertEqual(row["observed_qdot_deg_s"], [0.] * 6)
        self.assertEqual(row["observed_op_state"], ROBOT_STATE.TELE_OP)
        self.assertTrue(row["send_gate"]["method_ok"])
        self.assertLessEqual(row["observation_host_s"], row["send_gate"]["observed_host_s"])
        self.assertLessEqual(row["send_gate"]["observed_host_s"], row["sdk_sent_host_s"])
        self.assertEqual(self.sdk.get_robot_data.call_count, 2)
        self.sdk.get_teleop_state.assert_called_once()
        self.sdk.get_control_state.assert_not_called()

        self.arm.stop_owned()
        with patch("builtins.input", side_effect=["failure", "transport stalled"]):
            trace.record_field_result()
        trace.save()
        field = json.loads(trace.stream.getvalue())["metadata"]["field_trial"]
        self.assertTrue(field["stop_confirmed"])
        self.assertEqual(field["basket_position"], "right")
        self.assertEqual(field["outcome"], "failure")
        self.assertEqual(field["stop_reason"], "transport stalled")

    def test_optional_sdk_samples_keep_their_own_timestamps_and_stop_when_unsupported(self):
        sample_ready = Event()
        self.arm.owns_teleop = True
        self.sdk.get_control_state.side_effect = [{"q": [0.] * 6, "qdes": [1.] * 6}, {}]
        self.sdk.get_safety_limits.return_value = {"joint_upper_limits": [175.] * 6}
        self.sdk.get_stop_state.return_value = {"category": 2}
        self.sdk.get_violation_data.return_value = {"violation_code": "0"}
        self.sdk.get_safety_control_data.side_effect = lambda: (sample_ready.set() or {"reduced_mode": False})
        field = {}
        with patch("scripts.act.infer_field_trace._SAMPLE_PERIOD_S", 0.001):
            with sample_controller(self.arm, field):
                self.assertTrue(sample_ready.wait(1))
                diag = field["sdk_diagnostics"]
                # Wait for one more safety sample, by which point the qdes stream stopped.
                sample_ready.clear()
                self.assertTrue(sample_ready.wait(1))
                self.arm.owns_teleop = False
        self.assertEqual(self.sdk.get_control_state.call_count, 2)
        first, second = diag["get_control_state"]
        self.assertEqual(first["qdes"], [1.] * 6)
        self.assertLessEqual(first["requested_host_s"], first["observed_host_s"])
        self.assertIsNone(second["qdes"])
        self.assertIn("error", second)
        self.assertEqual(diag["final_stop_state"]["category"], 2)
