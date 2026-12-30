"""Offline checks for the optional command clock, without robot or serial I/O."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from scripts.act import infer, infer_guided
from scripts.act.gripper_features import elapsed_seconds
from scripts.act.mark7 import Mark7Client


class GripperDeploymentTest(unittest.TestCase):
    @staticmethod
    def arm(with_trace):
        arm = infer._TaskRobot.__new__(infer._TaskRobot)
        arm.disarm = infer.Event()
        arm.owns_teleop = True
        arm.experiment = Mock() if with_trace else None
        arm.trace = infer._InferenceTrace(None, {}, experiment=arm.experiment) if with_trace else None
        transport = Mock()
        transport.write.side_effect = len
        arm.gripper_client = Mark7Client(transport)
        arm.get_robot_data = Mock(return_value=dict(p=[0.] * 6, pdot=[0.] * 6, q=[0.] * 6))
        arm.command_clock = infer_guided._CommandClock()
        return arm, transport

    def test_matches_training_before_writes_with_and_without_trace(self):
        commands = [1, 1, 0, 0, 1, 1]
        observed = 1e7 + np.arange(len(commands)) / 30
        written = observed + 0.006
        for with_trace in (False, True):
            arm, _ = self.arm(with_trace)
            times = []
            for now, done, command in zip(observed, written, commands):
                with patch.object(infer, "monotonic", return_value=now):
                    arm.get_state()
                times.append(arm.command_clock.elapsed)
                with patch.object(infer, "monotonic", return_value=done):
                    arm.move_gripper("thread", command)
                # A write may only affect the next observation.
                self.assertEqual(arm.command_clock.elapsed, times[-1])
                if with_trace:
                    self.assertEqual(arm.trace.current["gripper_elapsed_s"], times[-1])
            np.testing.assert_allclose(times, elapsed_seconds(observed, written, commands))

    def test_failed_write_does_not_start_clock(self):
        arm, transport = self.arm(True)
        arm.get_state()
        transport.write.side_effect = OSError("transport failure")
        with self.assertRaises(OSError):
            arm.move_gripper("thread", 0)
        self.assertTrue(arm.trace.current["gripper_error"])
        self.assertNotIn("gripper_sent_s", arm.trace.current)
        arm.get_state()
        self.assertEqual(arm.command_clock.elapsed, -1.)

    @staticmethod
    def fake_init(wrapper, _robot, _task):
        wrapper.policy = SimpleNamespace(
            _action_queue=[], reset=Mock(),
            config=SimpleNamespace(num_robots=1, use_success_detector=False, n_action_steps=10, chunk_size=20),
            model=SimpleNamespace(gripper_clock=Mock(), register_forward_hook=Mock()))
        wrapper.use_gripper = False
        wrapper.control_mode = infer_guided.ControlMode.TASK_SPACE
        wrapper.gripper_mode = infer_guided.GripperMode.BINARY

    def test_guided_loading_and_queue(self):
        task = SimpleNamespace(model_config=SimpleNamespace(model_dir="offline", model_file="policy_last.ckpt"))
        keys = {"model.handle_guidance.fixture": None}
        with (patch.object(infer_guided.torch, "load", return_value=keys),
              patch.object(infer.NN_policy, "__init__", self.fake_init),
              patch.object(infer.NN_policy, "__call__", return_value={"gripper_action_0": 0})):
            for temporal in (False, True):
                wrapper = infer_guided.guided_policy(None, task, temporal=temporal)
                self.assertFalse(hasattr(wrapper, "command_clock"))
                wrapper()
            keys["model.gripper_clock.to_state.weight"] = None
            for temporal in (False, True):
                wrapper = infer_guided.guided_policy(None, task, temporal=temporal)
                clock = wrapper.command_clock
                put = wrapper.policy.model.gripper_clock.set_elapsed
                wrapper()
                put.assert_called_once_with(-1.)
                self.assertIsNone(clock.changed_at)  # Predicted close has no effect.
                clock.sent(0, 10.)
                clock.observe(10.25)
                if not temporal:
                    wrapper.policy._action_queue.append(None)
                    wrapper()
                    put.assert_called_once_with(-1.)
                    wrapper.policy._action_queue.clear()
                wrapper()
                put.assert_called_with(0.25)
                wrapper.reset()
                self.assertIs(wrapper.command_clock, clock)
                self.assertEqual(clock.elapsed, -1.)
                put.assert_called_with(-1.)


if __name__ == "__main__":
    unittest.main()
