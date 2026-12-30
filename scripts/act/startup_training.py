"""Run separate sampling and startup-loss ACT continuation experiments."""

import argparse
from contextlib import nullcontext
import csv
from datetime import datetime
from functools import partial
import json
import os
from pathlib import Path
import pickle
import sys
from unittest.mock import patch

import hydra
import torch
from torch.utils.data import DataLoader, Sampler

import imitate
from nrmk_il.dataset import imitation_dataset

from . import startup_loss, train

EPOCHS = 10
FIRST_FRAMES = 10
REPEATS = 5
MODEL_ALIASES = {"A": "v4-a", "B": "v4-b"}
LOSS_MODELS = ("v5-a", "v5-b")


class StartupSampler(Sampler):
    """Take five copies of each startup index and fill the remaining slots without replacement."""

    def __init__(self, loader):
        self.startup = torch.tensor([int(start) + tick for start in loader.dataset.start_indices
                                     for tick in range(FIRST_FRAMES)])
        other = torch.ones(len(loader.dataset), dtype=torch.bool)
        other[self.startup] = False
        self.other = torch.where(other)[0]
        self.samples = len(loader) * loader.batch_size
        self.generator = loader.generator

    def __len__(self):
        return self.samples

    def __iter__(self):
        startup = self.startup.repeat(REPEATS)
        remaining = self.samples - len(startup)
        other = self.other[torch.randperm(len(self.other), generator=self.generator)[:remaining]]
        epoch = torch.cat((startup, other))
        yield from epoch[torch.randperm(len(epoch), generator=self.generator)].tolist()


def load_experiment_data(mode, frozen_stats, *args, **kwargs):
    with patch.object(imitation_dataset, "get_norm_stats", return_value=frozen_stats):
        loader, success, stats = imitation_dataset.load_data(*args, **kwargs)
    if mode == "B":
        loader = DataLoader(loader.dataset, batch_size=loader.batch_size, sampler=StartupSampler(loader),
                            num_workers=loader.num_workers, pin_memory=loader.pin_memory,
                            drop_last=loader.drop_last, prefetch_factor=loader.prefetch_factor,
                            generator=loader.generator)
    return loader, success, stats


def check_sampling(source, stats, output):
    from omegaconf import OmegaConf

    cfg = OmegaConf.load(source / "checkpoints/epoch-250/config.yaml")
    base = imitate.BaseConfig(**cfg.base)
    base.dataset_dir = str(source / "train/processed_data/capstone_act_rgb")
    report = {}
    for mode in ("A", "B"):
        loader, _, _ = load_experiment_data(mode, stats, base, cfg.train, ["cam1", "cam2"], (224, 224),
                                             cfg.policy.chunk_size)
        startup = {int(start) + tick for start in loader.dataset.start_indices for tick in range(FIRST_FRAMES)}
        # Match DataLoader's initial worker seed draw without starting workers or reading RGB batches.
        torch.empty((), dtype=torch.int64).random_(generator=loader.generator)
        counts = dict.fromkeys(startup, 0)
        other = []
        steps = 0
        for batch in loader.batch_sampler:
            steps += 1
            for index in batch:
                if index in counts:
                    counts[index] += 1
                else:
                    other.append(index)
        assert len(loader.dataset) == 20887 and len(startup) == 140
        assert steps == 163 and len(other) == len(set(other))
        assert min(counts.values()) >= 0 and max(counts.values()) <= (1 if mode == "A" else REPEATS)
        if mode == "B":
            assert min(counts.values()) == REPEATS
        n = steps * loader.batch_size
        report[mode] = dict(eligible_indices=len(loader.dataset), epoch_samples=n, startup_samples=sum(counts.values()),
                            startup_share=sum(counts.values()) / n, repeats_per_index=sorted(set(counts.values())),
                            steps_per_epoch=steps, epochs=EPOCHS, continuation_steps=steps * EPOCHS)
    save_record(output, report)


def save_record(path, report):
    with path.open("x") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    train.add_training_mode(parser)
    parser.add_argument("mode", choices=(*MODEL_ALIASES, *MODEL_ALIASES.values(), *LOSS_MODELS, "check"))
    parser.add_argument("v3_run", type=Path)
    parser.add_argument("output", type=Path, help="New run directory, or a new JSON file for check")
    parser.add_argument("--parent-checkpoint", type=Path, help="v4-a epoch-260 checkpoint for v5 models")
    args = parser.parse_args()
    mode = {alias: variant for variant, alias in MODEL_ALIASES.items()}.get(args.mode, args.mode)
    output = args.output.resolve()
    source = args.v3_run.resolve(strict=True)
    loss_experiment = mode in LOSS_MODELS
    use_loss = mode == "v5-b"
    if loss_experiment != (args.parent_checkpoint is not None):
        parser.error("Pass --parent-checkpoint for either v5 model only")
    source_checkpoint = (args.parent_checkpoint.resolve(strict=True) if loss_experiment else
                         source / "checkpoints/epoch-250")
    ckpt_meta = json.loads((source_checkpoint / "checkpoint.json").read_text())
    source_run = json.loads((source / "run.json").read_text())
    processed = source / "train/processed_data/capstone_act_rgb"
    with (source / "splits.tsv").open() as stream:
        splits = list(csv.DictReader(stream, delimiter="\t"))
    training_ids = [int(row["source_episode"]) for row in splits if row["split"] == "capstone_act_rgb"]
    validation_ids = [int(row["source_episode"]) for row in splits if row["split"] == "capstone_act_rgb_validation"]
    staged = {f'{row["staged_episode"]}.h5' for row in splits if row["split"] == "capstone_act_rgb"}
    if (training_ids != [*range(13), 14] or validation_ids != [13]
            or {file.name for file in processed.glob("*.h5")} != staged
            or source_run["dataset_id"] != "95842424b6c1"):
        parser.error("Expected the original v3 train/validation split")
    if loss_experiment:
        parent_run = json.loads(Path(ckpt_meta["run_record"]).read_text())
        if (ckpt_meta["model_alias"] != "v4-a" or ckpt_meta["cumulative_epoch"] != 260
                or parent_run["sampling"] != "official_shuffle" or parent_run["dataset_id"] != source_run["dataset_id"]
                or parent_run["episodes"] != source_run["episodes"]):
            parser.error("Expected v4-a epoch 260 with official sampling and the original split")
    elif ckpt_meta["cumulative_epoch"] != 250:
        parser.error("Expected the recorded v3 epoch-250 checkpoint")
    stats_file = source_checkpoint / "dataset_stats.pkl"
    with stats_file.open("rb") as stream:
        frozen_stats = {key: {name: torch.as_tensor(value) for name, value in entry.items()}
                        for key, entry in pickle.load(stream).items()}
    if mode == "check":
        check_sampling(source, frozen_stats, output)
        return
    if not torch.cuda.is_available():
        parser.error("Training requires CUDA in .venv_act")
    model_alias = mode if loss_experiment else MODEL_ALIASES[mode]
    final_epoch = ckpt_meta["cumulative_epoch"] + EPOCHS
    output.mkdir(exist_ok=False)
    command = [sys.executable, "-B", "-m", "scripts.act.startup_training", *sys.argv[1:]]
    sys.argv[1:] = [f"train.num_epochs={EPOCHS}", f"base.pretrained_ckpt_dir={source_checkpoint}",
                    f"hydra.run.dir={output / 'hydra'}"]

    @hydra.main(version_base=None, config_path=str(source_checkpoint), config_name="config")
    def run(config):
        original_base = imitate.BaseConfig

        def isolated_base(**kwargs):
            base = original_base(**kwargs)
            base.dataset_dir = str(processed)
            base.ckpt_dir = str(output / "checkpoints")
            Path(base.ckpt_dir).mkdir()
            return base

        def load_data(*pos, **kw):
            loader, success, stats = load_experiment_data(mode, frozen_stats, *pos, **kw)
            if len(loader) != 163 or len(loader.dataset) != 20887:
                raise ValueError("The processed train split or batch count changed")
            if use_loss:
                loader = startup_loss.with_episode_time(loader)
            return loader, success, stats

        original_train = imitate.train_bc

        def record_and_train(**kwargs):
            if kwargs["optimizer"].state:
                raise ValueError("Expected a newly initialized AdamW")
            settings = train._training_config(config)
            settings["startup_sampler_mode"] = "A" if loss_experiment else mode
            loss_config = None
            if use_loss:
                xyz = startup_loss.XYZ
                if (config.policy.control_mode != "task_space" or next(iter(config.policy.output_shapes)) != xyz
                        or list(config.policy.output_shapes[xyz]) != [3]
                        or config.policy.output_normalization_modes[xyz] != "mean_std"):
                    raise ValueError("Startup loss requires the existing normalized absolute TCP XYZ action")
                loss_config = dict(ticks=startup_loss.STARTUP_TICKS, weight=startup_loss.STARTUP_WEIGHT,
                                   reduction="mean_over_valid_startup_xyz", latent="official_training_posterior")
                settings["startup_loss"] = loss_config
            checkpoint = output / f"checkpoints/epoch-{final_epoch}"
            save_record(output / "run.json", dict(
                model_alias=model_alias, mode=mode, dataset_id=source_run["dataset_id"],
                sampling="first_10_per_episode_5x" if mode == "B" else "official_shuffle",
                startup_loss=loss_config, training_mode=args.training_mode,
                command_argv=command, cwd=str(Path.cwd()), pid=os.getpid(),
                started_at=datetime.now().astimezone().isoformat(),
                split_file=str(source / "splits.tsv"),
                episodes=source_run["episodes"], official_commit=source_run["official_commit"],
                processed_data=str(processed), source_checkpoint=str(source_checkpoint),
                source_weights_sha256=train._sha256(source_checkpoint / train.WEIGHTS_FILE),
                source_stats_sha256=train._sha256(stats_file), seed=config.base.seed, lr=config.train.lr,
                lr_backbone=config.train.lr_backbone, weight_decay=config.train.weight_decay,
                optimizer="fresh AdamW", torch_version=str(torch.__version__), cuda_version=torch.version.cuda,
                chunk_size=config.policy.chunk_size, n_action_steps=config.policy.n_action_steps,
                batch_size=config.train.batch_size, steps_per_epoch=len(kwargs["train_dataloader"]),
                continuation_epochs=EPOCHS, continuation_steps=163 * EPOCHS,
                epoch_samples=163 * config.train.batch_size,
                startup_indices=14 * FIRST_FRAMES, startup_repeats=REPEATS if mode == "B" else 1,
                checkpoint=str(checkpoint), evaluation=str(output / "eval.json")))
            original_forward = imitate.forward_pass
            with (patch.object(imitate, "forward_pass", partial(startup_loss.with_startup_loss, original_forward))
                  if use_loss else nullcontext()):
                metrics = ("startup_l1", "startup_weighted", "startup_targets", "startup_active") if use_loss else ()
                result = train._train(original_train, settings, None, None, 0, extra_metrics=metrics,
                                      training_mode=args.training_mode, **kwargs)
            checkpoint_meta = checkpoint / "checkpoint.json"
            metadata = json.loads(checkpoint_meta.read_text())
            temporary = checkpoint / ".lineage.json"
            save_record(temporary, {**metadata, "model_alias": model_alias,
                                    "initialized_from": str(source_checkpoint), "run_record": str(output / "run.json")})
            temporary.replace(checkpoint_meta)
            save_record(output / "completed.json", {**metadata, "model_alias": model_alias,
                                                    "completed_at": datetime.now().astimezone().isoformat()})
            return result

        with (patch.object(imitate, "BaseConfig", isolated_base), patch.object(imitate, "load_data", load_data),
              patch.object(imitate, "train_bc", record_and_train)):
            imitate.main.__wrapped__(config)

    run()


if __name__ == "__main__":
    main()
