"""Check the v8-b runner using CPU fakes only. No hardware or field inference."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import torch

from scripts.act import infer, infer_guided


class ResidualDeploymentTest(unittest.TestCase):
    @staticmethod
    def fake_init(wrapper, _robot, _task):
        wrapper.image_crop = {}
        model = SimpleNamespace(
            task_context=Mock(), pose_residual=Mock(), register_forward_hook=Mock(),
            path_reference=SimpleNamespace(keys=torch.zeros(135, 3), set_route=Mock()))
        wrapper.policy = SimpleNamespace(
            _action_queue=[], reset=Mock(), model=model,
            config=SimpleNamespace(num_robots=1, use_success_detector=False, n_action_steps=10, chunk_size=20))
        wrapper.use_gripper = False
        wrapper.control_mode = infer_guided.ControlMode.TASK_SPACE
        wrapper.gripper_mode = infer_guided.GripperMode.BINARY

    def test_new_chunks_use_current_measured_rotation(self):
        from scripts.act.pose_residual import FORMAT

        task = SimpleNamespace(model_config=SimpleNamespace(model_dir="offline", model_file="fixture"))
        keys = {f"model.{prefix}.fixture": None for prefix in
                ("handle_guidance", "task_context", "path_reference", "pose_residual")}
        with (patch.object(infer_guided.torch, "load", return_value=keys),
              patch.object(infer.NN_policy, "__init__", self.fake_init),
              patch.object(infer.NN_policy, "__call__", return_value={"gripper_action_0": 1})):
            for temporal in (False, True):
                trace = infer._InferenceTrace(None, {})
                policy = infer_guided.guided_policy(None, task, trace, temporal=temporal)
                self.assertEqual(trace.metadata["pose_residual"], FORMAT)
                setter = policy.policy.model.pose_residual.set_rotation
                policy.reset()
                np.testing.assert_array_equal(setter.call_args.args[0], np.eye(3)[None])
                observed = np.zeros(6)
                xyz = [320., -4., 540.]
                policy.task_history.observe(observed, observed, xyz)
                policy(**{"end_pose": np.array([*xyz, 90., 0., 90.]),
                          "images.rgb.cam2": np.zeros((224, 224, 3), np.uint8)})
                # Rz(+90) @ Rx(+90) sends X->Y, Y->Z, Z->X.
                np.testing.assert_allclose(setter.call_args.args[0],
                                           [[[0.,0.,1.],[1.,0.,0.],[0.,1.,0.]]], atol=1e-6)
                setter.reset_mock()
                if not temporal:
                    policy.policy._action_queue.append(None)
                    policy()
                    setter.assert_not_called()
                    policy.policy._action_queue.clear()
                policy(end_pose=np.array([*xyz, 0., -90., 0.]))
                np.testing.assert_allclose(setter.call_args.args[0],
                                           [[[0.,0.,-1.],[0.,1.,0.],[1.,0.,0.]]], atol=1e-6)
                setter.reset_mock()
                for invalid in (np.zeros(5), np.array([*xyz, np.nan, 0., 0.])):
                    with self.assertRaisesRegex(ValueError, "measured TCP"):
                        policy(end_pose=invalid)
                with self.assertRaises(KeyError):
                    policy()
                setter.assert_not_called()
                policy.reset()
                np.testing.assert_array_equal(setter.call_args.args[0], np.eye(3)[None])

    def test_missing_reference_rejected_before_constructing_model(self):
        cfg = SimpleNamespace(control_mode=infer_guided.ControlMode.TASK_SPACE, num_robots=1,
                              robot_mode=None, use_success_detector=False, temporal_ensemble_momentum=None)
        with (patch.object(infer_guided.GripperMode, "robot_mode_to_gripper_mode",
                           return_value=infer_guided.GripperMode.BINARY),
              self.assertRaisesRegex(ValueError, "requires a v8 training reference")):
            infer_guided._guided_act(cfg, None, contextual=True, residual=True)
