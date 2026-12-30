"""One isolated ACT training worker. Never invoked by the default IL command."""

from datetime import datetime
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import sys
from time import monotonic
from unittest.mock import patch

import numpy as np

from .series_snapshot import read, write


def labels_for_train(path, snapshot, config):
    """Index the full labels by original episode, then remap to dense train indices."""
    import h5py

    episodes = read(snapshot / "source_manifest.json")["episodes"]
    with np.load(path, allow_pickle=False) as f:
        labels = dict(f)
    chunks, ages = [], []
    contexts = []
    grasp = None
    if config.get("grasp_refinement"):
        from .grasp_labels import FORMAT, WIDTH
        path = Path(config["queue"]) / "grasp-labels.npz"
        if (config["grasp_labels_format"] != FORMAT or not config.get("path_reference")
                or config.get("pose_residual") or not config.get("task_context")
                or sha256(path.read_bytes()).hexdigest() != config["grasp_labels_sha256"]):
            raise ValueError("Invalid v9 supervision or incompatible path configuration")
        with np.load(path, allow_pickle=False) as archive:
            grasp = archive["labels"]
            if (grasp.shape != (len(labels["frame"]), WIDTH) or grasp.dtype != np.float32
                    or not np.isfinite(grasp).all() or not np.isin(grasp[:, 6:-6], [0., 1.]).all()
                    or any(not np.array_equal(archive[k], labels[k]) for k in ("episode", "frame"))):
                raise ValueError("V9 supervision misaligned with frozen labels")
    if config.get("path_reference"):
        route_file = Path(config["queue"]) / "route-inputs.npy"
        if sha256(route_file.read_bytes()).hexdigest() != config["reference_sha256"][route_file.name]:
            raise ValueError("Changed v8 route assignments")
        routes = np.load(route_file, allow_pickle=False)
    if config.get("task_context"):
        from .task_history import episode_history
        from .task_labels import STAGES
        task_file = Path(config["queue"]) / "task-labels.npz"
        if sha256(task_file.read_bytes()).hexdigest() != config["task_labels_sha256"]:
            raise ValueError("v7 labels changed")
        with np.load(task_file, allow_pickle=False) as source:
            task = dict(source)
        if (not np.array_equal(task["episode"], labels["episode"])
                or not np.array_equal(task["frame"], labels["frame"])
                or not np.array_equal(task["done"], task["stage"] == len(STAGES)-1)
                or not np.isin(task["stage"], np.arange(len(STAGES))).all()):
            raise ValueError("v7 task labels misaligned")
        supervision = np.column_stack([task[key] for key in
                                       ("stage", "progress", "weight", "progress_weight", "done")])
        if not ((supervision[:, 1:] >= 0) & (supervision[:, 1:] <= 1)).all():
            raise ValueError("v7 supervision outside unit interval")
    start = 0
    for ep, entry in enumerate(episodes):
        length = entry["frames"]
        sl = slice(start, start + length)
        if (not np.all(labels["episode"][sl] == ep)
                or not np.array_equal(labels["frame"][sl], np.arange(length))):
            raise ValueError(f"Label order mismatch in episode {ep}")
        with h5py.File(snapshot / "processed" / f"{ep}.h5") as file:
            commands = file["action.gripper_command"][:, 0]
            close = np.flatnonzero(commands == 0)[0]
            if config.get("task_context") and ep in config["episodes"]["train"]:
                history = episode_history(file).reshape(length, -1)
                if config.get("path_reference"):
                    route, aligned = routes[ep]
                    if (route == len(contexts) or not -1 <= route < config["train_episode_count"]
                            or aligned not in (0, 1)):
                        raise ValueError(f"Invalid or self-referential v8 route on {ep}")
                    history = np.column_stack((history, np.broadcast_to(routes[ep], (length, 2))))
                    if config.get("pose_residual"):
                        rotation = file["observation.end_orientation"][:].reshape(length, 9)
                        if not np.isfinite(rotation).all():
                            raise ValueError("Nonfinite TCP observation orientation")
                        history = np.column_stack((history, rotation))
                columns = [history, supervision[sl]]
                if grasp is not None:
                    columns.append(grasp[sl])
                contexts.append(np.column_stack(columns).astype(np.float32))
            if config.get("gripper_clock") and ep in config["episodes"]["train"]:
                from .gripper_features import episode_clock
                ages.append(episode_clock(snapshot, ep, commands))
        for key in ("uv", "delta"):
            weight = labels[key + "_weight"][sl]
            if (not np.array_equal(weight > 0, labels[key + "_valid"][sl])
                    or weight[close + 1:].any() or weight.min() < 0 or weight.max() > 1):
                raise ValueError(f"Invalid supervision mask at {ep}, {key}")
        if ep in config["episodes"]["train"]:
            chunks.append(np.column_stack([labels[k][sl] for k in ("uv", "delta", "uv_weight", "delta_weight")]))
        start += length
    table = np.concatenate(chunks).astype(np.float32)
    paired = table[:, 5] > 0
    hand = table[paired, :2] - table[paired, 2:4]
    if (start != len(labels["frame"]) or table.shape != (config["frames"], 6)
            or not np.isfinite(table).all() or not paired.any()
            or (table[:, 5] > table[:, 4]).any() or (table[:, :2] < 0).any()
            or (table[:, :2] > 1).any() or (hand < -1e-6).any() or (hand > 1.000001).any()):
        raise ValueError("Invalid cam2 training coordinates")
    if contexts:
        return np.column_stack((table, np.concatenate(contexts)))
    if ages:
        return np.column_stack((table, np.concatenate(ages)))
    return table


def random_policy(make, policy_config, policy_class, stats):
    """Pinned ACT ignores pretrained_backbone_weights and hardcodes ImageNet."""
    import torchvision.models as models

    if policy_config.pretrained_backbone_weights is not None or policy_config.vision_backbone != "resnet18":
        raise ValueError("Expected a random ResNet18")
    constructor = models.resnet18
    calls = []

    def scratch(*, weights, **kw):
        calls.append(str(weights))
        return constructor(weights=None, **kw)

    with patch.object(models, "resnet18", scratch):
        policy = make(policy_config, policy_class, stats)
    if len(calls) != 1 or policy.expected_image_keys != ["observation.images.rgb.cam1", "observation.images.rgb.cam2"]:
        raise RuntimeError("Unexpected RGB backbone or camera order")
    return policy


def initial_hashes(policy):
    # Hash only trainable parameters. Per-split frozen normalization differs.
    digest = {"act": sha256(), "rgb": sha256()}
    for key, tensor in policy.named_parameters():
        if tensor.requires_grad:
            h = digest["rgb" if "img_backbone" in key else "act"]
            h.update(key.encode())
            h.update(tensor.detach().cpu().contiguous().numpy().tobytes())
    if any(h.digest() == sha256().digest() for h in digest.values()):
        raise RuntimeError("Empty parameter group")
    return {k: h.hexdigest() for k, h in digest.items()}


def train_one(run):
    import imitate
    import torch
    from . import train
    from .guided_experiment import guided_loop, guided_optimizer

    config = read(run / "run.json")
    snapshot = Path(config["snapshot"])
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA device unavailable")
    if (run / "checkpoints").exists():
        raise FileExistsError("Refusing to overwrite an existing checkpoint directory")
    if config["episodes"] != read(snapshot / "split.json"):
        raise ValueError("Changed train/validation split")
    guided = config["guided"]
    targets = None
    if guided:
        path = run / "labels/labels.npz"
        if train._sha256(path) != config["labels_sha256"]:
            raise ValueError("Labels changed")
        targets = labels_for_train(path, snapshot, config)
    original_base, load_data = imitate.BaseConfig, imitate.load_data
    make_policy, make_optimizer = imitate.make_policy, imitate.make_optimizer
    train_bc, detach = imitate.train_bc, imitate.detach_dict
    original_training_config = train._training_config
    step = 0
    started = monotonic()

    def base_config(**options):
        base = original_base(**options)
        if base.pretrained_ckpt_dir is not None or base.seed != config["seed"] or base.dagger_mode:
            raise ValueError("Expected fresh ACT, seed 0")
        base.dataset_dir = str(snapshot / "train")
        base.model_name = config["model_id"]
        base.ckpt_dir = str(run / "checkpoints")
        return base

    def ordered_data(**kwargs):
        kwargs["camera_names"] = ["cam1", "cam2"]
        result = load_data(**kwargs)
        loader = result[0]
        if (len(loader.dataset) != config["frames"] or len(loader) != config["steps_per_epoch"]
                or loader.batch_size != 128 or loader.generator.initial_seed() != config["seed"]):
            raise ValueError("Unexpected ACT train loader or step count")
        return result

    def initialize(policy_config, policy_class, stats):
        if (policy_config.dropout != .1 or policy_config.chunk_size != 20 or policy_config.kl_weight != 10
                or policy_config.temporal_ensemble_momentum is not None):
            raise ValueError("Unexpected ACT training settings")
        policy = random_policy(make_policy, policy_config, policy_class, stats)
        hashes = initial_hashes(policy)
        if hashes != config["initial_sha256"]:
            raise ValueError("ACT/RGB initialization differs from the random seed reference")
        stats_hash = train._sha256(run / "checkpoints/dataset_stats.pkl")
        init = dict(trainable_sha256=hashes, seed=config["seed"], rgb_weights=None, parent=None,
                    dataset_stats_sha256=stats_hash, train_frames=config["frames"])
        if config["paired_with"]:
            previous = Path(config["paired_with"]) / "initialization.json"
            if (config.get("alignment_sha256") or previous.exists()) and read(previous) != init:
                raise ValueError("Paired ACT inputs or initialization differ")
        write(run / "initialization.json", init)
        print(f"Random ACT + ResNet18 verified {hashes}", flush=True)
        return policy

    def build(train_config, policy_class, policy):
        if train_config["lr"] != 1e-5 or train_config["lr_backbone"] != 1e-5:
            raise ValueError("Unexpected optimizer rates")
        if guided:
            optimizer, scheduler = guided_optimizer(make_optimizer, config, train_config, policy_class, policy)
        else:
            optimizer, scheduler = make_optimizer(train_config, policy_class, policy)
        if any(group["lr"] != 1e-5 for group in optimizer.param_groups):
            raise ValueError("Nonuniform learning rates")

        def completed(*_):
            nonlocal step
            step += 1

        optimizer.register_step_post_hook(completed)
        return optimizer, scheduler

    def track(values):
        result = detach(values)
        if step in (1, 10, 25) or step % 100 == 0 or step % config["steps_per_epoch"] == 0:
            loss = float(result["loss"])
            if not isfinite(loss):
                raise FloatingPointError(f"Nonfinite training loss at step {step}")
            item = dict(pid=os.getpid(), step=step, loss=loss, elapsed_s=monotonic() - started,
                        recorded_at=datetime.now().astimezone().isoformat())
            write(run / "step.json", item)
            if step % config["steps_per_epoch"] == 0:
                item["epoch"] = step // config["steps_per_epoch"]
                with (run / "epoch-timing.jsonl").open("a") as timing:
                    print(json.dumps(item), file=timing)
            if step in (1, 10):
                print(f"Optimizer step {step} loss={loss:.7g}", flush=True)
            if step == 10:
                write(run / "started.json", item)
        return result

    def loop(**kwargs):
        if guided:
            return guided_loop(train_bc, config, targets, None, **kwargs)
        return train_bc(**kwargs)

    def fingerprint(cfg):
        result = original_training_config(cfg)
        result["series"] = {k: config.get(k) for k in (
            "model_id", "split_sha256", "guided", "labels_sha256", "guidance_format",
            "handle_weight", "relative_weight", "confidence_weight", "head_lr", "initial_sha256")}
        if config.get("alignment_sha256"):
            result["series"].update({k: config[k] for k in
                                     ("alignment_sha256", "gripper_clock", "transition_focus", "transition_weight")})
        if config.get("task_context"):
            result["series"].update({k: config[k] for k in
                                     ("task_context", "task_labels_sha256", "task_loss", "history_lags")})
        if config.get("path_reference"):
            result["series"].update({k: config[k] for k in
                                     ("path_reference", "reference_sha256", "reference_training")})
        if config.get("pose_residual"):
            result["series"].update({k: config[k] for k in ("pose_residual", "residual_settings")})
        if config.get("grasp_refinement"):
            result["series"].update({k: config[k] for k in
                                     ("grasp_refinement", "grasp_settings", "grasp_labels_format",
                                      "grasp_labels_sha256", "grasp_report_sha256")})
        return result

    argv = ["series_train", "--config-path", str(Path(config["queue"]) / "config"), "--config-name", "config",
            "--training-mode", "optimized", "--checkpoint-every", "10", f"hydra.run.dir={run / 'hydra'}"]
    with (patch.object(sys, "argv", argv), patch.object(imitate, "BaseConfig", base_config),
          patch.object(imitate, "load_data", ordered_data), patch.object(imitate, "make_policy", initialize),
          patch.object(imitate, "make_optimizer", build), patch.object(imitate, "train_bc", loop),
          patch.object(imitate, "detach_dict", track), patch.object(train, "_training_config", fingerprint)):
        train.main()
    if step != config["planned_optimizer_steps"]:
        raise RuntimeError(f"Unexpected number of completed updates: {step}")


if __name__ == "__main__":
    train_one(Path(sys.argv[1]).resolve(strict=True))
