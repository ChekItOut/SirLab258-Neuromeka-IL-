"""Build the frozen v8-a conditioning paths from only the v7 training split.

The reference's recorded future describes this OTHER demonstration. Retrieval
must exclude the query episode when training. No query labels are needed online.
"""

import argparse
from hashlib import sha256
from pathlib import Path

import numpy as np

from .series_snapshot import identity, read, write
from .task_labels import STAGES

FORMAT = "act-trajectory-bank-v1"
ROWS, GRID, DIM = 135, 33, 28
BANK_SHAPE = (ROWS, len(STAGES), GRID, DIM)
HORIZONS = (4, 9, 19)
WAYPOINT = 60  # Two seconds at the 30 Hz demonstration rate.


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _columns(rotation):
    """Two basis vectors as consecutive 3-vectors, in column order."""
    return rotation[..., :, :2].swapaxes(-1, -2).reshape(*rotation.shape[:-2], 6)


def _mix(a, b, fraction):
    return a + fraction * (b - a)


def _blend_rotation(a, b, fraction):
    """Closest SO(3) rotation to each chord point, rejecting ambiguous blends."""
    mixed = _mix(a, b, fraction[..., None, None])
    left, s, right = np.linalg.svd(mixed)
    result = left @ right
    if np.min(s) < 1e-3 or (np.linalg.det(result) <= 0).any():
        raise ValueError("Ambiguous orientation pair for waypoint interpolation")
    return result


def _frames(progress):
    """Invert monotone progress using plateau midpoints and exact endpoints."""
    if len(progress) < 2 or (np.diff(progress) < 0).any() or progress[0] != 0 or progress[-1] != 1:
        raise ValueError("Invalid phase progress")
    unique, start, count = np.unique(progress, return_index=True, return_counts=True)
    centers = start + (count - 1) / 2
    centers[0], centers[-1] = 0, len(progress)-1
    return np.interp(np.linspace(0., 1., GRID), unique, centers)


def episode_table(stage, progress, xyz, orientation, target, rotation):
    """Interpolate one training demonstration. Absent optional stages stay zero."""
    n = len(stage)
    if (n <= max(HORIZONS) or stage.shape != (n,) or progress.shape != (n,)
            or not np.issubdtype(stage.dtype, np.integer)
            or not np.isfinite(progress).all() or np.any(stage[1:] < stage[:-1])
            or not np.isin(stage, np.arange(len(STAGES))).all()):
        raise ValueError("Invalid reference label sequence")
    for a in (xyz, target):
        if a.shape != (n, 3) or not np.isfinite(a).all() or np.max(np.abs(a)) > 2:
            raise ValueError("Expected finite absolute TCP positions in metres")
    for a in (orientation, rotation):
        if (a.shape != (n, 3, 3) or not np.isfinite(a).all()
                or np.max(np.abs(a.swapaxes(-1, -2) @ a - np.eye(3))) > 1e-4
                or np.min(np.linalg.det(a)) < .9999):
            raise ValueError("Invalid TCP rotation")
    phases, starts = np.unique(stage, return_index=True)
    missing = set(STAGES) - {STAGES[i] for i in phases}
    if missing - {"align", "inner", "transfer"}:
        raise ValueError("Missing required stage")
    ends = np.r_[starts[1:], n] - 1
    table = np.zeros((len(STAGES), GRID, DIM), np.float32)
    for phase, start, end in zip(phases, starts, ends, strict=True):
        p = progress[start:end+1]
        if STAGES[phase] == "complete":
            if not (p == 1).all():
                raise ValueError("Invalid terminal progress")
            timing = np.full(GRID, end, dtype=float)
        else:
            timing = _frames(p) + start
        i = timing.astype(int)
        j = np.minimum(i + 1, end)
        fraction = timing - i
        ref = _mix(xyz[i], xyz[j], fraction[:, None])
        table[phase, :, 0] = 1
        table[phase, :, 1:4] = ref
        for offset, horizon in enumerate(HORIZONS):
            a = np.minimum(i + horizon, n-1)
            b = np.minimum(j + horizon, n-1)
            future = _mix(target[a], target[b], fraction[:, None])
            table[phase, :, 4+offset*3:7+offset*3] = future - ref
        # Relative orientation is for the last slot, with identity encoded as zero.
        future_rot = _blend_rotation(rotation[a], rotation[b], fraction)
        reference_rot = _blend_rotation(orientation[i], orientation[j], fraction)
        table[phase, :, 13:19] = _columns(reference_rot.swapaxes(-1, -2) @ future_rot - np.eye(3))
        # Fixed lookahead avoids racing through a long exit during a brief descent.
        # At each seam the incoming/outgoing endpoints share the same half-tick.
        future_t = timing + WAYPOINT
        if start and STAGES[phase] != "complete":
            future_t[0] -= .5
        if end < n-1:
            future_t[-1] += .5
            if stage[end+1] == STAGES.index("complete"):
                # Position is already stable, including terminal holds >60 ticks.
                future_t[-1] = n-1
        future_t = np.minimum(future_t, n-1)
        a = future_t.astype(int)
        b = np.minimum(a+1, n-1)
        fraction = future_t - a
        table[phase, :, 19:22] = _mix(target[a], target[b], fraction[:, None])
        table[phase, :, 22:] = _columns(_blend_rotation(rotation[a], rotation[b], fraction))
    present = table[phases]
    if (not np.isfinite(table).all()
            or not np.allclose(present[:-1, -1, 19:], present[1:, 0, 19:], atol=1e-6, rtol=0)):
        raise ValueError("Nonfinite or discontinuous reference waypoint")
    return table


def _jumps(table, stage, progress):
    """Replay a reference's *own* teacher alignment for continuity QA only."""
    point = progress.astype(float) * (GRID - 1)
    low = point.astype(int)
    high = np.minimum(low+1, GRID-1)
    frames = _mix(table[stage, low], table[stage, high], (point-low)[:, None])
    # Keep motion signals and the conditioning waypoint distinct from robot actions.
    delta = np.diff(frames, axis=0)
    boundary = np.diff(stage) != 0

    def norm(x):
        return np.linalg.norm(x, axis=-1)*1000

    return {
        "waypoint_boundary_mm": norm(delta[boundary, 19:22]),
        "waypoint_tick_mm": norm(delta[:, 19:22]),
        "delta_19_tick_mm": norm(delta[:, 10:13]),
        "delta_19_boundary_mm": norm(delta[boundary, 10:13]),
        "waypoint_boundary_rotation_6d": np.linalg.norm(delta[boundary, 22:], axis=-1),
    }


def build(v7, out):
    import h5py

    v7, out = Path(v7), Path(out)
    snapshot = v7 / "snapshot/150"
    config = read(v7 / "model1/run.json")
    split = read(snapshot / "split.json")
    train_ids = split["train"]
    files = read(snapshot / "files.json")
    if (config["model_id"] != "il-150datasets-v7" or config["stage_names"] != list(STAGES)
            or split != config["episodes"] or len(train_ids) != ROWS
            or sorted(train_ids+split["validation"]) != list(range(150)) or sorted(train_ids) != train_ids):
        raise ValueError("Expected the v7 train/validation partition")
    for key, path in (("split_sha256", snapshot / "split.json"),
                      ("source_manifest_sha256", snapshot / "source_manifest.json"),
                      ("task_labels_sha256", v7 / "task-labels.npz")):
        if _digest(path) != config[key]:
            raise ValueError(f"Unverified v7 inputs: {key}")
    counts = [e["frames"] for e in read(snapshot / "source_manifest.json")["episodes"]]
    offsets = np.cumsum([0, *counts])
    with np.load(v7 / "task-labels.npz", allow_pickle=False) as f:
        labels = {key: f[key] for key in ("stage", "progress", "episode", "frame")}
    data = np.empty(BANK_SHAPE, np.float32)
    metrics = {}
    for row, episode in enumerate(train_ids):
        key = f"150/processed/{episode}.h5"
        path = snapshot / "processed" / f"{episode}.h5"
        sl = slice(offsets[episode], offsets[episode+1])
        if (not np.array_equal(labels["frame"][sl], np.arange(counts[episode]))
                or not (labels["episode"][sl] == episode).all() or identity(path) != files[key]["copy"]
                or not (snapshot / "train" / f"{row}.h5").samefile(path)):
            raise ValueError(f"Episode/label mismatch at training row {row}")
        stage, progress = labels["stage"][sl], labels["progress"][sl]
        with h5py.File(path, "r") as f:
            data[row] = episode_table(stage, progress,
                f["observation.end_position"][:].astype(float), f["observation.end_orientation"][:, 0].astype(float),
                f["action.end_pos"][:].astype(float), f["action.end_ori"][:, 0].astype(float))
        for name, values in _jumps(data[row], stage, progress).items():
            metrics.setdefault(name, []).append(values)
    summary = {}
    for name, pieces in metrics.items():
        values = np.concatenate(pieces)
        summary[name] = dict(count=len(values), p95=float(np.percentile(values, 95)), max=float(values.max()))
    if (out / "paths.json").exists():
        raise FileExistsError("Refusing to replace an existing reference bank")
    path = out / "paths.npy"
    with path.open("xb") as stream:
        np.save(stream, data, allow_pickle=False)
    report = dict(format=FORMAT, train_ids=train_ids, shape=list(data.shape), dtype=str(data.dtype),
                  paths_sha256=_digest(path), split_sha256=config["split_sha256"],
                  task_labels_sha256=config["task_labels_sha256"], horizons=list(HORIZONS), waypoint_tick=WAYPOINT,
                  stage_count=dict(zip(STAGES, data[:, :, 0, 0].sum(0).astype(int).tolist(), strict=True)),
                  teacher_continuity=summary, source_v7=str(v7.resolve()),
                  note="Reference-only continuity. Neither predicted alignment nor closed-loop robot motion.")
    write(out / "paths.json", report)
    path.chmod(0o444)
    (out / "paths.json").chmod(0o444)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("v7", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    report = build(args.v7, args.out)
    print(report["paths_sha256"], report["stage_count"], report["teacher_continuity"])
