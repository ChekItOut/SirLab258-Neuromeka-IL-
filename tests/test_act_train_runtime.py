"""CPU-only checks for the shared ACT training wrapper. Uses the training PYTHONPATH."""

import argparse
from contextlib import nullcontext
import csv
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

try:
    import imitate
except ModuleNotFoundError as error:
    if error.name != "imitate":
        raise
    raise unittest.SkipTest("Run with the Neuromeka IL training PYTHONPATH") from error

import torch

from scripts.act import train


class RuntimeTest(unittest.TestCase):
    def test_mode_selection(self):
        with patch.dict(os.environ):
            os.environ.pop("ACT_TRAINING_MODE", None)
            parser = argparse.ArgumentParser()
            train.add_training_mode(parser)
            self.assertEqual(parser.parse_args([]).training_mode, "optimized")
            self.assertEqual(parser.parse_args(["--training-mode", "original"]).training_mode, "original")
            os.environ["ACT_TRAINING_MODE"] = "original"
            parser = argparse.ArgumentParser()
            train.add_training_mode(parser)
            self.assertEqual(parser.parse_args([]).training_mode, "original")
            self.assertEqual(parser.parse_args(["--training-mode", "optimized"]).training_mode, "optimized")

    def test_staged_metrics_checkpoint_and_finetune(self):
        # Exercise train_bc's in-place summary and the checkpoint hook without
        # constructing an optimizer, executing a model or writing weights.
        for mode in train.TRAINING_MODES:
            with self.subTest(mode=mode), TemporaryDirectory() as directory:
                root = Path(directory)
                parent = root / "parent"
                parent.mkdir()
                (parent / "checkpoint.json").write_text(
                    '{"cumulative_epoch": 120, "cumulative_optimizer_step": 85320}')
                config = SimpleNamespace(dagger_mode=False, ckpt_dir=root, dataset_dir=root,
                                         pretrained_ckpt_dir=parent)
                class Loader(list):
                    dataset = SimpleNamespace(camera_names=["cam1", "cam2"])

                loader = Loader([0, 1])
                active = [0, 1]
                expected = active if mode == "optimized" else loader
                detach = imitate.detach_dict

                def monitor(**kw):
                    self.assertIs(kw["train_dataloader"], expected)
                    for index in expected:
                        values = {"l1_loss": 1.0 + index, "kld_loss": 0.25 * index}
                        if mode == "optimized":
                            values = {k: torch.tensor(v) for k, v in values.items()}
                        values["loss"] = torch.tensor(1.0 + index * 3.5)
                        data = imitate.detach_dict(values)
                        if index == 0:
                            total = data
                        else:
                            for key, value in data.items():
                                total[key] += value
                    imitate.update_pbar(None, {"epoch": 0, "loss": total["loss"] / len(expected)})

                with (patch("scripts.act.train_optimized.optimized_training", return_value=nullcontext(active)),
                      patch.object(imitate, "update_pbar"), patch.object(train, "_save_checkpoint") as save,
                      patch.object(train, "_rng_state", return_value={})):
                    train._train(monitor, {}, None, None, 0, training_mode=mode, config=config,
                                 train_dataloader=loader, train_config={"num_epochs": 1},
                                 policy=None, optimizer=SimpleNamespace(state_dict=dict),
                                 lr_scheduler=None, success_dataloader=None)
                    self.assertEqual(save.call_args.args[1], 121)
                    self.assertEqual(save.call_args.args[2]["step"], 85322)
                    self.assertEqual(save.call_args.args[2]["config"], {})
                self.assertIs(imitate.detach_dict, detach)
                self.assertEqual(json.loads((root / "training-runtime.json").read_text())["training_mode"], mode)
                with (root / "train-metrics.csv").open() as f:
                    row, = csv.DictReader(f)
                self.assertEqual([float(row[k]) for k in ("total_loss", "reconstruction_l1", "kl_divergence")],
                                 [2.75, 1.5, 0.125])
