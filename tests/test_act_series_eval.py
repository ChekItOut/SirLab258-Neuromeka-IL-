"""CPU-only checks for validation timing and offline safety screening."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

try:
    import torch
    from scripts.act import series_eval as evaluation
except ModuleNotFoundError as error:
    if error.name not in {"torch", "nrmk_il", "torchvision", "h5py"}:
        raise
    raise unittest.SkipTest("Use the pinned Neuromeka ACT training environment") from error


class SeriesEvalTest(unittest.TestCase):
    def test_combined_v9_validation_preserves_grasp_task_and_reference(self):
        """Exercise the final report merge, not just the per-episode diagnostics."""
        from scripts.act.grasp_refinement import FORMAT

        reference = SimpleNamespace(keys=torch.zeros(1, 3), paths=torch.zeros(1, 2))
        model = SimpleNamespace(grasp_refinement=object(), task_context=object(), path_reference=reference)

        def replay(_policy, _file, heldout, _device, **kwargs):
            if heldout:
                kwargs["grasp_rows"].append(list(range(8)))
                kwargs["reference_weights"].append(torch.ones(1))
                kwargs["task_predictions"].append(torch.zeros(1, 2))
            return np.zeros(3), np.zeros(1), [0., 0., 0., 1.], [0., 0., 0.]

        with (TemporaryDirectory() as folder,
              patch.object(evaluation, "_load", return_value=SimpleNamespace(model=model)),
              patch.object(evaluation.h5py, "File"),
              patch.object(evaluation, "_episode", side_effect=replay),
              patch("scripts.act.reference_route.select", return_value=-1),
              patch("scripts.act.task_context.diagnostics", return_value={"stage_accuracy": 1.})):
            root = Path(folder)
            for ep in range(60):
                (root / f"{ep}.h5").touch()
            np.save(root / "keys.npy", reference.keys.numpy())
            np.save(root / "paths.npy", reference.paths.numpy())
            np.save(root / "route-inputs.npy", np.tile([-1, 0], (60, 1)))
            np.savez(root / "labels.npz", episode=[0])
            report = evaluation.evaluate(root, root, [0], True, device="cpu",
                                         task_path=root / "labels.npz", common_ids=[0],
                                         reference_dir=root, grasp_refinement=FORMAT)
        self.assertEqual(report["grasp_refinement"], FORMAT)
        self.assertEqual(report["grasp_at_expert_close"]["command_after12_xy_mm"], 5.)
        self.assertEqual(report["task"]["stage_accuracy"], 1.)
        self.assertEqual(report["v3_common"]["val_frames"], 1)
        self.assertEqual(report["reference_weight_mean"], 1.)

    def test_last_action_replication(self):
        cfg = SimpleNamespace(output_shapes=["action.end_pos"])
        data = {"action.end_pos": np.arange(25, dtype=np.float32)[:, None]}
        targets = evaluation._targets(data, cfg, "cpu")
        np.testing.assert_equal(targets["action.end_pos"][23, :, 0].numpy(), [23] + [24] * 19)
        self.assertEqual(int(targets["is_pad"][23].sum()), 18)
        self.assertFalse(targets["is_pad"][5].any())

    def test_temporal_weights_are_oldest_first(self):
        raw = torch.rand((43, 20, 10), generator=torch.Generator().manual_seed(0))
        averaged = evaluation._temporal(raw)
        for t in range(len(raw)):
            ticks = torch.arange(max(t - 19, 0), t + 1)
            weights = torch.softmax(-.01 * torch.arange(len(ticks)), dim=0)
            expected = (raw[ticks, t - ticks] * weights[:, None]).sum(0)
            torch.testing.assert_close(averaged[t], expected)

    def test_safety_and_masked_rotation_tail(self):
        # A valid prediction for tick t+s must be compared to the command at
        # t+s. Invalid terminal slots carry no physical command.
        n = 24
        theta = np.deg2rad(np.arange(n) * 8)
        c, s = np.cos(theta), np.sin(theta)
        rotations = np.tile(np.eye(3), (n, 1, 1))
        rotations[:, 0, 0], rotations[:, 1, 1] = c, c
        rotations[:, 1, 0], rotations[:, 0, 1] = s, -s
        data = {"action.end_pos": np.zeros((n, 3), np.float32),
                "action.end_ori": rotations[:, None],
                "observation.end_position": np.zeros((n, 3)),
                "observation.end_orientation": rotations[:, None]}
        policy = SimpleNamespace(config=SimpleNamespace(input_shapes={}, output_shapes=["action.end_pos"]),
                                 unnormalize_outputs=lambda x: x)
        raw = torch.zeros(n, 20, 10)
        ids = (np.arange(n)[:, None] + np.arange(20)).clip(max=n - 1)
        raw[..., 3:9] = torch.tensor(rotations[ids].transpose(0, 1, 3, 2)[:, :, :2].reshape(n, 20, 6))
        raw[..., 9] = 1
        raw[-1, 1:, 3:9] *= -1
        metrics = dict(loss=torch.tensor(.3), l1_loss=torch.tensor(.2), kld_loss=torch.tensor(.01))

        def run():
            with (patch.object(evaluation, "_infer", return_value=raw),
                  patch.object(evaluation, "_training_forward", return_value=(metrics, None))):
                terms, angles, first, maxima = evaluation._episode(policy, data, True, "cpu")
                return evaluation._summary(terms, [angles], [first], [maxima])

        good = run()
        self.assertTrue(good["safety_passed"])
        self.assertLess(good["chunk_rotation_max_deg"], .1)
        self.assertAlmostEqual(good["val_loss"], .3)
        raw[-2, 1, 3:9] *= -1
        failed = run()
        self.assertTrue(failed["rotation_179_detected"])
        self.assertFalse(failed["safety_passed"])

    def test_unseen_start_gate_separate_from_validation(self):
        start = [[1., 2., 5., 1.], [10., 16., 32., 0.]]
        summary = evaluation._summary(np.zeros(3), [np.zeros(2)], start, [[.1, .1, 0.]])
        self.assertCountEqual(summary["safety_failures"],
                              ["start_rotation", "start_position", "start_gripper_not_open"])
        self.assertEqual(summary["val_frames"], 2)
        with self.assertRaises(FloatingPointError):
            evaluation._summary(np.zeros(3), [np.array([np.nan])], start, [[1., 1., 0.]])
