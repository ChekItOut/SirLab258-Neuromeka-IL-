"""Exercise v7 deployment without a controller, camera, socket or serial port."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from scripts.act import infer, infer_guided
from scripts.act.mark7 import Mark7Client
from scripts.act.task_history import episode_history


class TaskDeploymentTest(unittest.TestCase):
    @staticmethod
    def arm(trace):
        arm = infer._TaskRobot.__new__(infer._TaskRobot)
        arm.trace = trace
        arm.experiment = trace.experiment if trace else None
        arm.disarm = infer.Event()
        arm.owns_teleop = False
        arm.get_robot_data = Mock(return_value=dict(q=[1.] * 6, qdot=[2.] * 6,
                                                     p=[310., -10., 420., 0., 0., 0.], pdot=[0.] * 6))
        arm._is_teleop_mode = Mock(return_value=True)
        arm.limits = Mock()
        arm.limits.pose.side_effect = np.asarray
        arm._sdk = Mock()
        arm._sdk.movetelel_abs.return_value = {"code": "0"}
        transport = Mock()
        transport.write.side_effect = len
        arm.gripper_client = Mark7Client(transport)
        return arm, transport

    @staticmethod
    def fake_init(wrapper, _robot, _task):
        wrapper.policy = SimpleNamespace(
            _action_queue=[], reset=Mock(),
            config=SimpleNamespace(num_robots=1, use_success_detector=False, n_action_steps=10, chunk_size=20),
            model=SimpleNamespace(task_context=Mock(), register_forward_hook=Mock()))
        wrapper.use_gripper = False
        wrapper.control_mode = infer_guided.ControlMode.TASK_SPACE
        wrapper.gripper_mode = infer_guided.GripperMode.BINARY

    def test_observation_and_previous_writes_match_offline_history(self):
        from scripts.act.task_context import FORMAT

        task = SimpleNamespace(model_config=SimpleNamespace(model_dir="offline", model_file="policy_last.ckpt"))
        keys = {"model.handle_guidance.fixture": None, "model.task_context.fixture": None}
        # The fixture predicts an open command at every call. Only simulated
        # Mark7 writes below should affect the task context.
        with (patch.object(infer_guided.torch, "load", return_value=keys),
              patch.object(infer.NN_policy, "__init__", self.fake_init),
              patch.object(infer.NN_policy, "__call__", return_value={"gripper_action_0": 1})):
            for temporal in (False, True):
                for traced in (False, True):
                    trace = infer._InferenceTrace(None, {}, experiment=Mock()) if traced else None
                    wrapper = infer_guided.guided_policy(None, task, trace, temporal=temporal)
                    self.assertFalse(hasattr(wrapper, "command_clock"))
                    if trace:
                        self.assertEqual(trace.metadata["task_context"], FORMAT)
                        self.assertNotIn("gripper_clock", trace.metadata)
                    arm, _ = self.arm(trace)
                    arm.task_history = wrapper.task_history
                    supply = wrapper.policy.model.task_context.set_history
                    wrapper.reset()
                    arm.get_state()  # Unarmed Home read.
                    self.assertFalse(arm.task_history.features().any())
                    arm.owns_teleop = True
                    targets = [[311. + i, -10., 420., 0., 0., 0.] for i in range(3)]
                    expected = episode_history({
                        "observation.qpos": np.deg2rad(np.ones((3, 6))),
                        "observation.qvel": np.deg2rad(np.full((3, 6), 2.)),
                        "observation.end_position": np.tile([.310, -.010, .420], (3, 1)),
                        "observation.prev_gripper_command": np.array([[1.], [0.], [1.]]),
                        "action.end_pos": np.asarray(targets)[:, :3] * .001,
                    })
                    for i, target in enumerate(targets):
                        arm.get_state()
                        cached = i == 1 and not temporal
                        wrapper.policy._action_queue[:] = [None] if cached else []
                        supply.reset_mock()
                        wrapper()
                        self.assertEqual(supply.call_count, int(not cached))
                        if not cached:
                            np.testing.assert_allclose(supply.call_args.args[0][0], expected[i], atol=3e-6)
                        arm.tele_move(target)
                        arm.move_gripper("thread", int(i > 0))
                        np.testing.assert_allclose(arm.task_history.features()[0], expected[i], atol=3e-6)
                    self.assertEqual(arm.get_robot_data.call_count, 4)
                    wrapper.reset()
                    self.assertIs(arm.task_history, wrapper.task_history)
                    self.assertFalse(supply.call_args.args[0].any())

    def test_failed_writes_are_not_history(self):
        arm, transport = self.arm(None)
        arm.task_history = Mock()
        arm.owns_teleop = True
        arm._sdk.movetelel_abs.return_value = {"code": "1"}
        with self.assertRaisesRegex(RuntimeError, "MoveTeleL rejected"):
            arm.tele_move([300., 0., 420., 0., 0., 0.])
        arm.task_history.command.assert_not_called()
        transport.write.side_effect = OSError("failed write")
        with self.assertRaises(OSError):
            arm.move_gripper("thread", 0)
        arm.task_history.gripper.assert_not_called()


if __name__ == "__main__":
    unittest.main()
