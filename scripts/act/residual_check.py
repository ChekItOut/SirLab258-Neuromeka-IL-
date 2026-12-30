"""Pre-training audit of v8-b composition and reference continuity on unseen episodes.

Replay the frozen v8-a phase predictor as a proxy, not as an initialization.
Teacher poses are used only after querying the base and only to test inversion.
"""
from pathlib import Path
import sys

import h5py
import numpy as np
import torch

from nrmk_il.helper.utils import decode_6d_action_head
from .pose_residual import install_residual, compose, as_columns, POS_UNIT, ROT_UNIT
from .reference_route import CAMERA, select, same_layout
from .series_eval import _load, _batch, _infer, _targets, BATCH
from .series_gate import check_series_gate
from .series_snapshot import read, write
from .task_history import episode_history


def angle(R):
    skew = torch.stack((R[..., 2, 1]-R[..., 1, 2], R[..., 0, 2]-R[..., 2, 0],
                        R[..., 1, 0]-R[..., 0, 1]), -1)
    return torch.rad2deg(torch.atan2(torch.linalg.vector_norm(skew, dim=-1),
                                    R.diagonal(dim1=-2, dim2=-1).sum(-1)-1))


def summarize(t):
    values = torch.cat(t).cpu().numpy()
    if not np.isfinite(values).all():
        raise ValueError("nonfinite v8-b probe")
    return dict(p50=float(np.median(values)), p95=float(np.percentile(values, 95)), max=float(values.max()))


@torch.inference_mode()
def audit(v8, out):
    v8, out = Path(v8), Path(out)
    cfg = read(v8 / "model1/run.json")
    bundle = (v8 / "model1" / cfg["model_id"]).resolve(strict=True)
    check_series_gate(bundle)
    policy = _load(bundle, True, "cuda")
    residual = install_residual(policy, out)
    ref = policy.model.path_reference
    keys = ref.keys.cpu().numpy()
    stats = policy.normalize_targets.buffer_action_end_pos
    ids = cfg["episodes"]["validation"]
    inputs = np.load(v8 / "route-inputs.npy", allow_pickle=False)
    data = {key: [] for key in ("base_first_mm", "base_last_mm", "base_first_deg", "base_last_deg",
                                "recorded_mm", "xyz_roundtrip_mm", "rotation_roundtrip_deg")}
    frames = slots = 0
    for ep in ids:
        with h5py.File(Path(cfg["snapshot"]) / "processed" / f"{ep}.h5") as file:
            rgb = file[CAMERA][0]
            i = select(rgb, keys)
            if i < 0 or cfg["episodes"]["train"][i] in ids:
                raise ValueError("Unexpected selection for validation episode")
            aligned = same_layout(rgb, keys[i])
            if not np.array_equal(inputs[ep], [i, aligned]):
                raise ValueError("Route mismatch")
            history = torch.as_tensor(episode_history(file), device="cuda")
            rotation = torch.as_tensor(file["observation.end_orientation"][:, 0], device="cuda")
            positions, orientations = [], []
            n = len(history)
            frames += n
            for start in range(0, n, BATCH):
                stop = min(start+BATCH, n)
                policy.model.task_context.set_history(history[start:stop])
                residual.set_rotation(rotation[start:stop])
                ref.set_route([i]*(stop-start), [aligned]*(stop-start))
                _infer(policy, _batch(file, policy.config, start, stop, "cuda"))
                xyz, R = residual.last_base
                positions.append(xyz)
                orientations.append(R)
            base, rot = torch.cat(positions), torch.cat(orientations)
            # No query ground truth before this point.
            target = _targets(file, policy.config, "cuda")
            truth = target["action.end_pos"]
            Rt = target["action.end_ori"].reshape(n, 20, 3, 3)
            g = target["action.gripper_command"]
            raw = torch.cat(((truth-base)/POS_UNIT, (as_columns(rot.transpose(-1,-2) @ Rt)
                             - residual.identity)/ROT_UNIT, g), dim=-1)
            absolute = compose(raw, base, rot, stats["mean"], stats["std"], residual.identity)
            restored = decode_6d_action_head(absolute[..., :9], num_robots=1)
            pos = policy.unnormalize_outputs({"action.end_pos": restored[..., :3]})["action.end_pos"]
            mask = ~target["is_pad"]
            slots += int(mask.sum())
            if not torch.equal(g, absolute[..., 9:]):
                raise ValueError("Gripper was altered")
            data["xyz_roundtrip_mm"].append(torch.linalg.vector_norm(pos-truth, dim=-1)[mask]*1000)
            err = angle(Rt.transpose(-1,-2) @ restored[..., 3:].reshape_as(rot))
            data["rotation_roundtrip_deg"].append(err[mask])
            for k, label in ((0, "first"), (-1, "last")):
                data[f"base_{label}_mm"].append(torch.linalg.vector_norm(base[1:,k]-base[:-1,k], dim=-1)*1000)
                data[f"base_{label}_deg"].append(angle(rot[1:, k].transpose(-1,-2) @ rot[:-1, k]))
            data["recorded_mm"].append(torch.linalg.vector_norm(torch.diff(truth[:, 0], dim=0),dim=-1)*1000)
    result = dict(stage_estimator=str(bundle), validation=ids, frames=frames, valid_slots=slots,
                  **{k: summarize(v) for k, v in data.items()})
    if (frames != cfg["validation_frames"] or result["xyz_roundtrip_mm"]["max"] > .001
            or result["rotation_roundtrip_deg"]["max"] > .001):
        raise ValueError(result)
    write(out / "composition-check.json", result)
    print(result)


if __name__ == "__main__":
    audit(*sys.argv[1:])
