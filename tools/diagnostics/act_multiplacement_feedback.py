"""Probe ACT at the early approach states seen in the recorded field failures."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

import h5py
from helper.config_utils import CAMERA_CONFIG, MODEL_CONFIG, ROBOT_CONFIG, TASK_CONFIG
from middle_level_controller.act_il.model import NN_policy
import numpy as np
import torch
from torchvision.models import resnet18

from scripts.act.integration import bind_training_rgb_resize
from tools.diagnostics.act_multiplacement_audit import ROOT, SOURCE, read
from tools.diagnostics.act_multiplacement_eval import (
    CAMERAS, GROUPS, RUNS, RUNS_DIR, decode, forward, inputs, path_for, policy_for,
)


def field_support():
    demos = {"left": [], "center": []}
    for ep in range(60):
        with h5py.File(SOURCE / f"data/capstone_act_rgb/{ep}.h5") as file:
            tcp, vel = file["p_0"][:], file["pdot_0"][:]
            closed = np.flatnonzero(file["gripper_command_0"][:, 0] == 0)[0]
        section = (tcp[:closed, 0] >= 315) & (tcp[:closed, 0] <= 345)
        demos["left" if ep < 30 else "center"].append(vel[:closed, 0][section])
    def describe(x):
        return {"n": len(x), "quantiles_mm_s": np.quantile(x, [.05, .5, .95]).tolist(),
                "nonpositive_fraction": float(np.mean(x<=0)), "abs_lt_15_fraction": float(np.mean(abs(x)<15))}
    metrics = {key: describe(np.concatenate(rows)) for key, rows in demos.items()}
    for label in ("3U2L5Luj", "74TveUny", "rFf3guVN", "FlyC0GRt", "Y1bHshTG", "po4Jh5s6"):
        path = next(ROOT.glob(f"field-infer-*.{label}/action-tcp.json"))
        rows = read(path)["frames"]
        start = next(r["sdk_sent_host_s"] for r in rows if "sdk_sent_host_s" in r)
        velocities = [r["observed_tcp_velocity_mm_deg_s"][0] for r in rows
                      if "sdk_sent_host_s" in r and r["sdk_sent_host_s"]-start<10
                      and 315<=r["observed_tcp_mm_deg"][0]<=345]
        metrics[label] = describe(np.asarray(velocities))
    return metrics


def state_probe(policy):
    result = {}
    for ep in GROUPS["left"] + GROUPS["center"]:
        with h5py.File(path_for(ep), "r") as file:
            tcp = file["observation.end_position"][:200, 0]*1000
            ticks = np.flatnonzero((tcp>=315) & (tcp<=345))
            native = inputs(file, ticks, policy)
            # Preserve real images and qpos at each tick. A stop at that pose is a counterfactual.
            quiet = {**native, "observation.qvel": torch.zeros_like(native["observation.qvel"])}
            y = file["action.end_pos"][:]*1000
        original, _, _ = decode(policy, forward(policy, native))
        stopped, _, _ = decode(policy, forward(policy, quiet))
        result[ep] = {"n": len(ticks), "t0": int(ticks[0]),
                      "gt_forward_mm": np.median(y[ticks, 0]-tcp[ticks]).item(),
                      "natural_first_forward_mm": np.median(original[:, 0, 0]-tcp[ticks]).item(),
                      "quiet_first_forward_mm": np.median(stopped[:, 0, 0]-tcp[ticks]).item(),
                      "natural_slot19_forward_mm": np.median(original[:, -1, 0]-tcp[ticks]).item(),
                      "quiet_slot19_forward_mm": np.median(stopped[:, -1, 0]-tcp[ticks]).item()}
    return result


def branch_probe(policy):
    epochs = list(range(60))
    features = {}
    for ep in epochs:
        with h5py.File(path_for(ep), "r") as file:
            q = np.rad2deg(file["observation.qpos"][:400])
            qdot = np.rad2deg(file["observation.qvel"][:400])
            xyz = file["action.end_pos"][:420]*1000
        features[ep] = (q, qdot, xyz)
    result = {}
    for ep in GROUPS["left"] + GROUPS["center"]:
        obs_q, obs_vel, xyz = features[ep]
        other = range(30, 60) if ep < 30 else range(30)
        matches = []
        for band in ((320, 400), (400, 500), (500, 650)):
            candidate = []
            t = np.flatnonzero((xyz[:400, 0]>=band[0]) & (xyz[:400, 0]<band[1]))[::3]
            for donor in other:
                q, qvel, xyz_d = features[donor]
                ts = np.flatnonzero((xyz_d[:400, 0]>=band[0]) & (xyz_d[:400, 0]<band[1]))[::3]
                dist_q = abs(obs_q[t, None]-q[ts]).max(axis=-1)
                dist_v = abs(obs_vel[t, None]-qvel[ts]).max(axis=-1)
                i, j = np.where((dist_q<=1)&(dist_v<=5))
                for ii, jj in zip(i, j):
                    first, second = int(t[ii]), int(ts[jj])
                    delta = xyz_d[second+19, 1]-xyz[first+19, 1]
                    candidate.append((abs(delta), first, donor, second, float(delta),
                                      float(dist_q[ii,jj]), float(dist_v[ii,jj])))
            if candidate:
                matches.append((band, max(candidate)))
        result[ep] = []
        for band, (_, tick, donor, dtick, dy, dq, dqvel) in matches:
            with h5py.File(path_for(ep), "r") as original, h5py.File(path_for(donor), "r") as alternate:
                anchor = inputs(original, slice(tick, tick+1), policy)
                replacement = inputs(alternate, slice(dtick, dtick+1), policy)
            counterfactual = {**anchor, **{key: replacement[key] for key in CAMERAS}}
            mix = {key: torch.cat([anchor[key], replacement[key], counterfactual[key]]) for key in anchor}
            pred, _, _ = decode(policy, forward(policy, mix))
            result[ep].append({"x_band_mm": band, "tick": tick, "donor": donor, "donor_tick": dtick,
                               "delta_gt_y19_mm": dy, "delta_natural_y19_mm": float(pred[1,-1,1]-pred[0,-1,1]),
                               "delta_visual_y19_mm": float(pred[2,-1,1]-pred[0,-1,1]),
                               "q_max_abs_delta_deg": dq, "qvel_max_abs_delta_deg_s": dqvel})
    return result


def deployed_parity(model, policy):
    run, name = RUNS[model]
    folder = RUNS_DIR/run/"train/weights/capstone_act_rgb"/name/"epoch-120"
    original_load = torch.load
    def offline_resnet(*, weights, **kwargs):
        return resnet18(weights=None, **kwargs)

    def cpu_load(*args, **kwargs):
        return original_load(*args, **({"map_location": "cpu"} | kwargs))

    with patch("torchvision.models.resnet18", offline_resnet), patch("torch.load", cpu_load):
        wrapper = NN_policy(ROBOT_CONFIG(), TASK_CONFIG(
            name="offline_parity", data_config=None,
            camera_config=CAMERA_CONFIG(cam_params={cam: {"serial": "offline"} for cam in ("cam1","cam2")}),
            model_config=MODEL_CONFIG(model_dir=str(folder), device="cpu", success_threshold=1.0)))
    bind_training_rgb_resize(wrapper)
    differences = []
    for ep in (17, 37):
        with h5py.File(SOURCE/f"data/capstone_act_rgb/{ep}.h5") as raw, h5py.File(path_for(ep), "r") as staged:
            for t in (0, 20, 50, 200):
                wrapper.reset()
                wrapper.prev_gripper_cmd = torch.from_numpy(staged["observation.prev_gripper_command"][t:t+1])
                stored = {}
                def capture(_model, _inputs, output):
                    stored["chunk"] = output[0]["actions"].clone()
                with wrapper.policy.model.register_forward_hook(capture):
                    deployed = wrapper(qpos=raw["q_0"][t], qvel=raw["qdot_0"][t], end_pose=raw["p_0"][t],
                                       end_vel=raw["pdot_0"][t], gripper_pos=np.zeros(1), grasp_state=np.zeros(1),
                                       **{f"images.rgb.{cam}": raw[f"images.rgb.{cam}"][t] for cam in ("cam1","cam2")})
                raw_offline = forward(policy, inputs(staged, slice(t,t+1), policy))
                differences.append({"ep": ep, "tick": t,
                                    "max_abs_raw_delta": float((stored["chunk"]-raw_offline).abs().max()),
                                    "first_xyz_mm": deployed["robot_action_0"][:3].tolist()})
    return differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Output exists: {args.output}")
    report = {"field_support": field_support()}
    with torch.inference_mode():
        for model in RUNS:
            policy = policy_for(model, 120, "cpu")
            report[model] = {"state": state_probe(policy), "branch": branch_probe(policy),
                             "deployed_parity": deployed_parity(model, policy)}
            print(model, flush=True)
    with args.output.open("x") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
