"""Read saved ACT observations and compare the pinned models without hardware."""
import argparse
import json
import pickle
from pathlib import Path
from unittest.mock import patch

import cv2
import h5py
import numpy as np
import torch
import yaml
from nrmk_il.helper.utils import cat_batch_action, cat_batch_state, decode_6d_action_head
from nrmk_il.policies import ACTConfig, ACTPolicy
from torchvision.models import resnet18

from scripts.act.infer_temporal import _TemporalEnsembler

RUNS = {
    "left30": ("left-30datasets-d8972519492c-aeXmmACI", "left-30datasets"),
    "mix60": ("left-center-60datasets-d8972519492c-kTX4lgt9", "left-center-60datasets"),
}
CAMERAS = ("observation.images.rgb.cam1", "observation.images.rgb.cam2")
GROUPS = {"left": (0, 7, 13, 17, 23, 29), "center": (30, 37, 43, 47, 53, 59),
          "right": (60, 77, 89), "left-center": (90, 107, 119), "right-center": (120, 137, 149)}
RUNS_DIR = Path("tmp/act/runs")
PROCESSED = Path("train/processed_data/capstone_act_rgb")
ALL_DATA = RUNS_DIR / "il-150datasets-d8972519492c-ITTZrV34" / PROCESSED
DATA = RUNS_DIR / RUNS["mix60"][0] / PROCESSED
HORIZON = 20


def policy_for(model, epoch, device):
    run, name = RUNS[model]
    folder = RUNS_DIR / run / "train/weights/capstone_act_rgb" / name / f"epoch-{epoch}"
    config = ACTConfig(**yaml.safe_load((folder / "config.yaml").read_text())["policy"])
    # All parameters and buffers are restored from the local checkpoint.
    with (folder / "dataset_stats.pkl").open("rb") as stream:
        stats = {key: {field: torch.from_numpy(value) for field, value in entry.items()}
                 for key, entry in pickle.load(stream).items()}
    def offline_resnet(*, weights, **kwargs):
        return resnet18(weights=None, **kwargs)

    with patch("torchvision.models.resnet18", offline_resnet):
        policy = ACTPolicy(config, stats)
    policy.load_state_dict(torch.load(folder / "policy_last.ckpt", map_location="cpu", weights_only=True))
    return policy.to(device).eval()


def path_for(episode):
    if episode == -13:
        return (RUNS_DIR / "v1-95842424b6c1-vYlHzdTh"
                / "train/processed_data/capstone_act_rgb_validation/0.h5")
    return (DATA if episode < 60 else ALL_DATA) / f"{episode}.h5"


def inputs(file, ticks, policy):
    result = {}
    device = next(policy.parameters()).device
    for key in policy.config.input_shapes:
        stored = file[key][ticks]
        if key in CAMERAS:
            _, height, width = policy.config.input_shapes[key]
            if stored.shape[1:3] != (height, width):
                stored = np.stack([cv2.resize(frame, (width, height)) for frame in stored])
        x = torch.from_numpy(stored).to(device=device, dtype=torch.float32)
        result[key] = x.permute(0, 3, 1, 2).contiguous() / 255 if key in CAMERAS else x
    return result


def prepare(policy, batch):
    batch = policy.normalize_inputs(dict(batch))
    batch["observation.images.rgb"] = torch.stack([batch[key] for key in policy.expected_image_keys], dim=1)
    cat_batch_state(batch)
    return batch


def forward(policy, batch):
    return policy.model(prepare(policy, batch))[0]["actions"]


def decode(policy, chunks):
    xyz = policy.unnormalize_outputs({"action.end_pos": chunks[..., :3]})["action.end_pos"]
    rotation = decode_6d_action_head(chunks[..., :9], num_robots=1)[..., 3:].unflatten(-1, (3, 3))
    return xyz.cpu().numpy() * 1000, rotation.cpu().numpy(), chunks[..., -1].clamp(0, 1).round().int().cpu().numpy()


def angle(first, second):
    trace = np.sum(first * second, axis=(-1, -2))
    return np.rad2deg(np.arccos(np.clip((trace - 1) / 2, -1, 1)))


def stats(values):
    return [float(x) for x in np.quantile(values, [0.5, 0.95])]


def load_reference(file):
    return (file["action.end_pos"][:] * 1000, file["action.end_ori"][:, 0],
            file["action.gripper_command"][:, 0], file["observation.end_position"][:] * 1000)


def segments(grip, xyz, measured):
    close, release = (np.flatnonzero(np.diff(grip))[0:2] + 1).tolist()
    # 80 mm to the recorded first close position approximates final alignment.
    near = np.flatnonzero(np.linalg.norm(measured[:close + 1] - xyz[close], axis=1) <= 80)
    align = int(near[0]) if len(near) else int(close - 60)
    return {"startup": (0, 30), "approach": (30, align), "alignment": (align, close - 15),
            "grasp": (close - 15, close + 15), "carry": (close + 15, release),
            "return": (release, len(grip))}


def evaluation(policy, episode, batch_size, full):
    with h5py.File(path_for(episode), "r") as file:
        xyz, rotation, grip, measured = load_reference(file)
        limit = len(grip) if full else 100
        chunks = torch.cat([forward(policy, inputs(file, slice(t, min(t + batch_size, limit)), policy))
                            for t in range(0, limit, batch_size)])
    first, first_rot, _ = decode(policy, chunks[:1])
    # Compare the prediction for tick t+1 in consecutive calls (slots 1 and 0).
    latest_xyz, latest_rot, _ = decode(policy, chunks[:, :2])
    same_tick_delta = np.linalg.norm(latest_xyz[1:, 0] - latest_xyz[:-1, 1], axis=1)
    same_tick_rotation = angle(latest_rot[1:, 0], latest_rot[:-1, 1])
    ensembler = _TemporalEnsembler(HORIZON)
    temporal = torch.cat([ensembler.update(chunk[None]) for chunk in chunks])
    ticks = torch.arange(limit, device=chunks.device)
    baseline = chunks[ticks - ticks % 10, ticks % 10, None]
    approaches = {}
    for mode, action in {"latest": chunks[:, :1], "temporal": temporal, "baseline10": baseline}.items():
        predicted, rot, cmd = (item[:, 0] for item in decode(policy, action))
        err = np.linalg.norm(predicted - xyz[:limit], axis=1)
        rot_err = angle(rot, rotation[:limit])
        phase = {name: {"xyz_mm": stats(err[start:min(end, limit)]),
                        "rotation_deg": stats(rot_err[start:min(end, limit)]),
                        "grip_error": float(np.mean(cmd[start:min(end, limit)] != grip[start:min(end, limit)]))}
                 for name, (start, end) in segments(grip, xyz, measured).items()
                 if min(end, limit) > start}
        close, release = np.flatnonzero(np.diff(grip)) + 1
        transitions = np.flatnonzero(np.diff(cmd, prepend=1))
        approaches[mode] = {"phases": phase, "transition_ticks": transitions.tolist(),
                            "transition_values": cmd[transitions].tolist(),
                            "first30_signed_bias_mm": np.median(predicted[:30]-xyz[:30], axis=0).tolist(),
                            "first100_xyz_mm": predicted[:100].tolist(),
                            "sparse_full_xyz_mm": predicted[::10].tolist(),
                            "close_frame_xyz_error_mm": float(err[close]) if full else None,
                            "close_frame_rotation_error_deg": float(rot_err[close]) if full else None,
                            "x_step_median_p95_mm": stats(np.abs(np.diff(predicted[:100, 0]))),
                            "x_reversals_over_point5mm": reversals(predicted[:100, 0], 0.5)}
    return {"start_xyz": measured[0].tolist(), "first_chunk_xyz_mm": first[0].tolist(),
            "first_chunk_rot_deg": angle(first_rot[0], rotation[:HORIZON]).tolist(),
            "first_chunk_xyz_error_mm": np.linalg.norm(first[0]-xyz[:HORIZON], axis=1).tolist(),
            "first_chunk_end_move_mm": (first[0, -1]-first[0, 0]).tolist(),
            "reference_first100_xyz_mm": xyz[:100].tolist(),
            "reference_full_xyz_mm": xyz[:limit:10].tolist(),
            "reference_events": (np.flatnonzero(np.diff(grip)) + 1).tolist(),
            "same_tick_xyz_mm": stats(same_tick_delta[:99]),
            "same_tick_rotation_deg": stats(same_tick_rotation[:99]),
            "segments": segments(grip, xyz, measured), "modes": approaches}


def reversals(values, threshold):
    delta = np.diff(values)
    signs = np.sign(delta[np.abs(delta) > threshold])
    return int(np.count_nonzero(np.diff(signs)))


def home_inputs(policy, episodes):
    rows = []
    for ep in episodes:
        with h5py.File(path_for(ep), "r") as file:
            rows.append(inputs(file, slice(0, 1), policy))
    return {key: torch.cat([row[key] for row in rows]) for key in rows[0]}


def vision(policy, batch_size):
    episodes = [episode for group in GROUPS.values() for episode in group]
    original = home_inputs(policy, episodes)
    anchor = episodes.index(17)
    fixed = {k: v if k in CAMERAS else v[anchor:anchor + 1].expand_as(v)
             for k, v in original.items()}
    rows = {}
    for name, batch in {
        "original": original,
        "same_home_state": fixed,
        "cam1_only_changes": {**fixed, CAMERAS[1]: fixed[CAMERAS[1]][anchor:anchor + 1].expand_as(fixed[CAMERAS[1]])},
        "cam2_only_changes": {**fixed, CAMERAS[0]: fixed[CAMERAS[0]][anchor:anchor + 1].expand_as(fixed[CAMERAS[0]])},
        "state_only_changes": {k: v[anchor:anchor + 1].expand_as(v) if k in CAMERAS else v
                               for k, v in original.items()},
    }.items():
        chunks = torch.cat([forward(policy, {k: v[t:t + batch_size] for k, v in batch.items()})
                            for t in range(0, len(episodes), batch_size)])
        xyz, _, _ = decode(policy, chunks)
        rows[name] = {ep: {"first_xyz_mm": xyz[i, 0].tolist(), "last_xyz_mm": xyz[i, -1].tolist()}
                      for i, ep in enumerate(episodes)}
    normal = policy.normalize_inputs(original)
    embeddings = []
    labels = np.array([name for name, eps in GROUPS.items() for _ in eps])
    for cam in CAMERAS:
        feats = torch.cat([policy.model.call_img_backbone(b).mean(dim=(-2, -1))
                           for b in normal[cam].split(batch_size)])
        embeddings.append(torch.nn.functional.normalize(feats, dim=-1).cpu().numpy())
    def nearest_accuracy(v):
        similarities = v @ v.T
        # Exclude same contiguous capture block to reduce near-duplicate leakage.
        blocks = np.array(episodes) // 5
        similarities[blocks[:, None] == blocks] = -np.inf
        nearest = similarities.argmax(axis=1)
        return {"correct": int(np.sum(labels == labels[nearest])), "total": len(labels),
                "predicted_group": dict(zip(episodes, labels[nearest].tolist()))}
    return {"action": rows, "feature_probe": {cam: nearest_accuracy(v) for cam, v in zip(CAMERAS, embeddings)},
            "home_qpos_deg_span": np.ptp(np.rad2deg(original["observation.qpos"].cpu().numpy()), axis=0).tolist(),
            "home_qvel_deg_s_span": np.ptp(np.rad2deg(original["observation.qvel"].cpu().numpy()), axis=0).tolist()}


def posterior(policy, episodes):
    torch.manual_seed(99)
    result = {}
    for ep in episodes:
        with h5py.File(path_for(ep), "r") as file:
            batch = inputs(file, slice(0, 1), policy)
            ref_xyz, ref_rot, _, _ = load_reference(file)
            baseline = forward(policy, batch)
            vae_batch = prepare(policy, batch)
            for key in policy.config.output_shapes:
                vae_batch[key] = torch.tensor(file[key][:HORIZON][None].reshape(1, HORIZON, -1),
                                              dtype=torch.float32, device=baseline.device)
            vae_batch["is_pad"] = torch.zeros((1, HORIZON), dtype=torch.bool, device=baseline.device)
            vae_batch = policy.normalize_targets(vae_batch)
            cat_batch_action(vae_batch)
            # Substitute the posterior mean at the same projection used by z=0.
            def mean_as_sample(_module, _value, output):
                return torch.cat((output[:, :policy.config.latent_dim],
                                  torch.full_like(output[:, policy.config.latent_dim:], -1000)), dim=-1)
            posterior_sample, (mu, logs) = policy.model(vae_batch)
            with policy.model.vae_encoder_latent_output_proj.register_forward_hook(mean_as_sample):
                posterior_mean = policy.model(vae_batch)[0]["actions"]
        values = {}
        for name, output in (("zero", baseline), ("posterior_mean", posterior_mean), ("posterior_sample", posterior_sample["actions"])):
            xyz, rot, _ = decode(policy, output)
            values[name] = {"xyz_median_p95_mm": stats(np.linalg.norm(xyz[0] - ref_xyz[:HORIZON], axis=1)),
                            "rotation_median_p95_deg": stats(angle(rot[0], ref_rot[:HORIZON]))}
        values["kl"] = float((-0.5*(1 + logs - mu.square() - logs.exp())).sum())
        result[ep] = values
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=RUNS)
    parser.add_argument("output", type=Path)
    parser.add_argument("--epoch", type=int, default=120)
    parser.add_argument("--batch", type=int, default=24)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--mode", choices=("startup", "full", "vision", "external"), required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Output exists: {args.output}")
    with torch.inference_mode():
        policy = policy_for(args.model, args.epoch, args.device)
        if args.mode == "vision":
            result = vision(policy, args.batch)
            result["posterior"] = posterior(policy, (0, 7, 17, 29, 30, 37, 47, 59))
        else:
            selections = {"full": (17, 37), "external": (-13,), "startup": GROUPS["left"] + GROUPS["center"]}
            selection = selections[args.mode]
            result = {}
            for ep in selection:
                result[ep] = evaluation(policy, ep, args.batch, args.mode == "full")
                print(f"{args.model} epoch={args.epoch} {args.mode} episode={ep}", flush=True)
    payload = json.dumps({"model": args.model, "epoch": args.epoch, "mode": args.mode,
                          "device": args.device, "results": result}, indent=2, allow_nan=False)
    with args.output.open("x") as stream:
        stream.write(payload + "\n")


if __name__ == "__main__":
    main()
