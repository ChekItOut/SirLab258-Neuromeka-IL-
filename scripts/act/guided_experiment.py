"""Opt-in cam2-conditioned ACT experiment on the original 60 demonstrations.

Default is a label/plan check. No policy, optimizer or run is created without
--execute. Reuse the A/B snapshot and trainer, not their loss-only heads.
"""

import argparse
import csv
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np

from . import handle_experiment as ab


LABELS = ab.ROOT / "tmp/act/handle-guided/labels-60.npz"
FORMAT = "cam2-state-residual-v1"


def plan(variant):
    settings = ab.plan(variant, "both")
    suffix = {"A": "ft", "B": "scratch"}[variant]
    settings.update(model_id=f"left-center-60datasets-guided-{suffix}", mode="guided",
                    guidance_format=FORMAT, confidence_weight=0.0001)
    return settings


def read_labels(path):
    table, totals = ab.read_labels(path, "both")
    with np.load(path, allow_pickle=False) as data:
        for column, key in enumerate(("uv_weight", "delta_weight"), 4):
            if key not in data:
                raise ValueError("Guidance requires FK-checked labels with confidence weights")
            weight = data[key]
            if (weight.shape != (len(table),) or weight.dtype != np.float32
                    or not np.isfinite(weight).all() or weight.min() < 0 or weight.max() > 1
                    or not np.array_equal(weight > 0, table[:, column].astype(bool))):
                raise ValueError(f"Invalid weights for {key}")
            table[:, column] = weight
    if (table[:, 5] > table[:, 4]).any():
        raise ValueError("Pair reliability cannot exceed handle reliability")
    return table, totals


def guided_optimizer(make_optimizer, settings, train_config, policy_class, policy):
    """The vendor loads a plain parent before this call, and resumes after it."""
    from .guided_action import install_guidance

    optimizer, scheduler = make_optimizer(train_config, policy_class, policy)
    if policy_class != "act" or scheduler is not None:
        raise ValueError("Expected the pinned ACT AdamW setup without a scheduler")
    guide = install_guidance(policy)
    optimizer.add_param_group({"params": guide.parameters(), "lr": settings["head_lr"]})
    if settings.get("task_context"):
        from .task_context import FORMAT as VERSION, LOSS, install_context
        if (settings["task_context"] != VERSION or settings["task_loss"] != LOSS
                or settings.get("gripper_clock") or settings.get("transition_focus")):
            raise ValueError("Invalid v7 experiment configuration")
        context = install_context(policy)
        optimizer.add_param_group({"params": context.parameters(), "lr": settings["head_lr"]})
        if settings.get("path_reference"):
            from .path_reference import FORMAT as PATH_FORMAT, TRAIN_MODES, install_reference
            if settings["path_reference"] != PATH_FORMAT or settings["reference_training"] != TRAIN_MODES:
                raise ValueError("Unknown path reference format")
            ref = install_reference(policy, settings["queue"])
            optimizer.add_param_group({"params": ref.parameters(), "lr": settings["head_lr"]})
            if settings.get("pose_residual"):
                from .pose_residual import FORMAT as RESIDUAL_FORMAT, SETTINGS, install_residual
                if (settings["pose_residual"] != RESIDUAL_FORMAT
                        or settings["residual_settings"] != SETTINGS):
                    raise ValueError("Incompatible v8-b settings")
                install_residual(policy, settings["queue"])
    if settings.get("grasp_refinement"):
        from .grasp_refinement import FORMAT as GRASP_FORMAT, SETTINGS, install_grasp
        if settings["grasp_refinement"] != GRASP_FORMAT or settings["grasp_settings"] != SETTINGS:
            raise ValueError("Incompatible V9 grasp settings")
        grasp = install_grasp(policy)
        optimizer.add_param_group({"params": grasp.parameters(), "lr": settings["head_lr"]})
    if settings.get("gripper_clock"):
        from .gripper_features import install_clock
        clock = install_clock(policy)
        optimizer.add_param_group({"params": clock.parameters(), "lr": settings["head_lr"]})
    return optimizer, scheduler


def guided_loop(original, settings, targets, resume_aux, **kwargs):
    """Attach weights by global sample index after the optimized mmap reader is active."""
    import imitate
    import torch
    from . import train
    from .guided_action import guidance_losses

    if resume_aux is not None and resume_aux != {"embedded": FORMAT}:
        raise ValueError("Incompatible guidance checkpoint format")
    loader = kwargs["train_dataloader"]
    dataset = loader.dataset
    policy = kwargs["policy"]
    guide = policy.model.handle_guidance
    train_count = settings.get("train_episode_count", 60)
    if (len(dataset) != len(targets) or len(loader) != settings["steps_per_epoch"]
            or list(dataset.episode_ids) != list(range(train_count)) or dataset.image_crop):
        raise ValueError("Expected uncropped, ordered ACT training split")
    table = torch.from_numpy(targets)
    clock = policy.model.gripper_clock if settings.get("gripper_clock") else None
    focus = settings.get("transition_focus", False)
    context = getattr(policy.model, "task_context", None)
    ref = getattr(policy.model, "path_reference", None)
    residual = getattr(policy.model, "pose_residual", None)
    grasp = getattr(policy.model, "grasp_refinement", None)
    if (grasp is not None) != bool(settings.get("grasp_refinement")):
        raise ValueError("Missing or unexpected V9 grasp module")
    if grasp is not None:
        from .grasp_refinement import METRICS, grasp_losses
        from .grasp_labels import WIDTH as GRASP_WIDTH
    if (residual is not None) != bool(settings.get("pose_residual")):
        raise ValueError("Inconsistent residual head")
    if (ref is not None) != bool(settings.get("path_reference")):
        raise ValueError("Unexpected or missing v8 reference module")
    if ref is not None:
        from .path_reference import training_routes
    if bool(context is not None) != bool(settings.get("task_context")):
        raise ValueError("Unexpected or missing task module")
    if context is not None:
        from .task_context import task_losses
        from .task_history import DIM, LAGS, WIDTH
    columns_expected = 6 + int(clock is not None) + (WIDTH+5 if context is not None else 0)
    if grasp is not None:
        columns_expected += GRASP_WIDTH
    if table.shape[1] != columns_expected + 2*int(ref is not None) + 9*int(residual is not None):
        raise ValueError("Invalid guided supervision or clock columns")
    if focus:
        from .gripper_features import transition_loss
        if settings["transition_weight"] <= 0:
            raise ValueError("Transition weight must be positive")
    batch_reader = dataset.__getitems__
    forward, progress, save = imitate.forward_pass, imitate.update_pbar, train._save_checkpoint
    metrics = []
    directory = Path(kwargs["config"].ckpt_dir)
    completed = 0

    def with_targets(indices):
        samples = batch_reader(indices)
        for sample, index in zip(samples, indices, strict=True):
            sample[ab.TARGET] = table[index]
        return samples

    def with_loss(data, policy):
        labels = data.pop(ab.TARGET).to(guide.grid.device, non_blocking=True)
        if grasp is not None:
            labels, teacher = labels[:, :-GRASP_WIDTH], labels[:, -GRASP_WIDTH:]
            grasp.last = None
        if clock is not None:
            clock.set_elapsed(labels[:, 6])
            labels = labels[:, :6]
        if context is not None:
            history, task = labels[:, 6:-5], labels[:, -5:]
            if ref is not None:
                ref.set_route(*training_routes(history[:, WIDTH], history[:, WIDTH+1]))
                if residual is not None:
                    residual.set_rotation(history[:, WIDTH+2:].reshape(-1, 3, 3))
                history = history[:, :WIDTH]
                ref.last = None
            context.set_history(history.reshape(-1, len(LAGS), DIM))
            labels = labels[:, :6]
            context.last = None
        guide.last = None
        values, prediction = forward(data, policy)
        if guide.last is None:
            raise RuntimeError("ACT bypassed the guidance path")
        uv, pair, confidence = guidance_losses(guide.last, labels)
        guide.last = None
        base = values["loss"]
        values["loss"] = (base + settings["handle_weight"] * uv + settings["relative_weight"] * pair
                          + settings["confidence_weight"] * confidence)
        extra = ()
        if context is not None:
            penalty, extra = task_losses(context.last, task)
            values["loss"] = values["loss"] + penalty
            if ref is not None:
                weight, aligned = ref.last
                extra = (*extra, weight.mean(), (weight * aligned).mean())
                ref.last = None
            context.last = None
        if grasp is not None:
            penalty, terms = grasp_losses(grasp, prediction, teacher, data,
                                           policy.normalize_targets.buffer_action_end_pos)
            values["loss"] = values["loss"] + penalty
            extra = (*extra, *terms)
            grasp.last = None
        if focus:
            boundary, events = transition_loss(prediction, data)
            penalty = settings["transition_weight"] * boundary
            values["loss"] = values["loss"] + penalty
            extra = (penalty.detach(), events.to(base))
        metrics.append(torch.stack((base.detach(), uv.detach(), pair.detach(), confidence.detach(),
                                    *extra, labels[:, 4].sum(), labels[:, 5].sum())))
        return values, prediction

    def checkpoint(directory, epoch, state, policy):
        # Tensor state lives in policy_last.ckpt and the shared AdamW. Only
        # the format marker is extra, guarding against an ordinary A/B resume.
        state["handle_auxiliary"] = {"embedded": FORMAT}
        save(directory, epoch, state, policy)

    def after_step(*_):
        nonlocal completed
        completed += 1
        if completed in (1, 25) or completed % 100 == 0 or completed % len(loader) == 0:
            row = metrics[-1].cpu().tolist()
            norm = float(guide.to_state.weight.grad.norm())
            if not np.isfinite([*row, norm]).all():
                raise FloatingPointError("Nonfinite guided training metrics")
            snapshot = dict(zip(columns, row, strict=True), segment_step=completed,
                            recorded_at=datetime.now().astimezone().isoformat(), state_grad_norm=norm)
            if clock is not None:
                gradient = float(clock.to_state.weight.grad.norm())
                if not np.isfinite(gradient):
                    raise FloatingPointError("Nonfinite command-clock gradient")
                snapshot["clock_grad_norm"] = gradient
            if context is not None:
                gradient = float(context.to_state.weight.grad.norm())
                if not np.isfinite(gradient):
                    raise FloatingPointError("Nonfinite task-conditioning gradient")
                snapshot["task_grad_norm"] = gradient
            if ref is not None:
                for branch in ("motion", "waypoint"):
                    gradient = float(getattr(ref, branch).weight.grad.norm())
                    if not np.isfinite(gradient):
                        raise FloatingPointError("Nonfinite reference gradient")
                    snapshot[f"reference_{branch}_grad_norm"] = gradient
            if residual is not None:
                for label, part in (("position", slice(0, 3)), ("rotation", slice(3, 9))):
                    norm = float(policy.model.action_head.weight.grad[part].norm())
                    if not np.isfinite(norm):
                        raise FloatingPointError("Nonfinite residual gradient")
                    snapshot[f"residual_{label}_grad_norm"] = norm
            pending = directory.parent / "progress.json.tmp"
            if grasp is not None:
                for branch, layer in (("goal", grasp.goal[-1]), ("state", grasp.to_state)):
                    grad = float(layer.weight.grad.norm())
                    if not np.isfinite(grad):
                        raise FloatingPointError("Nonfinite grasp gradient")
                    snapshot[f"grasp_{branch}_grad_norm"] = grad
            pending.write_text(json.dumps(snapshot) + "\n")
            pending.replace(directory.parent / "progress.json")

    def log_epoch(pbar, values):
        if len(metrics) != len(loader):
            raise RuntimeError("Incomplete guidance metrics")
        rows = torch.stack(metrics).cpu().numpy()
        if not np.isfinite(rows).all():
            raise FloatingPointError("Nonfinite guidance metrics")
        means = 5 if focus else len(columns)-2
        writer.writerow([values["epoch"] + 1, *rows[:, :means].mean(axis=0, dtype=np.float64),
                         *rows[:, means:].sum(axis=0, dtype=np.float64)])
        metrics.clear()
        progress(pbar, values)

    columns = ["act_loss", "handle_loss", "relative_loss", "confidence_loss",
               "handle_weight_sum", "relative_weight_sum"]
    if focus:
        columns[4:4] = ["transition_penalty", "transition_slots"]
    if context is not None:
        columns[4:4] = ["stage_ce", "progress_huber", "completion_bce", "stage_confidence"]
    if ref is not None:
        columns[-2:-2] = ["reference_weight", "reference_absolute_weight"]
    if grasp is not None:
        columns[-2:-2] = METRICS
    with ((directory / "guided-metrics.csv").open("x", newline="", buffering=1) as stream,
          patch.object(dataset, "__getitems__", with_targets),
          kwargs["optimizer"].register_step_post_hook(after_step),
          patch.object(imitate, "forward_pass", with_loss),
          patch.object(imitate, "update_pbar", log_epoch),
          patch.object(train, "_save_checkpoint", checkpoint)):
        writer = csv.writer(stream)
        writer.writerow(["segment_epoch", *columns])
        return original(**kwargs)


def execute(settings, targets, counts, resume):
    import imitate
    from functools import partial

    build = partial(guided_optimizer, imitate.make_optimizer, settings)
    # Local to this CLI invocation. Standard IL and the old A/B entry point
    # keep their original policy, checkpoints and optimizer parameter groups.
    with (patch.object(imitate, "make_optimizer", build),
          patch.object(ab, "auxiliary_loop", guided_loop)):
        ab.execute(settings, targets, counts, resume)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=ab.PRESETS)
    parser.add_argument("--labels", type=Path, default=LABELS)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--execute", action="store_true", help="Start training instead of preview")
    args = parser.parse_args()
    settings = plan(args.variant)
    targets, counts = read_labels(args.labels)
    settings["labels_sha256"] = sha256(args.labels.read_bytes()).hexdigest()
    print("Valid handle, relative rows:", np.sum(counts, axis=0).tolist())
    print(json.dumps(settings, indent=2), flush=True)
    if args.execute:
        execute(settings, targets, counts, args.resume.resolve(strict=True) if args.resume else None)
    else:
        print("Preview only. No model or optimizer created.")


if __name__ == "__main__":
    main()
