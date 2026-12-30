"""Build v8-b's relative 20-slot TCP bases from the same v8-a training rows.

The frozen bank is independent of any query. All temporal smoothing is confined
to each *other* archived reference, never to the query state or the ACT labels.
"""

import argparse
from pathlib import Path

import numpy as np

from .reference_bank import GRID, ROWS, _columns, _digest
from .series_snapshot import identity, read, write
from .task_labels import STAGES


FORMAT = "act-relative-chunk-bank-v1"
SLOTS = 20
DIM = 9
BANK_SHAPE = (ROWS, len(STAGES), GRID, SLOTS, DIM)
TICK_WEIGHT = 9.
GRID_WEIGHT = 1.
SOFT_STEP_M = .005
REWEIGHT_LIMIT = 12


def _trajectory(progress, values, start, end):
    """Fit a piecewise linear curve, with both ends fixed across phase joins.

    For alignment matrix P, recorded relative chunks D, and grid points G:
        min ||P G - D||² + 9 ||diff(P G)||² + ||diff(G)||².
    Equal-progress samples share a row of P, so pauses cannot flip between
    different reference times. The second penalty regularizes unused knots.
    """
    if (len(progress) < 2 or progress[0] != 0 or progress[-1] != 1
            or not np.isfinite(progress).all() or (np.diff(progress) < 0).any()):
        raise ValueError("Invalid phase progress")
    grid = np.arange(GRID)
    p = np.maximum(0., 1. - np.abs(progress[:, None].astype(float)*(GRID-1) - grid))
    dp = np.diff(p, axis=0)
    dk = np.diff(np.eye(GRID), axis=0)
    fixed = p.T @ p + GRID_WEIGHT * (dk.T @ dk)
    data = p.T @ values.reshape(len(p), -1)
    ends = np.stack((start, end)).reshape(2, -1)
    # Short holds can compress many reference times into one progress bin.
    # Increase only the local smoothness cost around those high-slope ticks.
    # This tuning scale applies to offline features, never a robot command.
    penalty = np.full(len(dp), TICK_WEIGHT)
    for _ in range(1 + REWEIGHT_LIMIT):
        system = fixed + dp.T @ (penalty[:, None] * dp)
        rhs = data - system[:, [0, -1]] @ ends
        mid = np.linalg.solve(system[1:-1, 1:-1], rhs[1:-1])
        curve = np.vstack((ends[0], mid, ends[1]))
        delta = (dp @ curve).reshape(-1, SLOTS, DIM)[..., :3]
        peak = np.linalg.norm(delta, axis=-1).max(axis=-1)
        if peak.max() <= 1.2 * SOFT_STEP_M:
            break
        penalty *= np.maximum(1., peak / SOFT_STEP_M)**2
    return curve.reshape(GRID, SLOTS, DIM)


def _orthogonalize(v):
    """Return two axes of a proper rotation in the deployed 6D convention."""
    x, y = v[..., :3], v[..., 3:]
    xlen = np.linalg.norm(x, axis=-1, keepdims=True)
    z = np.cross(x, y)
    zlen = np.linalg.norm(z, axis=-1, keepdims=True)
    if min(xlen.min(), zlen.min()) < 1e-4:
        raise ValueError("Degenerate relative rotation")
    x = x / xlen
    return np.concatenate((x, np.cross(z/zlen, x)), axis=-1)


def _relative(xyz, orientation, target, rotation):
    """Translation in the base frame, relative rotation in the observed TCP frame."""
    n = len(xyz)
    for a in (xyz, target):
        if a.shape != (n, 3) or not np.isfinite(a).all() or np.max(np.abs(a)) > 2:
            raise ValueError("Expected finite TCP positions in metres")
    for a in (orientation, rotation):
        if (a.shape != (n, 3, 3) or not np.isfinite(a).all()
                or np.max(np.abs(a.swapaxes(-1, -2) @ a - np.eye(3))) > 1e-4
                or np.min(np.linalg.det(a)) < .9999):
            raise ValueError("Invalid TCP rotation")
    index = np.minimum(np.arange(n)[:, None] + np.arange(SLOTS), n-1)
    position = target[index] - xyz[:, None]
    relative = orientation[:, None].swapaxes(-1, -2) @ rotation[index]
    return np.concatenate((position, _columns(relative)), axis=-1)


def episode_table(stage, progress, xyz, orientation, target, rotation):
    n = len(stage)
    if (n < SLOTS or len(xyz) != n or stage.shape != (n,) or progress.shape != (n,)
            or not np.issubdtype(stage.dtype, np.integer) or (stage[1:] < stage[:-1]).any()
            or not np.isin(stage, np.arange(len(STAGES))).all()):
        raise ValueError("Invalid phase sequence")
    phases, starts = np.unique(stage, return_index=True)
    if set(STAGES) - {STAGES[j] for j in phases} - {"align", "inner", "transfer"}:
        raise ValueError("Missing required phase")
    values = _relative(xyz, orientation, target, rotation)
    table = np.zeros(BANK_SHAPE[1:], np.float32)
    first = values[0]
    for phase, start, stop in zip(phases, starts, np.r_[starts[1:], n], strict=True):
        p = progress[start:stop]
        if STAGES[phase] == "complete":
            if not (p == 1).all():
                raise ValueError("Invalid terminal hold")
            # The last observed/target offset is constant for all slots and all progress.
            curve = np.broadcast_to(values[-1], (GRID, SLOTS, DIM)).copy()
        else:
            # Adjacent phases share the same half-tick boundary in relative space.
            # The terminal seam is folded into the completed hold.
            last = (values[-1] if stage[stop] == phases[-1]
                    else .5 * (values[stop-1] + values[stop]))
            curve = _trajectory(p, values[start:stop], first, last)
            first = last
        curve[..., 3:] = _orthogonalize(curve[..., 3:]) - _columns(np.eye(3))
        table[phase] = curve
    if (not np.isfinite(table).all()
            or not np.array_equal(table[phases[:-1], -1], table[phases[1:], 0])):
        raise ValueError("Invalid or discontinuous residual reference")
    return table


def continuity(table, stage, progress):
    """Reference-only replay at recorded progress. Not a test of the trained policy."""
    s = progress.astype(float) * (GRID-1)
    a = np.minimum(s.astype(int), GRID-2)
    w = (s-a)[:, None, None]
    frames = table[stage, a]*(1-w) + table[stage, a+1]*w
    diff = np.diff(frames, axis=0)
    seam = stage[1:] != stage[:-1]
    millimetres = 1000 * np.linalg.norm(diff[..., :3], axis=-1)
    # Measure physical angles after restoring the two columns and orthogonalizing.
    cols = _orthogonalize(frames[..., 3:] + _columns(np.eye(3)))
    x, y = cols[..., :3], cols[..., 3:]
    rot = np.stack([x, y, np.cross(x, y)], axis=-1)
    chord = np.linalg.norm(np.diff(rot, axis=0), axis=(-2, -1))
    degrees = np.rad2deg(2*np.arcsin(np.minimum(chord / np.sqrt(8.), 1.)))
    metrics = {}
    for unit, jumps in (("mm", millimetres), ("deg", degrees)):
        for name, data in (("seam", jumps[seam]), ("inside", jumps[~seam])):
            for slot in (0, SLOTS-1):
                metrics[f"{name}_slot{slot}_{unit}"] = data[:, slot]
            metrics[f"{name}_worst_slot_{unit}"] = data.max(1)
    return metrics


def build(v8, out):
    import h5py

    v8, out = Path(v8), Path(out)
    config = read(v8 / "model1/run.json")
    snapshot = Path(config["snapshot"])
    split = read(snapshot / "split.json")
    ids = split["train"]
    if (config["model_id"] != "il-150datasets-v8" or config["stage_names"] != list(STAGES)
            or split != config["episodes"] or len(ids) != ROWS or ids != sorted(ids)
            or sorted(ids + split["validation"]) != list(range(150))):
        raise ValueError("Unexpected v8-a partition")
    for key, path in (("split_sha256", snapshot / "split.json"),
                      ("source_manifest_sha256", snapshot / "source_manifest.json"),
                      ("task_labels_sha256", v8 / "task-labels.npz")):
        if _digest(path) != config[key]:
            raise ValueError(f"v8-a input changed: {key}")
    for name in ("route-inputs.npy", "paths.json"):
        if _digest(v8 / name) != config["reference_sha256"][name]:
            raise ValueError("Reference assignments changed")
    routes = np.load(v8 / "route-inputs.npy", allow_pickle=False)[:, 0]
    if (ids != read(v8 / "paths.json")["train_ids"] or routes.shape != (150,)
            or not np.isin(routes, np.arange(-1, ROWS)).all()
            or (routes[ids] == np.arange(ROWS)).any()):
        raise ValueError("Invalid route index or self-selection")
    files = read(snapshot / "files.json")
    offsets = np.cumsum([0] + [e["frames"] for e in read(snapshot / "source_manifest.json")["episodes"]])
    with np.load(v8 / "task-labels.npz", allow_pickle=False) as src:
        labels = {name: src[name] for name in ("episode", "frame", "stage", "progress")}
    array = np.empty(BANK_SHAPE, np.float32)
    parts = {}
    for row, episode in enumerate(ids):
        file = snapshot / "processed" / f"{episode}.h5"
        n = offsets[episode+1]-offsets[episode]
        sl = slice(offsets[episode], offsets[episode+1])
        if (not np.array_equal(labels["frame"][sl], np.arange(n))
                or not (labels["episode"][sl] == episode).all()
                or identity(file) != files[f"150/processed/{episode}.h5"]["copy"]
                or not (snapshot / "train" / f"{row}.h5").samefile(file)):
            raise ValueError(f"Incorrect source mapping at {episode}")
        stage, progress = labels["stage"][sl], labels["progress"][sl]
        with h5py.File(file, "r") as f:
            array[row] = episode_table(stage, progress,
                f["observation.end_position"][:].astype(float), f["observation.end_orientation"][:, 0].astype(float),
                f["action.end_pos"][:].astype(float), f["action.end_ori"][:, 0].astype(float))
        for name, values in continuity(array[row], stage, progress).items():
            parts.setdefault(name, []).append(values)
    metrics = {}
    for name, pieces in parts.items():
        values = np.concatenate(pieces)
        metrics[name] = dict(count=len(values), p95=float(np.percentile(values, 95)), max=float(values.max()))
    if (out / "residual.json").exists():
        raise FileExistsError("Refusing to replace a frozen residual bank")
    path = out / "residual.npy"
    with path.open("xb") as stream:
        np.save(stream, array, allow_pickle=False)
    report = dict(format=FORMAT, train_ids=ids, shape=list(array.shape), dtype=str(array.dtype),
                  residual_sha256=_digest(path), split_sha256=config["split_sha256"],
                  task_labels_sha256=config["task_labels_sha256"], source_v8=str(v8.resolve()),
                  relative_position="p_action[t+i] - p_observed[t], metres, i=0..19",
                  relative_rotation="R_observed[t].T @ R_action[t+i], first two columns minus identity",
                  method="Progress interpolation least squares, shared half-tick joins, final measured hold",
                  tick_weight=TICK_WEIGHT, grid_weight=GRID_WEIGHT, teacher_continuity=metrics,
                  local_smoothing_scale_m=SOFT_STEP_M, max_reweight_steps=REWEIGHT_LIMIT,
                  note="Other training paths only. Teacher replay is neither online alignment nor actual motion.")
    write(out / "residual.json", report)
    path.chmod(0o444)
    (out / "residual.json").chmod(0o444)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("v8", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    print(build(args.v8, args.out)["teacher_continuity"])
