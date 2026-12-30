"""Model identification from synthetic ACT bundles only."""

from hashlib import sha256
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.act import experiment_model
from scripts.act.experiment_model import describe_model


def _save(path, **values):
    path.write_text(json.dumps(values), encoding="utf-8")


class ModelTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.runs = self.root / "runs"
        self.source = self.runs / "base-training"
        self.source.mkdir(parents=True)
        _save(self.source / "run.json", model_id="base", dataset_id="ds", dataset_name="IL",
              episodes={"train": [1, 2, 3], "validation": [4]}, frames=400, parent_checkpoint=None)
        self.run = self.runs / "handle-B-training"
        self.bundle = self.run / "checkpoints/epoch-20"
        self.bundle.mkdir(parents=True)
        _save(self.run / "run.json", model_id="v4", dataset_id="ds", source_run=str(self.source),
              parent_checkpoint=None, variant="B", mode="both", repo_commit="abc")
        _save(self.bundle / "checkpoint.json", cumulative_epoch=20, cumulative_optimizer_step=80)
        _save(self.bundle.parent / "training-runtime.json", training_mode="optimized")
        (self.bundle / "policy_last.ckpt").write_bytes(b"fake ACT weights")
        (self.bundle / "config.yaml").write_text("base: {policy_class: act}\npolicy: {n_action_steps: 10}\n")

    def test_training_metadata_and_aliases(self):
        self.run.joinpath("alias").symlink_to(self.bundle, target_is_directory=True)
        (self.runs / "old-name").symlink_to(self.run, target_is_directory=True)
        (self.bundle.parent / "train-metrics.csv").write_text(
            "cumulative_epoch,cumulative_optimizer_step,continuation_optimizer_step,total_loss\n"
            "20,80,80,0.123\n30,120,120,0.001\n")
        # The canonical path and symlink must not scan or digest other policies.
        with patch.object(experiment_model, "_candidates", side_effect=AssertionError):
            model = describe_model(self.bundle, self.runs)
            self.assertEqual(model, describe_model(self.runs / "old-name/alias", self.runs))
        self.assertEqual(model["weights_sha256"], sha256(b"fake ACT weights").hexdigest())
        self.assertRegex(model["id"], r"^[a-f0-9]{64}$")
        self.assertEqual(model["name"], "v4")
        self.assertEqual(model["run"], self.run.name)
        self.assertEqual((model["epoch"], model["step"], model["loss"]), (20, 80, 0.123))
        self.assertEqual((model["dataset_id"], model["dataset_name"]), ("ds", "IL"))
        self.assertEqual((model["episodes"], model["frames"]), (3, 400))
        self.assertEqual(model["training_type"], "scratch")
        self.assertEqual(model["training_mode"], "optimized")
        self.assertEqual(model["training"]["mode"], "both")
        self.assertEqual(model["git"]["repo_commit"], "abc")
        self.assertIsNone(model["git"]["official_commit"])
        self.assertEqual(model["architecture"]["policy_class"], "act")
        self.assertEqual(model["warnings"], [])
        json.dumps(model, allow_nan=False)

    def test_deployment_copy_detached_copy_and_horizon_share_origin(self):
        expected = describe_model(self.bundle, self.runs)
        for target in [self.bundle.parent, self.root / "detached", self.runs / "copy"]:
            target.mkdir(exist_ok=True)
            (target / "policy_last.ckpt").write_bytes(b"fake ACT weights")
            (target / "config.yaml").write_text("policy: {n_action_steps: 2}\n")
            (target / "dataset_stats.pkl").write_bytes(b"not a pickle")
            actual = describe_model(target, self.runs)
            self.assertEqual(actual["id"], expected["id"])
            self.assertEqual(actual["training_checkpoint"], str(self.bundle))
            self.assertEqual(actual["checkpoint"], str(target))
        (self.bundle / "config.yaml").write_text("policy: {n_action_steps: 1}\n")
        self.assertEqual(describe_model(self.bundle, self.runs)["id"], expected["id"])

    def test_distinct_runs_epochs_ambiguous_copies_and_replaced_weights(self):
        other = self.runs / "other"
        copytree(self.run, other)
        copytree(self.bundle, self.bundle.parent / "epoch-10")
        _save(self.bundle.parent / "epoch-10/checkpoint.json", cumulative_epoch=10, cumulative_optimizer_step=40)
        copies = [self.root / "first", self.root / "second"]
        for copy in copies:
            copytree(self.bundle, copy)
            info = describe_model(copy, self.runs)
            self.assertIn("Ambiguous", " ".join(info["warnings"]))
            self.assertIsNone(info["run"])
        paths = [self.bundle, other / "checkpoints/epoch-20", self.bundle.parent / "epoch-10", *copies]
        ids = {describe_model(path, self.runs)["id"] for path in paths}
        self.assertEqual(len(ids), len(paths))
        (self.bundle / "policy_last.ckpt").write_bytes(b"changed ACT weights")
        self.assertNotIn(describe_model(self.bundle, self.runs)["id"], ids)

    def test_weight_only_continuation_and_full_resume(self):
        _save(self.run / "run.json", model_alias="ft", source_checkpoint="/parent",
              source_weights_sha256="abc", optimizer_state_restored=False,
              split={"train": [0, 2], "validation": [1], "train_frames": 200})
        (self.run / "train-metrics.csv").write_text(
            "cumulative_epoch,cumulative_optimizer_step,continuation_optimizer_step,total_loss\n"
            "20,80,40,0.12\n")
        model = describe_model(self.bundle / "policy_last.ckpt", self.runs)
        self.assertEqual(model["training_type"], "fine_tune")
        self.assertEqual(model["parent_weights_sha256"], "abc")
        self.assertEqual(model["continuation_step"], 40)
        self.assertEqual((model["episodes"], model["frames"]), (2, 200))
        _save(self.run / "run.json", parent_checkpoint="/parent", resume="full optimizer")
        model = describe_model(self.bundle, self.runs)
        self.assertEqual(model["training_type"], "resume")

    def test_completion_metrics_are_for_final_epoch_only(self):
        _save(self.run / "completion.json", training={"cumulative_epoch": 30},
              final_training_metrics={"cumulative_epoch": 30, "total_loss": 0.5})
        self.assertIsNone(describe_model(self.bundle, self.runs)["loss"])
        _save(self.run / "completion.json", training={"cumulative_epoch": 20},
              final_training_metrics={"cumulative_epoch": "20", "total_loss": "0.2"})
        self.assertEqual(describe_model(self.bundle, self.runs)["loss"], 0.2)

    def test_inconsistent_provenance_cannot_merge_or_borrow_metrics(self):
        _save(self.run / "completion.json", training={"cumulative_epoch": 20},
              weights_sha256=sha256(b"previous weights").hexdigest())
        (self.bundle.parent / "train-metrics.csv").write_text(
            "cumulative_epoch,cumulative_optimizer_step,total_loss\n20,80,0.123\n")
        info = describe_model(self.bundle, self.runs)
        self.assertIsNone(info["loss"])
        self.assertIn("Weights differ", " ".join(info["warnings"]))
        copy = self.bundle.parent / "epoch-30"
        copytree(self.bundle, copy)
        conflicting = describe_model(copy, self.runs)
        self.assertNotEqual(info["id"], conflicting["id"])
        self.assertIn("disagree", " ".join(conflicting["warnings"]))

    def test_legacy_weights_layout_matches_detached_copy(self):
        legacy = self.source / "train/weights/capstone_act_rgb/model/epoch-50"
        legacy.mkdir(parents=True)
        _save(legacy / "checkpoint.json", cumulative_epoch=50, cumulative_optimizer_step=200)
        (legacy / "policy_last.ckpt").write_bytes(b"legacy")
        copy = self.root / "temporary"
        copy.mkdir()
        (copy / "policy_last.ckpt").write_bytes(b"legacy")
        info = describe_model(copy, self.runs)
        self.assertEqual(info["id"], describe_model(legacy, self.runs)["id"])
        self.assertEqual(info["name"], "base")
        self.assertEqual((info["epoch"], info["step"]), (50, 200))

    def test_partial_or_corrupt_metadata_and_missing_weights(self):
        orphan = self.root / "orphan"
        orphan.mkdir()
        (orphan / "checkpoint.json").write_text("broken")
        (orphan / "config.yaml").write_text("policy: [")
        with self.assertRaises(FileNotFoundError):
            describe_model(orphan, self.runs)
        (orphan / "policy_last.ckpt").write_bytes(b"unknown")
        model = describe_model(orphan, self.runs)
        self.assertIsNone(model["run"])
        self.assertIsNone(model["epoch"])
        self.assertIsNone(model["step"])
        self.assertIsNone(model["episodes"])
        self.assertEqual(model["training_type"], "unknown")
        self.assertTrue(model["warnings"])
        self.assertEqual(model, describe_model(orphan, self.runs))
        json.dumps(model, allow_nan=False)
