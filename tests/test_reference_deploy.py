"""No-device replay of v8 route selection in both local ACT runners."""
from contextlib import nullcontext
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import warnings

import cv2
import numpy as np
import torch

from scripts.act import infer, infer_guided


class ReferenceDeploymentTest(unittest.TestCase):
    def test_default_experiment_cli_loads_the_trained_architecture(self):
        from scripts.act import experiment_record

        task = SimpleNamespace(model_config=SimpleNamespace(model_dir="offline", model_file="policy_last.ckpt"))
        argv = ["act", "offline", "--vel-ratio", "0.10", "--duration", "70", "--experiment"]
        with (patch("sys.argv", argv), patch("sys.stdin.isatty", return_value=True),
              patch("builtins.input", return_value="L4"),
              patch.object(infer, "check_series_gate", return_value="offline"),
              patch.object(experiment_record, "Experiment", return_value=nullcontext()),
              patch.object(infer, "_run") as run,
              patch.object(infer.NN_policy, "__init__", self.fake_init),
              patch.object(infer_guided.torch, "load") as load):
            for temporal in (False, True):
                run.reset_mock()
                if temporal:
                    # Execute the actual -m entry point, including its choice of factory.
                    with warnings.catch_warnings():
                        warnings.filterwarnings("ignore", message=".*infer_temporal.*found in sys.modules.*")
                        runpy.run_module("scripts.act.infer_temporal", run_name="__main__")
                else:
                    infer.main()
                run.assert_called_once()
                factory = run.call_args.kwargs["policy_factory"]
                for guided in (False, True):
                    load.return_value = ({f"model.{name}.weight": None for name in
                                          ("handle_guidance", "task_context", "path_reference")}
                                         if guided else {"model.action_head.weight": None})
                    trace = infer._InferenceTrace(None, {}, experiment=Mock(row={}))
                    policy = factory(None, task, trace)
                    self.assertEqual(hasattr(policy, "reference_trial"), guided)
                    self.assertEqual("path_reference" in trace.metadata, guided)
                    self.assertEqual(hasattr(policy, "ensembler"), temporal)
                    if not guided:
                        with self.assertRaisesRegex(ValueError, "Expected a guided ACT"):
                            infer_guided.guided_policy(None, task, trace, temporal=temporal)

    def check_route(self, ref, row, flag):
        indices, flags = ref.set_route.call_args.args
        self.assertEqual(indices.tolist(), [row])
        self.assertEqual(flags.tolist(), [flag])

    @staticmethod
    def fake_init(wrapper, _robot, _task):
        wrapper.image_crop = {}
        ref = SimpleNamespace(keys=torch.arange(405).float().reshape(135, 3), set_route=Mock())
        wrapper.policy = SimpleNamespace(
            _action_queue=[], reset=Mock(),
            config=SimpleNamespace(num_robots=1, use_success_detector=False, n_action_steps=10, chunk_size=20),
            model=SimpleNamespace(task_context=Mock(), path_reference=ref, register_forward_hook=Mock()))
        wrapper.use_gripper = False
        wrapper.control_mode = infer_guided.ControlMode.TASK_SPACE
        wrapper.gripper_mode = infer_guided.GripperMode.BINARY

    def test_first_live_shelf_image_locks_route_until_reset(self):
        from scripts.act import path_reference, reference_route

        task = SimpleNamespace(model_config=SimpleNamespace(model_dir="offline", model_file="policy_last.ckpt"))
        keys = {f"model.{prefix}.fixture": None for prefix in
                ("handle_guidance", "task_context", "path_reference")}
        rgb = np.random.default_rng(12).integers(0, 256, (480, 640, 3), dtype=np.uint8)
        blank = np.zeros_like(rgb)
        inputs = {"images.rgb.cam1": blank, "images.rgb.cam2": rgb}
        with (patch.object(infer_guided.torch, "load", return_value=keys),
              patch.object(infer.NN_policy, "__init__", self.fake_init),
              patch.object(infer.NN_policy, "__call__", return_value={"gripper_action_0": 1})):
            for temporal in (False, True):
                trace = infer._InferenceTrace(None, {"zone": "R6"}, experiment=Mock(row={}))
                wrapper = infer_guided.guided_policy(None, task, trace, temporal=temporal)
                self.assertEqual(trace.metadata["path_reference"], path_reference.FORMAT)
                ref = wrapper.policy.model.path_reference
                observed = np.zeros(6)
                with (patch.object(reference_route, "select", side_effect=[0, -1, 133]) as pick,
                      patch.object(reference_route, "same_layout", side_effect=[True, False]) as compatible):
                    wrapper.reset()
                    wrapper(**inputs)  # Warm-up before a real observation
                    self.check_route(ref, -1, False)
                    pick.assert_not_called()
                    wrapper.task_history.observe(observed, observed, [300., 0., 450.])
                    wrapper(**inputs)
                    self.check_route(ref, 0, True)
                    picked_rgb, bank = pick.call_args.args
                    np.testing.assert_array_equal(picked_rgb, cv2.resize(rgb, (224, 224)))
                    np.testing.assert_array_equal(bank, ref.keys.numpy())
                    np.testing.assert_array_equal(compatible.call_args.args[1], bank[0])
                    ref.set_route.reset_mock()
                    if not temporal:
                        wrapper.policy._action_queue.append(None)
                        wrapper()
                        ref.set_route.assert_not_called()
                        wrapper.policy._action_queue.clear()
                    wrapper(**{"images.rgb.cam2": blank})
                    self.assertEqual(ref.set_route.call_count, 1)
                    self.check_route(ref, 0, True)
                    self.assertEqual(pick.call_count, 1)
                    self.assertEqual(trace.experiment.row["path_reference_row"], 0)
                    self.assertTrue(trace.metadata["path_reference_same_layout"])

                    wrapper.reset()
                    wrapper.task_history.observe(observed, observed, [300., 0., 450.])
                    wrapper(**{"images.rgb.cam2": blank})
                    wrapper(**inputs)
                    self.check_route(ref, -1, False)
                    self.assertEqual(pick.call_count, 2)
                    self.assertEqual(compatible.call_count, 1)
                    self.assertEqual(trace.experiment.row["path_reference_row"], -1)
                    wrapper.reset()
                    wrapper.task_history.observe(observed, observed, [300., 0., 450.])
                    wrapper(**inputs)
                    self.check_route(ref, 133, False)
                    self.assertFalse(trace.experiment.row["path_reference_same_layout"])

    def test_invalid_key_bank_rejected_before_control(self):
        ref = SimpleNamespace(keys=torch.full((135, 3), float("nan")), set_route=Mock())
        with self.assertRaisesRegex(ValueError, "retrieval keys"):
            infer_guided._ReferenceTrial(ref)
        ref.set_route.assert_not_called()


if __name__ == "__main__":
    unittest.main()
