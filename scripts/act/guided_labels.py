"""Generate optional confidence-weighted IL-version1 labels offline from the 60-episode snapshot.

Run from the project root with .venv_act/bin/python -B -m scripts.act.guided_labels.
The coordinates are measured in cam2. Kinematic projection gates evidence but supplies no targets.
"""
import argparse
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import h5py
import numpy as np

from .guided_detection import recover_handle, silhouettes
from .guided_projection import project_episode, provenance
from .handle_experiment import DATA, DATASET_ID, RUNS, SOURCE
from .handle_labels import SCALE, _fingertips


ORIGINAL = RUNS.parent / "handle-ab/labels-60.npz"
OUTPUT = RUNS.parent / "handle-guided"
HASHES = {
    ORIGINAL: "48bee7b2f4b03eec4fcaa3530e7b465a948cf97b46d84d158ea2f187426a804a",
    SOURCE / "source_manifest.json": "948f778874d4c54b5e3a9891dec534917b8c1002401d01662331e065e80cb354",
    SOURCE / "source_files.json": "d132ddc2c9e06f5c13f31a488e6e908d086c88b7698f0d512f9dda3a070c6809",
    SOURCE / "splits.tsv": "84de49f8aec6ee5e144d97064aed493fa8a54941961826add3a0fe2d2906909d",
}
UV_REASONS = ("after_first_close", "original", "red_opening", "no_unique_handle")
DELTA_REASONS = (
    "after_first_close", "original", "lower_four_tips", "above_bar_four_tips",
    "original_detector_with_recovered_handle", "no_handle", "partial_at_border",
    "possible_bar_overlap", "no_four_tip_evidence", "threshold_disagreement",
    "single_threshold_only", "fk_mismatch",
)


def _sha(path):
    return sha256(path.read_bytes()).hexdigest()


def _measure(rgb, uv, projection, retry_original):
    if retry_original:
        hand = _fingertips(rgb)
        if hand is not None:
            return hand, "original_detector_with_recovered_handle"
    x, y = projection
    # Near the bottom border the full four-tip pattern is often clipped.
    if x < 36 or x > 603 or y < 10 or y > 469:
        return None, "partial_at_border"
    lower = y >= 350
    hand, votes = silhouettes(rgb, uv, lower)
    if votes < 0:
        return None, "threshold_disagreement"
    if votes == 1:
        return None, "single_threshold_only"
    if hand is not None:
        return hand, "lower_four_tips" if lower else "above_bar_four_tips"
    if abs(x - uv[0]) <= 76 and abs(y - uv[1]) <= 20:
        return None, "possible_bar_overlap"
    return None, "no_four_tip_evidence"


def _episode(part, raw, staged, timing):
    ep = int(part["episode"][0])
    images = raw["images.rgb.cam2"]
    trained = staged["observation.images.rgb.cam2"]
    grip = raw["gripper_command_0"][:, 0]
    count = len(part["frame"])
    if (images.shape != (count, 480, 640, 3) or trained.shape != (count, 224, 224, 3)
            or len(timing) != count or len(grip) != count or grip[0] != 1
            or not np.array_equal(grip, staged["action.gripper_command"][:, 0])):
        raise ValueError(f"Unexpected image, timing or gripper sequence at episode {ep}")
    # The observation at the first close precedes the command. No later rows are labeled.
    n = int(np.flatnonzero(grip == 0)[0]) + 1
    if part["uv_valid"][n:].any() or part["delta_valid"][n:].any() or not part["uv_valid"][0]:
        raise ValueError(f"Original labels violate the pre-grasp boundary at episode {ep}")
    joints = raw["q_0"][:n]
    if not np.allclose(np.deg2rad(joints), staged["observation.qpos"][:n]):
        raise ValueError(f"Staged joint mismatch at episode {ep}")
    times = np.array([(f["robot_observed_host_s"], f["camera"]["cam2"]["received_host_s"])
                      for f in timing[:n]], dtype=np.float64)
    projections = project_episode(ep, joints, times[:, 0], times[:, 1], raw["images.intrinsics.cam2"][()])
    anchor = part["uv"][0] * SCALE
    for i, projection in enumerate(projections):
        saved = part["delta_valid"][i]
        if not saved or i in (0, n - 1):
            rgb = images[i]
            if not np.array_equal(cv2.resize(rgb, (224, 224)), trained[i]):
                raise ValueError(f"Raw and staged cam2 mismatch at {ep=}, {i=}")
        observed = part["uv_valid"][i]
        if observed:
            uv = part["uv"][i] * SCALE
            part["uv_reason"][i] = UV_REASONS.index("original")
            part["uv_weight"][i] = 1
        else:
            uv = recover_handle(rgb, anchor)
            if uv is None:
                part["uv_reason"][i] = UV_REASONS.index("no_unique_handle")
                part["delta_reason"][i] = DELTA_REASONS.index("no_handle")
                continue
            part["uv"][i] = uv / SCALE
            part["uv_valid"][i] = True
            part["uv_reason"][i] = UV_REASONS.index("red_opening")
            part["uv_weight"][i] = .5
        if saved:
            hand = uv - part["delta"][i] * SCALE
            reason = "original"
        else:
            hand, reason = _measure(rgb, uv, projection, not observed)
        if hand is not None:
            residual = np.linalg.norm(hand - projection)
            part["fk_residual_px"][i] = residual
            if residual > 8:
                part["delta"][i] = 0
                part["delta_valid"][i] = False
                reason = "fk_mismatch"
            else:
                if not saved:
                    part["delta"][i] = (uv - hand) / SCALE
                part["delta_valid"][i] = True
                weight = min(part["uv_weight"][i], 1 if saved else .75)
                part["delta_weight"][i] = weight if residual <= 5 else weight * .5
        part["delta_reason"][i] = DELTA_REASONS.index(reason)
    return n, raw["p_0"][:n, 0]


def _coverage(old, new, mask):
    report = {"rows": int(mask.sum())}
    for key, reasons in (("uv", UV_REASONS), ("delta", DELTA_REASONS)):
        valid = new[key + "_valid"] & mask
        was = old[key + "_valid"] & mask
        report[key] = {
            "before": int(was.sum()), "after": int(valid.sum()),
            "recovered": int((valid & ~was).sum()), "rejected": int((was & ~valid).sum()),
            "weight_sum": float(new[key + "_weight"][valid].sum()),
            "reasons": {reasons[i]: int(count) for i, count in
                        zip(*np.unique(new[key + "_reason"][mask], return_counts=True))},
        }
    residual = new["fk_residual_px"][new["delta_valid"] & mask]
    if len(residual):
        report["accepted_fk_residual_px_p50_p95_max"] = np.percentile(residual, [50, 95, 100]).tolist()
    return report


def prepare():
    for path, expected in HASHES.items():
        if _sha(path) != expected:
            raise ValueError(f"Snapshot SHA-256 mismatch for {path}")
    config = json.loads((SOURCE / "run.json").read_bytes())
    manifest = json.loads((SOURCE / "source_manifest.json").read_bytes())
    files = json.loads((SOURCE / "source_files.json").read_bytes())
    root = Path(config["dataset_root"])
    with (SOURCE / "splits.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    if (config["dataset_id"] != manifest["dataset_id"] or DATASET_ID != manifest["dataset_id"]
            or config["source_manifest_sha256"] != HASHES[SOURCE / "source_manifest.json"]
            or config["episodes"]["train"] != list(range(60)) or len(rows) != 60):
        raise ValueError("Expected original d8972519492c training snapshot")
    with np.load(ORIGINAL, allow_pickle=False) as saved:
        old = dict(saved)
    new = {k: v.copy() for k, v in old.items()}
    size = len(old["frame"])
    for key in ("uv", "delta"):
        new[key + "_reason"] = np.zeros(size, np.uint8)
        new[key + "_weight"] = np.zeros(size, np.float32)
    new["fk_residual_px"] = np.full(size, -1, np.float32)
    to_close = np.full(size, -1, np.int32)
    early = np.zeros(size, bool)
    start = 0
    for ep, row in enumerate(rows):
        entry = manifest["episodes"][ep]
        count = int(row["frames"])
        section = slice(start, start + count)
        if (entry["episode"] != ep or int(row["source_episode"]) != ep or int(row["staged_episode"]) != ep
                or entry["hdf5"] != row["source_hdf5"] or entry["frames"] != count
                or not np.all(old["episode"][section] == ep)
                or not np.array_equal(old["frame"][section], np.arange(count))):
            raise ValueError(f"Source, stage and labels disagree at episode {ep}")
        for rel in (entry["hdf5"], entry["timing"]):
            stat = (root / rel).stat()
            if files[rel] != [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]:
                raise ValueError(f"Source changed since snapshot at {rel}")
        part = {k: v[section] for k, v in new.items()}
        timing = json.loads((root / entry["timing"]).read_bytes())["frames"]
        with h5py.File(root / entry["hdf5"], "r") as raw, h5py.File(DATA / f"{ep}.h5", "r") as staged:
            n, x = _episode(part, raw, staged, timing)
        to_close[start:start+n] = np.arange(n-1, -1, -1)
        early[start:start+n] = (x >= 315) & (x < 345)
        start += count
    if start != size or size != 91079 or np.count_nonzero(to_close >= 0) != 20905:
        raise ValueError("Unexpected number of rows or pre-grasp frames")
    stages = {
        "all": np.ones(size, bool), "through_first_close": to_close >= 0,
        "tcp_x_315_to_345_mm": early, "last_30_before_close": (to_close > 0) & (to_close <= 30),
        "last_21_before_close": (to_close > 0) & (to_close <= 21),
        "first_close": to_close == 0, "after_first_close": to_close < 0,
    }
    report = {
        "dataset_id": DATASET_ID, "source": str(SOURCE), "original": str(ORIGINAL),
        "snapshot_sha256": {p.name: v for p, v in HASHES.items()},
        "code_sha256": {name: _sha(Path(__file__).with_name(name)) for name in
                        ("guided_labels.py", "guided_projection.py", "guided_detection.py", "handle_labels.py")},
        "projection": provenance(),
        "reason_codes": {"uv": dict(enumerate(UV_REASONS)), "delta": dict(enumerate(DELTA_REASONS))},
        "supervision": {
            "units": "cam2 raw pixels divided by [639,479]. Delta = handle minus mean four fingertips.",
            "uv": "original 1, red opening with original tests and <=5 px anchor distance 0.5",
            "delta": "min(uv weight, original 1 or recovered 0.75). Half above 5 px FK residual, reject above 8.",
            "visual_recovery": ">=2 thresholds, <=3 px spread. Lower [80,84,86] or above bar [95,100,105].",
            "limits": "No FK targets. Border and overlap flags are hypotheses. Residual -1 means no accepted candidate for comparison.",
            "scope": "First close tick included. Stage subsets overlap. Early interval includes 315 and excludes 345 mm.",
        },
        "coverage": {k: _coverage(old, new, m) for k, m in stages.items()},
    }
    return new, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    out = parser.parse_args().output_dir
    out.mkdir(parents=True, exist_ok=True)
    names = ("labels-60.npz", "coverage.json")
    if any((out / name).exists() for name in names):
        parser.error("Choose a new output directory. Existing artifacts will not be replaced.")
    cv2.setNumThreads(1)
    labels, report = prepare()
    with TemporaryDirectory(dir=out) as tmp:
        artifact = Path(tmp) / names[0]
        np.savez_compressed(artifact, **labels)
        with np.load(artifact, allow_pickle=False) as check:
            for key, values in labels.items():
                if not np.array_equal(values, check[key]) or not np.isfinite(values).all():
                    raise ValueError(f"Invalid serialized array {key}")
            for key in ("uv", "delta"):
                weight = check[key + "_weight"]
                if (not np.array_equal(weight > 0, check[key + "_valid"])
                        or np.any((weight < 0) | (weight > 1)) or np.any(check[key][weight == 0])):
                    raise ValueError(f"Inconsistent weights for {key}")
            if np.any(check["delta_weight"] > check["uv_weight"]):
                raise ValueError("Relative labels require both visual observations")
        report["labels_sha256"] = _sha(artifact)
        (Path(tmp) / names[1]).write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        for name in names:
            os.link(Path(tmp) / name, out / name)
    print(out, report["labels_sha256"], report["coverage"]["through_first_close"])


if __name__ == "__main__":
    main()
