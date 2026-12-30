"""Offline-only v9 targets, indexed by observation and ACT action slot.

Use the measured close pose for the remaining distance and the commanded
close XY for target stability. Neither teacher belongs to the policy inputs.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from .task_labels import STAGES


FORMAT = "act-grasp-labels-v9-1"
HORIZON = 20
WIDTH = 6 + 2 * HORIZON + 6
XY_TOLERANCE_M = 0.001
APPROACH = slice(6, 6 + HORIZON)
STATIONARY = slice(6 + HORIZON, 6 + 2 * HORIZON)


def _slots(mask):
    """Slot zero is the command at the current observation, no episode wrap."""
    return np.lib.stride_tricks.sliding_window_view(
        np.pad(mask, (0, HORIZON - 1), constant_values=False), HORIZON)


def episode_labels(file, stages):
    """Return per-slot masks and close pose teachers, only for the training objective."""
    obs = file["observation.end_position"][:]
    cmd = file["action.end_pos"][:]
    rot = file["action.end_ori"][:, 0]
    grip = file["action.gripper_command"][:].ravel()
    prev = file["observation.prev_gripper_command"][:].ravel()
    n = len(grip)
    if (obs.shape != (n, 3) or cmd.shape != (n, 3) or stages.shape != (n,)
            or rot.shape != (n, 3, 3) or not np.isfinite(rot).all()
            or not np.isfinite(obs).all() or not np.isfinite(cmd).all()
            or not np.isin(stages, np.arange(len(STAGES))).all()
            or np.any(stages[1:] < stages[:-1])):
        raise ValueError("Invalid TCP data or task stages")
    edges = np.flatnonzero(grip[1:] != grip[:-1]) + 1
    if (len(edges) != 2 or grip[0] != 1 or not np.isin(grip, [0, 1]).all()
            or not np.array_equal(prev, np.r_[1, grip[:-1]])):
        raise ValueError("Expected one close/open and the preceding command at each observation")
    close, opened = edges
    reach = stages == STAGES.index("reach")
    hold = stages == STAGES.index("hold")
    if not (opened + 1 < n and reach[close] and hold[close + 1]
            and stages[opened] == STAGES.index("lower")
            and stages[opened + 1] == STAGES.index("release")):
        raise ValueError("Task stages disagree with gripper edges")

    # Restrict to the continuous pause at close. Equality on all commanded
    # axes cuts off lift or inward motion before the measured arm catches up.
    same_command = (cmd == cmd[close]).all(axis=1)
    same_command &= (rot == rot[close]).all(axis=(1, 2))
    drift = np.linalg.norm(obs[:, :2] - obs[close, :2], axis=1)
    pause = same_command & (drift <= XY_TOLERANCE_M) & (reach | hold)
    pause[:close] = np.logical_and.accumulate(pause[:close][::-1])[::-1]
    pause[close:] = np.logical_and.accumulate(pause[close:])

    valid = (stages == STAGES.index("align")) | reach
    labels = np.zeros((n, WIDTH), dtype=np.float32)
    labels[valid, :3] = obs[close] - obs[valid]
    labels[:, 3] = valid
    labels[:, 4:6] = cmd[close, :2]
    labels[:, APPROACH] = _slots(reach)
    labels[:, STATIONARY] = _slots(pause)
    labels[valid, -6:] = rot[close, :, :2].T.reshape(-1)
    return labels


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def generate(snapshot, task_file, out):
    """Build a split-preserving, episode-local label archive for the pinned data."""
    import h5py

    snapshot, task_file, out = map(Path, (snapshot, task_file, out))
    target, report = out / "grasp-labels.npz", out / "grasp-labels.json"
    if target.exists() or report.exists():
        raise FileExistsError("Use a fresh v9 label output directory")
    with np.load(task_file, allow_pickle=False) as tasks:
        episodes, frames, stages = (tasks[k] for k in ("episode", "frame", "stage"))
    manifest = json.loads((snapshot / "source_manifest.json").read_text())["episodes"]
    files = json.loads((snapshot / "files.json").read_text())
    split_path = snapshot / "split.json"
    split = json.loads(split_path.read_text())
    train, validation = split["train"], split["validation"]
    ids = list(range(150))
    if ([e["episode"] for e in manifest] != ids or len(train) != 135
            or sorted(train + validation) != ids
            or not (len(stages) == len(episodes) == len(frames) == sum(e["frames"] for e in manifest))):
        raise ValueError("Expected the frozen v7 training/validation split and all observations")

    records = []
    labels = np.empty((len(episodes), WIDTH), np.float32)
    start = 0
    for ep, entry in enumerate(manifest):
        path = snapshot / "processed" / f"{ep}.h5"
        st = path.stat()
        n = entry["frames"]
        sl = slice(start, start + n)
        if (files[f"150/processed/{ep}.h5"]["copy"] != [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]
                or not np.all(episodes[sl] == ep) or not np.array_equal(frames[sl], np.arange(n))):
            raise ValueError(f"Snapshot or task index mismatch for episode {ep}")
        with h5py.File(path) as file:
            try:
                table = episode_labels(file, stages[sl])
            except ValueError as exc:
                raise ValueError(f"Episode {ep}: {exc}") from exc
        close = int(np.flatnonzero(stages[sl] == STAGES.index("hold"))[0]) - 1
        pause = np.flatnonzero(table[:, STATIONARY.start])
        if not (pause[0] < close < pause[-1]):
            raise ValueError(f"Episode {ep}: missing pre/post close pause")
        records.append(dict(episode=ep, frames=n, split="train" if ep in train else "validation",
                            close=close, inner=bool((stages[sl] == STAGES.index("inner")).any()),
                            goal=int(table[:, 3].sum()), approach=int(table[:, APPROACH.start].sum()),
                            stationary=int(len(pause)), pre=close - int(pause[0]), post=int(pause[-1]) - close))
        labels[sl] = table
        start += n
    coverage = {
        part: {key: sum(r[key] for r in records if r["split"] == part)
               for key in ("frames", "goal", "approach", "stationary", "pre", "post", "inner")}
        for part in ("train", "validation")
    }
    out.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as f:
        np.savez_compressed(f, episode=episodes, frame=frames, labels=labels)
    summary = dict(
        format=FORMAT, frames=len(labels), width=WIDTH, horizon=HORIZON,
        labels_sha256=_digest(target), split_sha256=_digest(split_path),
        task_labels_sha256=_digest(task_file), generator_sha256=_digest(Path(__file__)),
        coverage=coverage, episodes=records, xy_tolerance_m=XY_TOLERANCE_M,
        columns={"0:3": "first close measured XYZ minus current XYZ (m), zero outside valid stages",
                 "3": "goal valid on align or reach, through first close",
                 "4:6": "first close commanded XY (m)",
                 "6:26": "per-slot reach, through first close",
                 "26:46": "per-slot contiguous pause including first close, unchanged commanded XYZ, "
                          "unchanged rotation, measured XY within tolerance, only reach or hold",
                 "46:52": "first two columns of command rotation at first close, valid on align/reach"},
        usage="Supervision only. Closing is a command event, not confirmation of physical contact.",
    )
    with report.open("x") as f:
        json.dump(summary, f, indent=2)
        f.write("\n")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("snapshot", "task-file", "out"):
        parser.add_argument("--" + option, required=True, type=Path)
    print(generate(**vars(parser.parse_args()))["coverage"])
