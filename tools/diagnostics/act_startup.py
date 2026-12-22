"""Compare ACT startup on saved observations, without opening any devices."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

import h5py
import numpy as np
import torch

from helper.config_utils import CAMERA_CONFIG, MODEL_CONFIG, ROBOT_CONFIG, TASK_CONFIG
from helper.math_utils import MathFunc
from middle_level_controller.act_il.model import NN_policy
from nrmk_il.helper.utils import decode_6d_action_head

from scripts.act.infer_temporal import _TemporalEnsembler
from scripts.act.integration import bind_training_rgb_resize

TICKS = 20
EPISODES = {6: "capstone_act_rgb/6.h5", 13: "capstone_act_rgb_validation/0.h5",
            14: "capstone_act_rgb/13.h5"}


def observation(raw, tick, cameras):
    return dict(
        qpos=np.rad2deg(raw["observation.qpos"][tick]),
        qvel=np.rad2deg(raw["observation.qvel"][tick]),
        end_pose=np.r_[raw["observation.end_position"][tick] * 1000,
                       np.rad2deg(MathFunc.rotMat_to_euler(raw["observation.end_orientation"][tick, 0]))],
        end_vel=np.r_[raw["observation.end_linear_velocity"][tick] * 1000,
                      np.rad2deg(raw["observation.end_angular_velocity"][tick])],
        gripper_pos=np.zeros(1), grasp_state=np.zeros(1),
        **{f"images.rgb.{cam}": raw[f"observation.images.rgb.{cam}"][tick] for cam in cameras},
    )


def pose_errors(xyz, rotation, reference_xyz, reference_rotation):
    xyz_error = np.linalg.norm(xyz - reference_xyz, axis=1)
    relative = np.swapaxes(reference_rotation, 1, 2) @ rotation
    angle = np.rad2deg(np.arccos(np.clip((np.trace(relative, axis1=1, axis2=2) - 1) / 2, -1, 1)))
    return xyz_error, angle


def summary(xyz, rotation, measured_start, reference_xyz, reference_rotation):
    xyz_error, angle = pose_errors(xyz, rotation, reference_xyz, reference_rotation)
    signed_x = xyz[:, 0] - measured_start[0]
    reverse = np.maximum(-signed_x, 0)
    cross = np.flatnonzero(signed_x >= 0)
    return {
        "first_xyz_mm": xyz[0].tolist(),
        "first_xyz_bias_mm": (xyz[0] - reference_xyz[0]).tolist(),
        "first_x_from_measured_mm": float(signed_x[0]),
        "first_position_error_mm": float(xyz_error[0]),
        "min_x_from_measured_mm": float(signed_x.min()),
        "ticks_behind_start": int(np.count_nonzero(reverse)),
        "first_tick_at_or_ahead_of_start": int(cross[0]) if len(cross) else None,
        "reverse_target_area_mm_s": float(reverse.sum() / 30),
        "first20_position_median_mm": float(np.median(xyz_error)),
        "first20_position_p95_mm": float(np.percentile(xyz_error, 95)),
        "first20_rotation_median_deg": float(np.median(angle)),
        "first20_rotation_p95_deg": float(np.percentile(angle, 95)),
        "x_from_measured_mm": signed_x.tolist(),
    }


def compare_startup(local, raw, cameras, baseline_steps):
    # The same forward passes supply all three paths. No prediction feeds back during the startup comparison.
    chunks = []

    def capture(_module, _inputs, result):
        chunks.append(result[0]["actions"].clone())

    local.reset()
    local.policy.config.n_action_steps = 1
    try:
        with local.policy.model.register_forward_hook(capture):
            for tick in range(TICKS):
                local.prev_gripper_cmd = torch.from_numpy(raw["observation.prev_gripper_command"][tick:tick + 1])
                local(**observation(raw, tick, cameras))
    finally:
        local.policy.config.n_action_steps = baseline_steps

    ensembler = _TemporalEnsembler(local.policy.config.chunk_size)
    series = {
        "latest": torch.cat([chunk[:, 0] for chunk in chunks]),
        "temporal": torch.cat([ensembler.update(chunk)[:, 0] for chunk in chunks]),
        "baseline": torch.cat([chunks[tick - tick % baseline_steps][:, tick % baseline_steps]
                               for tick in range(TICKS)]),
    }
    reference_xyz = raw["action.end_pos"][:TICKS] * 1000
    reference_rotation = raw["action.end_ori"][:TICKS, 0]
    measured_start = raw["observation.end_position"][0] * 1000
    result = {"measured_start_mm": measured_start.tolist(), "first_ack_mm": reference_xyz[0].tolist()}
    for name, actions in series.items():
        xyz = local.policy.unnormalize_outputs({"action.end_pos": actions[:, :3]})["action.end_pos"]
        poses = decode_6d_action_head(actions[:, None, :9], num_robots=1)
        rotation = poses[:, 0, 3:].reshape(-1, 3, 3)
        result[name] = summary(xyz.cpu().numpy() * 1000, rotation.cpu().numpy(),
                               measured_start, reference_xyz, reference_rotation)
    return result


def gripper_replay(local, raw, cameras, mode, baseline_steps):
    local.policy.config.n_action_steps = 1 if mode == "temporal" else baseline_steps
    local.reset()
    ensembler = _TemporalEnsembler(local.policy.config.chunk_size)

    def aggregate(_module, _inputs, result):
        output, latent = result
        return {**output, "actions": ensembler.update(output["actions"])}, latent

    reference = raw["action.gripper_command"][:].ravel()
    predicted = []
    poses = []
    hook = local.policy.model.register_forward_hook(aggregate) if mode == "temporal" else None
    try:
        for tick in range(len(reference)):
            output = local(**observation(raw, tick, cameras))
            predicted.append(int(output["gripper_action_0"]))
            poses.append(output["action"][:12])
    finally:
        if hook is not None:
            hook.remove()
        local.policy.config.n_action_steps = baseline_steps
    def events(commands):
        return [{"tick": int(i), "command": int(commands[i])}
                for i in np.flatnonzero(np.diff(commands, prepend=1))]

    expected, actual = events(reference), events(predicted)
    poses = np.stack(poses)
    xyz, angle = pose_errors(poses[:, :3] * 1000, poses[:, 3:].reshape(-1, 3, 3),
                             raw["action.end_pos"][:] * 1000, raw["action.end_ori"][:, 0])
    full_pose = {"position_median_mm": float(np.median(xyz)), "position_p95_mm": float(np.percentile(xyz, 95)),
                 "rotation_median_deg": float(np.median(angle)), "rotation_p95_deg": float(np.percentile(angle, 95))}
    by_command = {}
    for command, name in ((0, "close"), (1, "open")):
        ref_ticks = [event["tick"] for event in expected if event["command"] == command]
        pred_ticks = [event["tick"] for event in actual if event["command"] == command]
        by_command[name] = {
            "extra_count": max(0, len(pred_ticks) - len(ref_ticks)),
            "missing_count": max(0, len(ref_ticks) - len(pred_ticks)),
            # A timing comparison by transition order is unambiguous only if counts match.
            "offset_ticks": [p - r for p, r in zip(pred_ticks, ref_ticks)]
            if len(ref_ticks) == len(pred_ticks) else None,
        }
    return {"mode": mode, "frames": len(reference), "pose_error": full_pose,
            "correct_frames": int(np.count_nonzero(reference == predicted)),
            "reference_transitions": expected, "predicted_transitions": actual, **by_command}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("processed_data", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--full-gripper", choices=("baseline", "temporal"),
                        help="Compare pose and gripper across held-out Episode 13 with predicted gripper feedback")
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Output already exists: {args.output}")
    cameras = ["cam1", "cam2"]
    original_load = torch.load
    with patch("torch.load", side_effect=lambda *pos, **kw: original_load(
            *pos, **({"map_location": "cpu"} | kw))):
        local = NN_policy(ROBOT_CONFIG(), TASK_CONFIG(
            name="saved_act_startup", data_config=None,
            camera_config=CAMERA_CONFIG(cam_params={cam: {"serial": "offline"} for cam in cameras}),
            model_config=MODEL_CONFIG(model_dir=str(args.checkpoint), device=args.device, success_threshold=1.0)))
    bind_training_rgb_resize(local)
    baseline_steps = local.policy.config.n_action_steps
    report = {"checkpoint": str(args.checkpoint.resolve()), "processed_data": str(args.processed_data.resolve()),
              "device": args.device, "chunk_size": local.policy.config.chunk_size,
              "baseline_n_action_steps": baseline_steps, "episodes": {}}
    with torch.inference_mode():
        for episode, relative in EPISODES.items():
            with h5py.File(args.processed_data / relative, "r") as raw:
                entry = compare_startup(local, raw, cameras, baseline_steps)
                if episode == 13 and args.full_gripper:
                    entry["full_gripper"] = gripper_replay(local, raw, cameras, args.full_gripper, baseline_steps)
                report["episodes"][episode] = entry
    with args.output.open("x") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
