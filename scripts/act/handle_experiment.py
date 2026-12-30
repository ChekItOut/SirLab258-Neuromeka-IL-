"""Optional handle supervision for two IL-version1 experiments. Preview by default.

Only this entry point installs the additional dataset, loss and checkpoint hooks.
It reuses scripts.act.train, including the existing optimized training runtime.
"""

import argparse
import csv
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import mkdtemp
from unittest.mock import patch

import h5py
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "tmp/act/runs"
DATASET_ID = "d8972519492c"
SOURCE = RUNS / "left-center-60datasets-d8972519492c-kTX4lgt9"
PARENT = SOURCE / "train/weights/capstone_act_rgb/left-center-60datasets/epoch-120"
DATA = SOURCE / "train/processed_data/capstone_act_rgb"
CAMERA = "observation.images.rgb.cam2"
TARGET = "_handle_targets"
PRESETS = {
    "A": dict(epochs=30, lr=3e-6, checkpoint_every=5, start_epoch=120),
    "B": dict(epochs=120, lr=1e-5, checkpoint_every=10, start_epoch=0),
}
COMBINED_MODELS = {"A": "left-center-60datasets-v3", "B": "left-center-60datasets-v4"}


def plan(variant, mode):
    source = json.loads((SOURCE / "run.json").read_text())
    if (source["dataset_id"] != DATASET_ID or source["episodes"]["train"] != list(range(60))
            or source["frames"] != 91079 or source["batch_size"] != 128 or source["steps_per_epoch"] != 711):
        raise ValueError("Expected the original 60-episode training snapshot")
    options = PRESETS[variant]
    model_id = COMBINED_MODELS[variant] if mode == "both" else f"il-60-{mode}-{variant.lower()}"
    return dict(model_id=model_id, dataset_id=DATASET_ID,
                source_run=str(SOURCE), parent_checkpoint=str(PARENT) if variant == "A" else None,
                variant=variant, mode=mode, **options, lr_backbone=options["lr"],
                batch_size=128, frames=91079, steps_per_epoch=711, updates=711 * options["epochs"],
                head_lr=1e-4 if mode != "off" else None,
                handle_weight=0.002 if mode in ("handle", "both") else 0.0,
                relative_weight=0.002 if mode in ("relative", "both") else 0.0)


def read_labels(path, mode):
    """Validate all row identities against the staged loader before any updates."""
    with np.load(path, allow_pickle=False) as arrays:
        ep, frame = arrays["episode"], arrays["frame"]
        uv, delta = arrays["uv"], arrays["delta"]
        a, b = arrays["uv_valid"], arrays["delta_valid"]
    if (any(x.shape != (91079,) for x in (ep, frame, a, b))
            or any(x.shape != (91079, 2) for x in (uv, delta))
            or a.dtype != bool or b.dtype != bool):
        raise ValueError("Expected full-length labels and boolean masks")
    if (not np.isfinite(uv).all() or not np.isfinite(delta).all()
            or (uv < 0).any() or (uv > 1).any() or (np.abs(delta) > 1).any()
            or (b & ~a).any() or ((uv[b] - delta[b]) < -1e-6).any()
            or ((uv[b] - delta[b]) > 1.000001).any()):
        raise ValueError("Invalid normalized cam2 targets or visibility masks")
    offset = 0
    totals = []
    for i in range(60):
        with h5py.File(DATA / f"{i}.h5", "r") as h:
            command = h["action.gripper_command"][:, 0]
            close = int(np.flatnonzero(command == 0)[0])
        rows = slice(offset, offset + len(command))
        if not (np.all(ep[rows] == i) and np.array_equal(frame[rows], np.arange(len(command)))):
            raise ValueError(f"Frame alignment mismatch in episode {i}")
        if a[rows][close + 1:].any() or b[rows][close + 1:].any():
            raise ValueError(f"Unexpected post-close target in episode {i}")
        totals.append([int(a[rows].sum()), int(b[rows].sum())])
        offset += len(command)
    if offset != len(ep):
        raise ValueError("Label length differs from the staged data")
    for mask, key in ((a, "handle"), (b, "relative")):
        if mode in (key, "both") and not mask.any():
            raise ValueError(f"No valid {key} targets")
    return np.column_stack((uv, delta, a, b)).astype(np.float32), totals


def auxiliary_loop(original, settings, targets, resume_aux, **kwargs):
    """Called only after train._train has installed the requested runtime."""
    import imitate
    import torch
    from . import train
    from .handle_heads import HandleHeads

    policy, optimizer = kwargs["policy"], kwargs["optimizer"]
    loader = kwargs["train_dataloader"]
    dataset = loader.dataset
    if len(dataset) != len(targets) or len(loader) != settings["steps_per_epoch"]:
        raise ValueError("Unexpected ACT data length")
    if list(dataset.episode_ids) != list(range(60)):
        raise ValueError("Expected ordered staged IDs 0 through 59")
    batch_reader = getattr(dataset, "__getitems__", None)
    table = torch.from_numpy(targets)

    def with_targets(indices):
        samples = batch_reader(indices) if batch_reader else [dataset[i] for i in indices]
        for sample, index in zip(samples, indices, strict=True):
            sample[TARGET] = table[index]
        return samples

    projection = policy.model.encoder_img_feat_input_proj
    device = next(policy.parameters()).device
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(0)
        heads = HandleHeads(projection.out_channels, settings["mode"]).to(device)
    head_optimizer = torch.optim.AdamW(heads.parameters(), lr=settings["head_lr"],
                                       weight_decay=kwargs["train_config"]["weight_decay"])
    if resume_aux:
        heads.load_state_dict(resume_aux["heads"])
        head_optimizer.load_state_dict(resume_aux["optimizer"])

    # Record completed updates without forcing a host synchronization at every step.
    completed = 0
    run_dir = Path(kwargs["config"].ckpt_dir).parent

    def after_step(*_):
        nonlocal completed
        head_optimizer.step()
        completed += 1
        if completed in (1, 25) or completed % 100 == 0 or completed % len(loader) == 0:
            act, handle, relative, seen, paired = metrics[-1].cpu().tolist()
            gradient_norm = float(heads.projection.weight.grad.norm())
            if not np.isfinite([act, handle, relative, gradient_norm]).all():
                raise FloatingPointError(f"Nonfinite values at update {completed}")
            snapshot = dict(segment_step=completed, recorded_at=datetime.now().astimezone().isoformat(),
                            act_loss=act, handle_loss=handle, relative_loss=relative,
                            handle_count=int(seen), relative_count=int(paired),
                            head_grad_norm=gradient_norm,
                            head_step=int(head_optimizer.state[heads.projection.weight]["step"]))
            pending = run_dir / "progress.json.tmp"
            pending.write_text(json.dumps(snapshot) + "\n")
            pending.replace(run_dir / "progress.json")
            if completed in (1, 25):
                print(f"ACT and auxiliary optimizers completed update {completed}: {snapshot}", flush=True)
        head_optimizer.zero_grad(set_to_none=True)

    # Capture only the projected image tensor, before the target-conditioned
    # latent is mixed into the encoder. No second CNN pass or inference inputs.
    camera_index = policy.expected_image_keys.index(CAMERA)
    features, metrics = [], []
    forward, progress, save = imitate.forward_pass, imitate.update_pbar, train._save_checkpoint

    def capture(_module, _args, result):
        features.append(result)

    def with_loss(data, policy):
        features.clear()
        labels = data[TARGET].to(device, non_blocking=True)
        values, prediction = forward(data, policy)
        if len(features) != len(policy.expected_image_keys):
            raise RuntimeError("Camera projection count changed")
        losses = heads(features[camera_index], labels)
        features.clear()
        base = values["loss"]
        handle = losses.get("handle_loss", base.new_zeros(()))
        relative = losses.get("relative_loss", base.new_zeros(()))
        values["loss"] = base + settings["handle_weight"] * handle + settings["relative_weight"] * relative
        metrics.append(torch.stack((base.detach(), handle.detach(), relative.detach(),
                                    labels[:, 4].sum(), labels[:, 5].sum())))
        return values, prediction

    def checkpoint(directory, epoch, state, policy):
        # Only the new experiment bundle carries this extra training state.
        state["handle_auxiliary"] = dict(heads=heads.state_dict(),
                                         optimizer=head_optimizer.state_dict())
        save(directory, epoch, state, policy)

    def log_epoch(pbar, values):
        if len(metrics) != len(loader):
            raise RuntimeError("Incomplete auxiliary epoch")
        rows = torch.stack(metrics).cpu().numpy()
        if not np.isfinite(rows).all():
            raise FloatingPointError("Nonfinite losses in handle experiment")
        writer.writerow([values["epoch"] + 1, *rows[:, :3].mean(axis=0, dtype=np.float64),
                         *rows[:, 3:].sum(axis=0, dtype=np.float64)])
        metrics.clear()
        progress(pbar, values)

    output = Path(kwargs["config"].ckpt_dir) / "handle-metrics.csv"
    with (output.open("x", newline="", buffering=1) as stream,
          patch.object(dataset, "__getitems__", with_targets, create=True),
          projection.register_forward_hook(capture),
          optimizer.register_step_post_hook(after_step),
          patch.object(imitate, "forward_pass", with_loss),
          patch.object(imitate, "update_pbar", log_epoch),
          patch.object(train, "_save_checkpoint", checkpoint)):
        writer = csv.writer(stream)
        writer.writerow(["segment_epoch", "act_loss", "handle_loss", "relative_loss",
                         "handle_count", "relative_count"])
        return original(**kwargs)


def _resume_preset(settings, saved):
    # The original v3/v4 checkpoints store the old ID in both copies of the preset.
    if saved == settings:
        return settings
    if settings["mode"] == "both":
        legacy = dict(settings, model_id=f"il-60-both-{settings['variant'].lower()}")
        if saved == legacy:
            return legacy
    raise ValueError("Resume must match the exact A/B preset, auxiliary mode and label hash")


def execute(settings, targets, counts, resume):
    """Enter the standard trainer only for an explicit --execute invocation."""
    import imitate
    import torch
    from . import train

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is required for ACT")
    if Path(imitate.__file__).resolve() != (SOURCE / "train/imitate.py").resolve():
        raise ValueError("Use the pinned 60-episode training workspace on PYTHONPATH")
    parent_state = torch.load(PARENT / train.STATE_FILE, map_location="cpu", mmap=True, weights_only=True)
    if (train._dataset_files(DATA) != parent_state["data_files"]
            or parent_state["step"] != 85320 or len(parent_state["data_files"]) != 60):
        raise ValueError("The original 60-episode data snapshot changed")
    if settings["variant"] == "A" and train._sha256(PARENT / train.WEIGHTS_FILE) != parent_state["weights_sha256"]:
        raise ValueError("The fine-tuning parent checkpoint changed")

    enabled = settings["mode"] != "off"
    remaining = settings["epochs"]
    saved_aux = None
    input_preset = settings
    if resume:
        previous = torch.load(resume / train.STATE_FILE, map_location="cpu", mmap=True, weights_only=True)
        saved_aux = previous.get("handle_auxiliary")
        input_preset = _resume_preset(settings, previous.get("handle_experiment"))
        if bool(saved_aux) != enabled:
            raise ValueError("Saved auxiliary state does not match the requested mode")
        remaining -= previous["epoch"] - settings["start_epoch"]
        if not 0 < remaining < settings["epochs"]:
            raise ValueError("Expected an intermediate epoch of this experiment")

    output = Path(mkdtemp(dir=RUNS, prefix=f"{settings['model_id']}-{DATASET_ID}-"))
    record = dict(**settings, started_at=datetime.now().astimezone().isoformat(),
                  command_argv=sys.argv, labels_per_episode=counts, remaining_epochs=remaining,
                  resumed_from=str(resume) if resume else None, camera_names=parent_state["camera_names"],
                  parent_weights_sha256=parent_state["weights_sha256"] if settings["variant"] == "A" else None)
    (output / "run.json").write_text(json.dumps(record, indent=2) + "\n")
    print(f"Experiment output: {output}", flush=True)
    base_config, load_data, train_bc = imitate.BaseConfig, imitate.load_data, imitate.train_bc
    ordinary_save, ordinary_settings = train._save_checkpoint, train._training_config

    def resume_settings(config):
        # Prevent a plain --resume from silently dropping the auxiliary state.
        # The deployment config and policy state_dict remain ordinary ACT.
        options = ordinary_settings(config)
        if enabled:
            options["handle_experiment"] = input_preset
        return options

    def isolated_config(**opts):
        base = base_config(**opts)
        base.dataset_dir = str(DATA)
        base.ckpt_dir = str(output / "checkpoints")
        base.model_name = settings["model_id"]
        return base

    def ordered_data(**kw):
        kw["camera_names"] = list(parent_state["camera_names"])
        return load_data(**kw)

    def experiment_loop(**kw):
        if not enabled:
            return train_bc(**kw)
        return auxiliary_loop(train_bc, settings, targets, saved_aux, **kw)

    def save_experiment(directory, epoch, state, policy):
        state["handle_experiment"] = settings
        if enabled and input_preset != settings:
            state["config"] = dict(state["config"], handle_experiment=settings)
        ordinary_save(directory, epoch, state, policy)

    # Hydra sees an imported trainer here. Use the absolute primary configuration
    # path so it does not try to load scripts.act as a config package.
    argv = ["handle_experiment", "--config-path", str(PARENT), "--config-name", "config",
            "--training-mode", "optimized", "--checkpoint-every", str(settings["checkpoint_every"]),
            f"train.num_epochs={remaining}", f"train.lr={settings['lr']}",
            f"train.lr_backbone={settings['lr_backbone']}", f"hydra.run.dir={output / 'hydra'}"]
    if resume:
        argv.extend(["--resume", str(resume)])
    elif settings["parent_checkpoint"]:
        argv.append(f"+base.pretrained_ckpt_dir={PARENT}")
    try:
        with (patch.object(sys, "argv", argv), patch.object(imitate, "BaseConfig", isolated_config),
              patch.object(imitate, "train_bc", experiment_loop),
              patch.object(imitate, "load_data", ordered_data),
              patch.object(train, "_training_config", resume_settings),
              patch.object(train, "_save_checkpoint", save_experiment)):
            train.main()
        epoch = settings["start_epoch"] + settings["epochs"]
        result = output / "checkpoints" / f"epoch-{epoch}" / "checkpoint.json"
        if json.loads(result.read_text())["cumulative_optimizer_step"] != 711 * epoch:
            raise RuntimeError("Final optimizer step count differs from the A/B plan")
    except BaseException:
        (output / "exit-code").write_text("1\n")
        raise
    (output / "exit-code").write_text("0\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=PRESETS)
    parser.add_argument("--aux", choices=("off", "handle", "relative", "both"), default="off")
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--execute", action="store_true", help="Start training. The default only prints the plan.")
    args = parser.parse_args()
    settings = plan(args.variant, args.aux)
    targets = counts = None
    if args.labels:
        if args.aux == "off":
            parser.error("Omit --labels for the control mode")
        targets, counts = read_labels(args.labels, args.aux)
        settings["labels_sha256"] = sha256(args.labels.read_bytes()).hexdigest()
        print("Valid handle, relative rows:", np.sum(counts, axis=0).tolist())
    print(json.dumps(settings, indent=2), flush=True)
    if not args.execute:
        print("Preview only. No model or optimizer created.")
        return
    if args.aux != "off" and targets is None:
        parser.error("Specify reviewed --labels for auxiliary supervision")
    execute(settings, targets, counts, args.resume.resolve(strict=True) if args.resume else None)


if __name__ == "__main__":
    main()
