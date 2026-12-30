"""Offline ACT validation on complete episodes and a Home check on every recording.

The held-out loss uses the vendor's posterior with a fixed random stream, no
augmentation, and the same terminal padding/reduction as training. Rotation
tests use fresh z=0 chunks from observations only. All tests are open loop.
"""

from pathlib import Path
import pickle
from time import monotonic
from unittest.mock import patch

import h5py
import numpy as np
import torch
from torchvision.models import resnet18
import yaml

from nrmk_il.helper.utils import cat_batch_state, decode_6d_action_head
from nrmk_il.policies import ACTConfig, ACTPolicy
from nrmk_il.policies.selection import ControlMode, RobotMode

from .guided_action import CAMERAS, install_guidance
from .train_optimized import _training_forward


BATCH = 128
HORIZON = 20
GATES = dict(start_rotation_deg=15., start_position_mm=30., rotation_p95_deg=15.,
             any_rotation_deg=90., near_half_turn_deg=170., so3_tolerance=1e-3)


def _load(bundle, guided, device):
    cfg = ACTConfig(**yaml.safe_load((bundle / "config.yaml").read_text())["policy"])
    if (cfg.control_mode != ControlMode.TASK_SPACE or cfg.robot_mode != RobotMode.SINGLE_ROBOT_GRIPPER
            or cfg.vision_backbone != "resnet18" or cfg.chunk_size != HORIZON
            or cfg.kl_weight != 10 or not cfg.use_vae or cfg.temporal_ensemble_momentum is not None
            or list(cfg.input_shapes) != [*CAMERAS, "observation.qpos", "observation.qvel",
                                           "observation.prev_gripper_command"]
            or list(cfg.output_shapes) != ["action.end_pos", "action.end_ori", "action.gripper_command"]):
        raise ValueError("Unexpected ACT validation contract")
    with (bundle / "dataset_stats.pkl").open("rb") as source:
        stats = {k: {f: torch.from_numpy(v) for f, v in entry.items()}
                 for k, entry in pickle.load(source).items()}

    # This vendor revision explicitly requests ImageNet weights even with a null config.
    def offline_resnet(*, weights, **kwargs):
        return resnet18(weights=None, **kwargs)

    with patch("torchvision.models.resnet18", offline_resnet):
        policy = ACTPolicy(cfg, stats)
    if guided:
        install_guidance(policy)
    state = torch.load(bundle / "policy_last.ckpt", map_location="cpu", weights_only=True)
    if any(k.startswith("model.task_context.") for k in state):
        from .task_context import install_context
        install_context(policy)
    if any(k.startswith("model.path_reference.") for k in state):
        from .path_reference import install_reference
        install_reference(policy)
    if any(k.startswith("model.pose_residual.") for k in state):
        from .pose_residual import install_residual
        install_residual(policy)
    if any(k.startswith("model.grasp_refinement.") for k in state):
        from .grasp_refinement import install_grasp
        install_grasp(policy)
    if any(k.startswith("model.gripper_clock.") for k in state):
        from .gripper_features import install_clock
        install_clock(policy)
    policy.load_state_dict(state, strict=True)
    return policy.eval().to(device)


def _angles(predicted, reference):
    trace = np.einsum("...ij,...ij->...", predicted, reference, dtype=np.float64)
    return np.rad2deg(np.arccos(np.clip((trace - 1) * .5, -1, 1)))


def _temporal(chunks):
    """Batch equivalent of the 0.01 local runner, oldest contribution first."""
    n, horizon, _ = chunks.shape
    weights = torch.exp(-.01 * torch.arange(horizon, dtype=torch.float32))
    alpha = (weights / weights.cumsum(0)).to(chunks)
    averaged = torch.zeros_like(chunks[:, 0])
    for slot in reversed(range(min(n, horizon))):
        count = torch.arange(n - slot, device=chunks.device).clamp(max=horizon - 1 - slot)
        averaged[slot:] = torch.lerp(averaged[slot:], chunks[:n-slot, slot], alpha[count, None])
    return averaged


def _batch(file, cfg, start, stop, device):
    batch = {}
    for key in cfg.input_shapes:
        x = torch.from_numpy(file[key][start:stop]).to(device)
        if key in CAMERAS:
            if x.shape[1:] != (224, 224, 3) or x.dtype != torch.uint8:
                raise ValueError(f"Unexpected processed RGB in {file.filename}")
            x = x.permute(0, 3, 1, 2).contiguous().float() / 255.
        batch[key] = x.float()
    return batch


def _targets(file, cfg, device):
    """Match ImageLoadDataset's last-action replication and is_pad exactly."""
    n = len(file["action.end_pos"])
    ids = torch.arange(n, device=device)[:, None] + torch.arange(HORIZON, device=device)
    clamped = ids.clamp(max=n - 1)
    targets = {}
    for key in cfg.output_shapes:
        source = torch.from_numpy(file[key][:]).to(device=device, dtype=torch.float32)
        targets[key] = source.reshape(n, -1)[clamped]
    targets["is_pad"] = ids >= n
    return targets


def _infer(policy, observations):
    inputs = policy.normalize_inputs(dict(observations))
    inputs["observation.images.rgb"] = torch.stack([inputs[key] for key in CAMERAS], dim=1)
    cat_batch_state(inputs)
    return policy.model(inputs)[0]["actions"]


def _episode(policy, file, heldout, device, *, task_predictions=None, route=None,
             reference_weights=None, increments=None, grasp_rows=None):
    n = len(file["action.end_pos"])
    if n < HORIZON:
        raise ValueError(f"Unexpected short episode in {file.filename}")
    targets = _targets(file, policy.config, device) if heldout else None
    raw, losses = [], []
    goals = []
    count = n if heldout else 1
    residual = getattr(getattr(policy, "model", None), "pose_residual", None)
    if residual is not None:
        measured = torch.as_tensor(file["observation.end_orientation"][:count, 0], device=device)
        bases = []
    ref = getattr(getattr(policy, "model", None), "path_reference", None)
    if ref is not None:
        if route is None:
            raise ValueError("v8 validation requires the route from the initial observation")
        rows = torch.full((count,), int(route[0]), device=device, dtype=torch.long)
        aligned = torch.full((count,), bool(route[1]), device=device, dtype=torch.bool)
    context = getattr(getattr(policy, "model", None), "task_context", None)
    if context is not None:
        from .task_history import episode_history
        history = torch.as_tensor(episode_history(file, count), device=device)
    clock = getattr(getattr(policy, "model", None), "gripper_clock", None)
    if clock is not None:
        from .gripper_features import episode_clock
        # Validation replays the recorded history, like the existing previous-command input.
        # No recording times or future actions enter the Home screening of train episodes.
        if heldout:
            path = Path(file.filename)
            ages = episode_clock(path.parent.parent, int(path.stem), file["action.gripper_command"][:, 0])
            elapsed = torch.as_tensor(ages, device=device)
        else:
            elapsed = torch.full((1,), -1., device=device)
    for start in range(0, count, BATCH):
        stop = min(start + BATCH, count)
        batch = _batch(file, policy.config, start, stop, device)
        if clock is not None:
            clock.set_elapsed(elapsed[start:stop])
        if context is not None:
            context.set_history(history[start:stop])
        if ref is not None:
            ref.set_route(rows[start:stop], aligned[start:stop])
        if residual is not None:
            residual.set_rotation(measured[start:stop])
        raw.append(_infer(policy, batch))
        if grasp_rows is not None:
            goals.append(policy.model.grasp_refinement.last)
        if residual is not None and increments is not None:
            bases.append(residual.last_base[0])
        if ref is not None and reference_weights is not None:
            reference_weights.append(ref.last[0])
        if context is not None and task_predictions is not None:
            logits, local, end, confidence = context.last
            task_predictions.append(torch.cat((logits, local, end[:, None], confidence[:, None]), dim=1))
        if heldout:
            if context is not None:
                context.set_history(history[start:stop])
            if ref is not None:
                ref.set_route(rows[start:stop], aligned[start:stop])
            if residual is not None:
                residual.set_rotation(measured[start:stop])
            batch.update({k: v[start:stop] for k, v in targets.items()})
            values, _ = _training_forward(policy, batch)
            loss = torch.stack([values[k] for k in ("loss", "l1_loss", "kld_loss")])
            losses.append(loss.double() * (stop - start))

    chunks = torch.cat(raw)
    if chunks.shape != (count, HORIZON, 10):
        raise ValueError(f"Unexpected ACT output shape {chunks.shape}")
    # First slot of the first chunk is common to both inference modes.
    pos = policy.unnormalize_outputs({"action.end_pos": chunks[..., :3]})["action.end_pos"]
    home_delta = (pos[0, 0].cpu().numpy() - file["observation.end_position"][0]) * 1000
    combined = torch.cat((chunks, _temporal(chunks)[:, None]), dim=1)
    if grasp_rows is not None:
        # Teacher anchors are read only after causal inference on the entire episode.
        k = int(np.flatnonzero(file["action.gripper_command"][:, 0] == 0)[0])
        xyz = file["observation.end_position"][:]
        truth = file["action.end_pos"][:]
        temporal = policy.unnormalize_outputs({"action.end_pos": combined[:, -1, :3]})["action.end_pos"]
        xy = temporal.cpu().numpy()[:, :2]
        remaining = torch.cat(goals).cpu().numpy()
        if k < 12 or k+12 >= n or not np.isfinite(remaining).all():
            raise ValueError("Invalid V9 close window or prediction")
        error = np.abs(temporal[k].cpu().numpy() - truth[k])
        goal = np.linalg.norm(remaining[k-12, :3] - (xyz[k] - xyz[k-12]))
    if increments is not None:
        base = torch.cat(bases)
        temporal = policy.unnormalize_outputs({"action.end_pos": combined[:, -1, :3]})["action.end_pos"]
        traces = torch.stack((base[:, 0], base[:, -1], pos[:, 0], temporal), dim=1)
        increments.append(torch.linalg.vector_norm(torch.diff(traces, dim=0), dim=-1).cpu().numpy()*1000.)
    decoded = decode_6d_action_head(combined[:, :, :9], num_robots=1)
    rotations = decoded[..., 3:].reshape(count, HORIZON + 1, 3, 3).cpu().numpy()
    if grasp_rows is not None:
        grasp_rows.append([goal * 1000., *(error * 1000.), np.linalg.norm(xy[k] - xy[k-3]) * 10000.,
                           np.linalg.norm(xy[k+12] - xy[k]) * 1000.,
                           _angles(rotations[k, -1], file["action.end_ori"][k, 0]),
                           _angles(rotations[k, -1], rotations[k+12, -1])])
    if not (torch.isfinite(combined).all() and torch.isfinite(pos).all() and np.isfinite(rotations).all()):
        raise FloatingPointError(f"Nonfinite policy output in {file.filename}")
    gram = rotations.swapaxes(-1, -2) @ rotations
    so3 = max(np.abs(gram - np.eye(3)).max(), np.abs(np.linalg.det(rotations) - 1).max())
    reference = file["action.end_ori"][:count + HORIZON - 1, 0]
    indices = np.arange(count)[:, None] + np.arange(HORIZON)
    valid = indices < n
    errors = _angles(rotations[:, :-1], reference[indices.clip(max=n - 1)])
    temporal = _angles(rotations[:, -1], reference[:count])
    measured = _angles(rotations[0, 0], file["observation.end_orientation"][0, 0])
    home = [float(errors[0, 0]), float(measured), float(np.linalg.norm(home_delta)),
            float(chunks[0, 0, -1].clamp(0, 1).round())]
    peaks = [float(errors[valid].max()), float(temporal.max()), float(so3)]
    if not np.isfinite([*home, *peaks]).all():
        raise FloatingPointError(f"Nonfinite rotation/position in {file.filename}")
    total = torch.stack(losses).sum(0).cpu().numpy() if heldout else None
    return total, errors[:, 0], home, peaks


def _summary(total, errors, starts, peaks):
    val = np.concatenate(errors)
    loss, l1, kl = (total / len(val)).tolist()
    if not np.isfinite([loss, l1, kl]).all() or not np.isfinite(val).all():
        raise FloatingPointError("Nonfinite validation loss or rotation")
    target, measured, position, opened = np.asarray(starts).T
    chunk_max, temporal_max, orthogonality = np.max(peaks, axis=0).tolist()
    p95 = float(np.percentile(val, 95))
    start_max = float(max(target.max(), measured.max()))
    peak = max(chunk_max, temporal_max, start_max)
    half_turn = peak >= GATES["near_half_turn_deg"]
    failures = []
    if half_turn:
        failures.append("near_half_turn")
    if peak >= GATES["any_rotation_deg"]:
        failures.append("excessive_rotation")
    if start_max > GATES["start_rotation_deg"]:
        failures.append("start_rotation")
    if p95 > GATES["rotation_p95_deg"]:
        failures.append("validation_rotation_p95")
    if position.max() > GATES["start_position_mm"]:
        failures.append("start_position")
    if (opened != 1).any():
        failures.append("start_gripper_not_open")
    if orthogonality > GATES["so3_tolerance"]:
        failures.append("invalid_rotation_matrix")
    return dict(val_loss=loss, val_l1=l1, val_kl=kl, val_frames=len(val),
                rotation_mean_deg=float(val.mean()), rotation_p95_deg=p95,
                rotation_max_deg=float(val.max()), chunk_rotation_max_deg=chunk_max,
                temporal_rotation_max_deg=temporal_max,
                start_count=len(starts), start_rotation_max_deg=start_max,
                start_rotation_median_deg=float(np.median(target)),
                start_position_max_mm=float(position.max()),
                start_gripper_closed_count=int(np.count_nonzero(opened != 1)),
                so3_max_error=orthogonality, rotation_179_detected=half_turn,
                safety_passed=not failures, safety_failures=failures, gates=dict(GATES))


@torch.inference_mode()
def evaluate(bundle: Path, processed: Path, val_ids: list[int], guided: bool, *, device="cuda",
             task_path=None, common_ids=(), reference_dir=None, reference_mode="full", pose_residual=False,
             grasp_refinement=False):
    """Return JSON metrics. Invalid data or nonfinite inference raises, never passes."""
    begin = monotonic()
    bundle, processed, device = Path(bundle), Path(processed), torch.device(device)
    episodes = sorted(int(p.stem) for p in processed.glob("*.h5"))
    heldout = set(val_ids)
    if (len(episodes) not in (60, 150) or episodes != list(range(len(episodes))) or not heldout
            or len(val_ids) != len(heldout) or not heldout < set(episodes)):
        raise ValueError("Expected all snapshot episodes and a nonempty disjoint validation split")
    devices = [] if device.type == "cpu" else [
        torch.cuda.current_device() if device.index is None else device.index]
    with torch.random.fork_rng(devices=devices):
        policy = _load(bundle, guided, device)
        if hasattr(policy.model, "grasp_refinement") != bool(grasp_refinement):
            raise ValueError("Unexpected V9 checkpoint configuration")
        if grasp_refinement:
            from .grasp_refinement import FORMAT as GRASP_FORMAT
            if grasp_refinement != GRASP_FORMAT:
                raise ValueError("Unknown grasp model")
            grasp_rows = []
        uses_clock = hasattr(policy.model, "gripper_clock")
        ref = getattr(policy.model, "path_reference", None)
        residual = getattr(policy.model, "pose_residual", None)
        if (residual is not None) != bool(pose_residual):
            raise ValueError("Unexpected residual format in checkpoint")
        if residual is not None:
            from .pose_residual import FORMAT
            increments = []
            if (pose_residual != FORMAT or not np.array_equal(residual.increments.cpu().numpy(),
                    np.load(Path(reference_dir) / "residual.npy", allow_pickle=False))):
                raise ValueError("Mismatched v8-b residual references")
        if reference_mode not in ("full", "relative_only", "unmatched") or (
                ref is None and reference_mode != "full"):
            raise ValueError("Unknown ACT reference mode")
        if (ref is not None) != (reference_dir is not None):
            raise ValueError("v8 reference settings do not match the checkpoint")
        if ref is not None:
            from .reference_route import select, same_layout
            ref_dir = Path(reference_dir)
            keys = ref.keys.cpu().numpy()
            if (not np.array_equal(keys, np.load(ref_dir / "keys.npy", allow_pickle=False))
                    or not np.array_equal(ref.paths.cpu().numpy(), np.load(ref_dir / "paths.npy", allow_pickle=False))):
                raise ValueError("Checkpoint reference bank differs from the frozen training paths")
            expected = np.load(ref_dir / "route-inputs.npy", allow_pickle=False)
            train_index = {ep: i for i, ep in enumerate(sorted(set(episodes)-heldout))}
            reference_weights = []
        if hasattr(policy.model, "task_context") != (task_path is not None):
            raise ValueError("Incompatible task-context validation configuration")
        if task_path is not None:
            from .task_context import diagnostics
            with np.load(task_path, allow_pickle=False) as source:
                teacher = dict(source)
            per_episode, shared, shared_angles = {}, np.zeros(3), []
            if not set(common_ids) <= heldout or not common_ids:
                raise ValueError("Invalid common validation subset")
        # Set after construction so the two variants receive identical posterior noise.
        torch.random.default_generator.manual_seed(0)
        for index in devices:
            torch.cuda.default_generators[index].manual_seed(0)
        total = np.zeros(3)
        errors, starts, peaks = [], [], []
        for ep in episodes:
            with h5py.File(processed / f"{ep}.h5", "r") as file:
                ref_args = {}
                if ref is not None:
                    rgb = file[CAMERAS[1]][0]
                    index = select(rgb, keys, exclude=train_index.get(ep, -1))
                    route = (index, index >= 0 and same_layout(rgb, keys[index]))
                    if not np.array_equal(route, expected[ep]):
                        raise ValueError(f"Online reference selection mismatch in {ep}")
                    if reference_mode == "relative_only":
                        route = index, False
                    if reference_mode == "unmatched":
                        route = -1, False
                    ref_args["route"] = route
                    if ep in heldout:
                        ref_args["reference_weights"] = reference_weights
                        if grasp_refinement:
                            ref_args["grasp_rows"] = grasp_rows
                        if residual is not None:
                            ref_args["increments"] = increments
                if task_path is not None and ep in heldout:
                    predictions = []
                    terms, angles, home, maxima = _episode(policy, file, True, device,
                                                           task_predictions=predictions, **ref_args)
                    per_episode[ep] = torch.cat(predictions).cpu().numpy()
                    if ep in common_ids:
                        shared += terms
                        shared_angles.append(angles)
                else:
                    terms, angles, home, maxima = _episode(policy, file, ep in heldout, device, **ref_args)
            starts.append(home)
            peaks.append(maxima)
            if ep in heldout:
                total += terms
                errors.append(angles)
    extra = {}
    if grasp_refinement:
        metrics = np.asarray(grasp_rows, dtype=np.float64)
        if metrics.shape != (len(heldout), 8) or not np.isfinite(metrics).all():
            raise ValueError("Incomplete V9 held-out close diagnostics")
        extra["grasp_refinement"] = grasp_refinement
        extra["grasp_at_expert_close"] = dict(zip(
            ("goal_xyz_error_12_ticks_before_mm", "command_x_error_mm", "command_y_error_mm",
             "command_z_error_mm", "command_pre_speed_mm_s", "command_after12_xy_mm",
             "rotation_error_deg", "rotation_after12_deg"),
            np.median(metrics, axis=0).tolist(), strict=True))
    if task_path is not None:
        common_errors = np.concatenate(shared_angles)
        extra.update(task=diagnostics(per_episode, teacher),
                     v3_common=dict(validation_ids=common_ids, val_frames=len(common_errors),
                                    val_loss=float(shared[0]/len(common_errors)),
                                    rotation_mean_deg=float(common_errors.mean())))
    if ref is not None:
        weights = torch.cat(reference_weights).cpu().numpy()
        if not np.isfinite(weights).all() or len(weights) != sum(map(len, errors)):
            raise ValueError("Invalid v8 evaluation weights")
        extra["reference_weight_mean"] = float(weights.mean())
        extra["reference_mode"] = reference_mode
    if residual is not None:
        delta = np.concatenate(increments)
        if not np.isfinite(delta).all():
            raise FloatingPointError("Nonfinite residual target increment")
        extra["pose_residual"] = pose_residual
        extra["consecutive_xyz_mm"] = {
            key: {"p95": float(np.percentile(series, 95)), "max": float(series.max())}
            for key, series in zip(("base_first", "base_last", "action_first", "temporal"),
                                   delta.T, strict=True)}
    return dict(_summary(total, errors, starts, peaks), validation_ids=sorted(heldout), **extra,
                validation_seed=0, evaluation_seconds=monotonic() - begin, gripper_clock=uses_clock)
