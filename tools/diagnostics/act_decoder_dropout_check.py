"""Compare raw slot-0 TCP X on the same 60 IL-version1 training demonstrations."""

import argparse
import json
import pickle
from pathlib import Path
from unittest.mock import patch

import h5py
import numpy as np
import torch
import yaml
from nrmk_il.policies import ACTConfig, ACTPolicy
from nrmk_il.policies.selection import ControlMode
from torchvision.models import resnet18


DATA = (Path(__file__).resolve().parents[2] / "tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9"
        / "train/processed_data/capstone_act_rgb")
STAGES = ("home", "x315", "x340")


def load_policy(folder):
    config = ACTConfig(**yaml.safe_load((folder / "config.yaml").read_text())["policy"])
    if config.vision_backbone != "resnet18" or config.control_mode != ControlMode.TASK_SPACE:
        raise ValueError(f"Expected an absolute TCP ResNet18 checkpoint in {folder}")
    with (folder / "dataset_stats.pkl").open("rb") as stream:
        stats = {key: {name: torch.from_numpy(value) for name, value in entry.items()}
                 for key, entry in pickle.load(stream).items()}

    # The checkpoint supplies all backbone tensors. Skip the vendor's ImageNet download.
    def offline_resnet(*, weights, **kwargs):
        return resnet18(weights=None, **kwargs)

    with patch("torchvision.models.resnet18", offline_resnet):
        policy = ACTPolicy(config, stats)
    policy.load_state_dict(torch.load(folder / "policy_last.ckpt", map_location="cpu", weights_only=True))
    return policy.eval()


def snapshots(keys):
    samples = {key: [] for key in keys}
    observed, target = [], []
    for ep in range(60):
        with h5py.File(DATA / f"{ep}.h5", "r") as file:
            x = file["observation.end_position"][:, 0] * 1000
            close = np.flatnonzero(file["action.gripper_command"][:, 0] == 0)[0]
            ticks = [0] + [int(np.flatnonzero(x[:close] >= threshold)[0]) for threshold in (315, 340)]
            observed.append(x[ticks])
            target.append(file["action.end_pos"][ticks, 0] * 1000)
            for key in keys:
                samples[key].append(file[key][ticks])
    tensors = {key: torch.from_numpy(np.concatenate(values)) for key, values in samples.items()}
    return tensors, np.array(observed), np.array(target)


def predict(policy, samples):
    targets = []
    for start in range(0, 60 * len(STAGES), 12):
        batch = {}
        for key in policy.config.input_shapes:
            value = samples[key][start:start + 12].float()
            if key in policy.expected_image_keys:
                value = value.permute(0, 3, 1, 2).contiguous() / 255
            batch[key] = value
        # Each row is an independent observation. A cached action would use an older chunk.
        policy.reset()
        targets.append(policy.select_action(batch)["actions"][:, 0].numpy() * 1000)
    return np.concatenate(targets).reshape(60, len(STAGES))


def metrics(prediction, observed, target):
    error = prediction - target
    return {
        "median_lead_mm": float(np.median(prediction - observed)),
        "behind_count": int(np.count_nonzero(prediction < observed)),
        "mae_mm": float(np.mean(np.abs(error))),
        "median_error_mm": float(np.median(error)),
        "median_abs_error_mm": float(np.median(np.abs(error))),
    }


@torch.inference_mode()
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent_ckpt_dir", type=Path)
    parser.add_argument("child_ckpt_dir", type=Path)
    parser.add_argument("output_json", type=Path)
    args = parser.parse_args()
    torch.set_num_threads(min(4, torch.get_num_threads()))
    baseline = load_policy(args.parent_ckpt_dir)
    samples, observed, target = snapshots(baseline.config.input_shapes)
    parent = predict(baseline, samples)
    child = predict(load_policy(args.child_ckpt_dir), samples)
    report = {"parent_checkpoint": str(args.parent_ckpt_dir), "child_checkpoint": str(args.child_ckpt_dir),
              "training_data": str(DATA), "episodes": len(observed), "stages": {}}
    for i, stage in enumerate(STAGES):
        before = metrics(parent[:, i], observed[:, i], target[:, i])
        after = metrics(child[:, i], observed[:, i], target[:, i])
        report["stages"][stage] = {
            "truth_median_lead_mm": float(np.median(target[:, i] - observed[:, i])),
            "parent": before, "child": after,
            "mae_delta_mm": after["mae_mm"] - before["mae_mm"],
            "mae_improved": after["mae_mm"] < before["mae_mm"],
            "behind_count_delta": after["behind_count"] - before["behind_count"],
        }
    args.output_json.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
