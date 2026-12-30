"""Build guided cam2 labels for an episode-split IL-version1 snapshot.

The optical gate is refitted only on training episodes, separately for the
two recorded layouts. Coordinates are always measured from the same frame.
No observation or target in the ACT data is transformed.
"""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

import cv2
import numpy as np


def _project(data, rows, params):
    # Reproduce mode 2 of the offline geometry audit. Even late camera
    # receipts are clamped to the current observation within that episode.
    clock = data["time"]
    query = data["received"][rows] - params[9] * .001
    a = np.clip(clock.searchsorted(query, side="right") - 1, rows - data["tick"][rows], rows)
    b = np.minimum(a + 1, rows)
    t = np.clip((query - clock[a]) / np.maximum(clock[b] - clock[a], 1e-9), 0, 1)[:, None]

    def point(i):
        return data["xyz"][i] + data["rotation"][i] @ params[6:9]

    hand = (1 - t) * point(a) + t * point(b)
    pixel = (hand @ cv2.Rodrigues(params[:3])[0].T + params[3:6]) @ data["K"].T
    if not np.isfinite(pixel).all() or (pixel[:, 2] <= 0).any():
        raise ValueError("Invalid cam2 projection")
    return pixel[:, :2] / pixel[:, 2:3]


def _fit(folder):
    """Called in the system SciPy interpreter without ACT or robot libraries."""
    from scipy.optimize import least_squares

    with np.load(folder / "poses.npz", allow_pickle=False) as contents:
        data = dict(contents)
    episode = data["episode"]
    estimates = np.full((len(episode), 2), np.nan)
    fits = []
    if np.any(np.diff(data["time"]) <= 0):
        raise ValueError("Expected increasing episode-local observation times")
    # The layout break was identified in the previous offline camera audit.
    for start, stop in ((0, 130), (130, 150)):
        layout = (episode >= start) & (episode < stop)
        for fold in range(5):
            same_fold = episode % 5 == fold
            target = np.flatnonzero(layout & same_fold)
            if not len(target):
                continue
            available = layout & ~same_fold & data["train"] & data["valid"]
            rows = np.flatnonzero(available)[::3]
            if len(rows) < 50:
                raise ValueError(f"Insufficient train points for layout {start} fold {fold}")
            centers = data["hand"][rows]
            offset = np.array([0., 0., 220.])
            ok, r, t = cv2.solvePnP(data["xyz"][rows] + data["rotation"][rows] @ offset,
                                    centers, data["K"], None, flags=cv2.SOLVEPNP_ITERATIVE)
            if not ok:
                raise ValueError("Failed to initialize cam2 fit")
            init = np.r_[r.ravel(), t.ravel(), offset, 30.]
            lower = np.r_[[-np.inf] * 6, -150, -140, 75, 0]
            upper = np.r_[[np.inf] * 6, 150, 140, 380, 100]

            def error(params):
                return (_project(data, rows, params) - centers).ravel()

            fit = least_squares(error, init, bounds=(lower, upper), x_scale="jac",
                                loss="soft_l1", f_scale=1.25, max_nfev=180)
            if not fit.success or not np.isfinite(fit.x).all():
                raise ValueError(f"Failed to fit layout {start} fold {fold}: {fit.message}")
            estimates[target] = _project(data, target, fit.x)
            fits.append(dict(layout_start=start, held_out_fold=fold,
                             fit_episodes=np.unique(episode[rows]).tolist(), fit_points=len(rows),
                             params=fit.x.tolist()))
    if not np.isfinite(estimates).all():
        raise ValueError("Missing projections")
    np.save(folder / "estimates.npy", estimates, allow_pickle=False)
    (folder / "fits.json").write_text(json.dumps(fits, allow_nan=False))


def _initial_handle(rgb):
    from .guided_detection import recover_handle
    from .handle_labels import _handle

    anchor = _handle(rgb)
    if anchor is not None:
        return anchor, False
    # Three right-hand episodes have a thin red bridge in frame zero.
    # Check uniqueness after the existing 3x3 opening, never look ahead.
    h, s, v = cv2.split(cv2.cvtColor(rgb[144:221], cv2.COLOR_RGB2HSV))
    mask = ((h <= 10) | (h >= 168)) & (s >= 85) & (v >= 54)
    opened = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    _, _, boxes, centers = cv2.connectedComponentsWithStats(opened)
    candidates = centers[1:][boxes[1:, -1] >= 80]
    if len(candidates) != 1:
        raise ValueError("Missing unique initial red handle")
    anchor = recover_handle(rgb, candidates[0] + (0, 144))
    if anchor is None:
        raise ValueError("Unreliable initial red handle after opening")
    return anchor, True


def _detect(images, part, n):
    from .handle_labels import _fingertips, _handle, SCALE

    anchor, recovered = _initial_handle(images[0])
    for tick in range(n):
        rgb = images[tick]
        point = anchor if tick == 0 else _handle(rgb, anchor)
        if point is None:
            continue
        part["uv_valid"][tick] = True
        part["uv"][tick] = point / SCALE
        hand = _fingertips(rgb)
        if hand is not None:
            part["delta_valid"][tick] = True
            part["delta"][tick] = (point - hand) / SCALE
    return recovered


def _geometry(arm, raw, timing, n, ep, part, train):
    from .handle_labels import SCALE

    q = np.asarray(raw["q_0"][:n], dtype=np.float64)
    stamps = np.asarray([(row["robot_observed_host_s"], row["camera"]["cam2"]["received_host_s"])
                         for row in timing[:n]], dtype=np.float64)
    if (len(stamps) != n or q.shape != (n, 6) or not np.isfinite(q).all() or not np.isfinite(stamps).all()
            or np.any(np.diff(stamps[:, 0]) <= 0) or np.any(np.diff(stamps[:, 1]) < 0)):
        raise ValueError(f"Invalid timing or measured joints in episode {ep}")
    # Independent time origins avoid relying on monotonic clocks across recordings.
    stamps -= stamps[0, 0]
    stamps += ep * 120.
    fk = [arm._fk(angles)[:2] for angles in np.deg2rad(q)]
    return dict(episode=np.full(n, ep, np.int32), tick=np.arange(n), time=stamps[:, 0],
                received=stamps[:, 1], xyz=np.stack([pose[0] for pose in fk]) * 1000,
                rotation=np.stack([pose[1] for pose in fk]), train=np.full(n, ep in train, bool),
                hand=(part["uv"][:n] - part["delta"][:n]).astype(np.float64) * SCALE,
                valid=part["delta_valid"][:n].copy())


def _solve(folder, poses, K, train):
    data = {key: np.concatenate([pose[key] for pose in poses]) for key in poses[0]}
    np.savez(folder / "poses.npz", K=K, **data)
    # Same split of Python environments as the preceding geometry audit.
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    subprocess.run(["/usr/bin/python3", "-I", "-B", str(Path(__file__).resolve()), "--fit", str(folder)],
                   check=True, env=env)
    fits = json.loads((folder / "fits.json").read_bytes())
    for fit in fits:
        if any(ep not in train or ep % 5 == fit["held_out_fold"] for ep in fit["fit_episodes"]):
            raise ValueError("Fit contains validation or target-fold episodes")
    estimates = np.load(folder / "estimates.npy", allow_pickle=False)
    cuts = np.cumsum([len(p["tick"]) for p in poses])[:-1]
    return np.split(estimates, cuts), fits


def generate(source_run: Path, raw_root: Path, processed: Path, train_ids: list[int], output_dir: Path):
    """Write labels.npz in original episode order plus coverage and fold provenance."""
    import h5py
    from . import guided_labels as gl, guided_projection as gp
    from .joint_teleop import Indy7Kinematics

    started = monotonic()
    source_run, raw_root, processed, out = map(Path, (source_run, raw_root, processed, output_dir))
    out.mkdir(parents=True, exist_ok=True)
    names = ("labels.npz", "coverage.json")
    if any((out / name).exists() for name in names):
        raise FileExistsError(f"Refusing to replace labels in {out}")

    manifest_bytes = (source_run / "source_manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    entries = manifest["episodes"]
    size = len(entries)
    expected = {60: gl.HASHES[gl.SOURCE / "source_manifest.json"],
                150: "e9edde908028e1b1550e03e01b189e262ada035811a5b6723477c05273daa23e"}
    if (manifest["dataset_id"] != gl.DATASET_ID or sha256(manifest_bytes).hexdigest() != expected.get(size)
            or gl._sha(gl.ORIGINAL) != gl.HASHES[gl.ORIGINAL]):
        raise ValueError("Unexpected episode or original optical label snapshot")
    train = set(map(int, train_ids))
    if len(train) != len(train_ids) or not train or not train < set(range(size)):
        raise ValueError("Expected disjoint, nonempty train and validation episode lists")
    if (source_run / "split.json").exists():
        if sorted(train) != json.loads((source_run / "split.json").read_bytes())["train"]:
            raise ValueError("Projection split disagrees with frozen split")
    mdh = gp._ROOT / gp._MDH
    if gl._sha(mdh) != gp._HASHES[gp._MDH]:
        raise ValueError("Unexpected kinematic parameters")
    machine = json.loads(mdh.read_bytes())
    arm = Indy7Kinematics(machine["get_kinematics_params"]["mdh"], machine["get_safety_limits"])
    offsets = np.cumsum([0] + [item["frames"] for item in entries])
    total = int(offsets[-1])
    cv2.setNumThreads(1)
    # The old 60 optical labels use only per-episode RGB. Deliberately ignore
    # the old fitted FK parameters, weights, masks and projections.
    with np.load(gl.ORIGINAL, allow_pickle=False) as original:
        old = {key: np.zeros((total, *value.shape[1:]), value.dtype) for key, value in original.items()}
        for key, value in original.items():
            old[key][:offsets[60]] = value

    def section(arrays, ep):
        return {k: v[offsets[ep]:offsets[ep+1]] for k, v in arrays.items()}

    poses, anchors = [], []
    for ep, entry in enumerate(entries):
        part = section(old, ep)
        count = entry["frames"]
        timing = json.loads((raw_root / entry["timing"]).read_bytes())["frames"]
        with h5py.File(raw_root / entry["hdf5"], "r") as raw:
            close = int(np.flatnonzero(raw["gripper_command_0"][:, 0] == 0)[0]) + 1
            intrinsics = raw["images.intrinsics.cam2"][:].astype(np.float64)
            if ep == 0:
                K = intrinsics
            if not np.array_equal(K, intrinsics):
                raise ValueError(f"Unexpected cam2 intrinsics in episode {ep}")
            if ep >= 60:
                part["episode"][:] = ep
                part["frame"][:] = np.arange(count)
                if _detect(raw["images.rgb.cam2"], part, close):
                    anchors.append(ep)
            if (not np.all(part["episode"] == ep) or not np.array_equal(part["frame"], np.arange(count))
                    or not part["delta_valid"][:close].any()):
                raise ValueError(f"Misaligned or empty optical labels in episode {ep}")
            poses.append(_geometry(arm, raw, timing, close, ep, part, train))
        if ep % 30 == 29:
            print(f"Optical candidates and FK {ep + 1}/{size}", flush=True)

    new = {key: value.copy() for key, value in old.items()}
    for key in ("uv", "delta"):
        new[key + "_reason"] = np.zeros(total, np.uint8)
        new[key + "_weight"] = np.zeros(total, np.float32)
    new["fk_residual_px"] = np.full(total, -1, np.float32)
    remain = np.full(total, -1, np.int32)
    early = np.zeros(total, bool)

    with TemporaryDirectory(dir=out) as tmp:
        folder = Path(tmp)
        projections, fits = _solve(folder, poses, K, train)
        for ep, (entry, projection) in enumerate(zip(entries, projections, strict=True)):
            part = section(new, ep)
            timing = json.loads((raw_root / entry["timing"]).read_bytes())["frames"]
            # Use the same pixel tests, weak labels and confidence limits as
            # guided_labels. Substitute only this split's offline projection.
            with (h5py.File(raw_root / entry["hdf5"], "r") as raw,
                  h5py.File(processed / f"{ep}.h5", "r") as staged,
                  patch.object(gl, "project_episode", return_value=projection)):
                n, x = gl._episode(part, raw, staged, timing)
            if ep in anchors:
                # The independently recovered first red point served as anchor.
                old["uv_valid"][offsets[ep]] = False
                part["uv_reason"][0] = gl.UV_REASONS.index("red_opening")
                part["uv_weight"][0] = .5
                part["delta_weight"][0] = min(.5, part["delta_weight"][0])
            if len(projection) != n or not part["delta_valid"][:n].any():
                raise ValueError(f"No reliable relative labels in episode {ep}")
            rows = slice(offsets[ep], offsets[ep] + n)
            remain[rows] = np.arange(n - 1, -1, -1)
            early[rows] = (x >= 315) & (x < 345)
            if ep % 30 == 29:
                print(f"FK checked labels {ep + 1}/{size}", flush=True)

        for key in ("uv", "delta"):
            weight = new[key + "_weight"]
            if (not np.array_equal(weight > 0, new[key + "_valid"]) or np.any(weight[remain < 0])
                    or np.any((weight < 0) | (weight > 1)) or np.any(new[key][weight == 0])):
                raise ValueError(f"Inconsistent masks for {key}")
        if np.any(new["delta_weight"] > new["uv_weight"]):
            raise ValueError("Pair weight exceeds handle weight")
        artifact = folder / names[0]
        np.savez_compressed(artifact, **new)
        with np.load(artifact, allow_pickle=False) as saved:
            for key, values in new.items():
                if not np.array_equal(saved[key], values) or not np.isfinite(values).all():
                    raise ValueError(f"Invalid serialized labels for {key}")

        mask = np.isin(new["episode"], sorted(train))
        stages = dict(all=np.ones(total, bool), through_first_close=remain >= 0,
                      tcp_x_315_to_345_mm=early, last_30_before_close=(remain > 0) & (remain <= 30),
                      first_close=remain == 0, after_first_close=remain < 0,
                      train=mask, validation=~mask)
        for start in range(0, size, 30):
            stages[f"preclose_{start}_{start+29}"] = (new["episode"] // 30 == start // 30) & (remain >= 0)
        if size == 150:
            stages["preclose_130_149"] = (new["episode"] >= 130) & (remain >= 0)
        report = dict(dataset_id=gl.DATASET_ID, source=str(source_run), raw=str(raw_root), processed=str(processed),
                      source_manifest_sha256=expected[size], original_60_sha256=gl.HASHES[gl.ORIGINAL],
                      labels_sha256=gl._sha(artifact), elapsed_s=monotonic()-started,
                      train=sorted(train), validation=sorted(set(range(size)) - train),
                      method="cam2 optical labels and FK mode 2 gate. Same guided weights. "
                             "Training episodes only, exclude target fold (episode % 5) per recorded layout.",
                      camera_K=K.tolist(), kinematics_sha256=gl._sha(mdh),
                      fits=fits, recovered_initial_handles=anchors,
                      code_sha256={name: gl._sha(Path(__file__).with_name(name)) for name in
                                   ("series_labels.py", "guided_labels.py", "guided_detection.py",
                                    "handle_labels.py", "joint_teleop.py")},
                      reason_codes=dict(uv=dict(enumerate(gl.UV_REASONS)), delta=dict(enumerate(gl.DELTA_REASONS))),
                      coverage={k: gl._coverage(old, new, v) for k, v in stages.items()})
        (folder / names[1]).write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        for name in names:
            (folder / name).chmod(0o444)
            os.link(folder / name, out / name)
    return report


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--fit":
        raise SystemExit("Invoke generate() from the guided series driver")
    _fit(Path(sys.argv[2]))
