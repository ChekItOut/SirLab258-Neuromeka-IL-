"""Offline v7 supervision from STEP 0 and the fixed 150-episode snapshot.

Future observations can define the teacher's boundaries and local arc lengths.
No array produced here belongs to policy inputs, online history or deployment.
"""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path

import numpy as np


FORMAT = "task-stages-v1"
STAGES = (
    "approach", "align", "reach", "hold", "inner", "lift", "withdraw", "transfer",
    "rotate", "desk", "trim", "lower", "release", "down", "exit", "complete",
)
STARTS = {
    "approach": "episode start, advance to shelf centre",
    "align": "optional, first 6 mm towards entry Y after X500 if |entry Y - X500 Y| >= 25 mm",
    "reach": "Z rises 5 mm from X500 posture, final approach through close command",
    "hold": "first observation after close command",
    "inner": "optional, 3 mm lateral displacement before lift in STEP 0 inward cases",
    "lift": "Z rises 3 mm from close",
    "withdraw": "X falls 10 mm from close after Z rises 50 mm",
    "transfer": "optional, min(X+Y) corner from exit700 to turn if net Y rise > 50 mm",
    "rotate": "STEP 0 turn_start",
    "desk": "first observation after STEP 0 turn_end",
    "trim": "X increases 5 mm from desk700",
    "lower": "Z falls 5 mm from desk700 through open command",
    "release": "first observation after open command",
    "down": "Z falls 3 mm from open",
    "exit": "Y falls 5 mm from open",
    "complete": "final stable TCP within 1 mm of last sample after retreat",
}


def _first(condition, start, end):
    hits = np.flatnonzero(condition[start:end + 1])
    if not hits.size:
        raise ValueError(f"Missing measured crossing in [{start}, {end}]")
    return start + int(hits[0])


def _boundaries(xyz, events, prelift):
    """Use measured positions in mm. Starts are inclusive observation indices."""
    x, y, z = xyz.T
    a, b, c = (events[k] for k in ("approach", "entry", "close"))
    d, t, p, h = (events[k] for k in ("exit700", "turn_start", "desk700", "open"))
    starts = {"approach": 0}
    lateral = y[b] - y[a]
    if abs(lateral) >= 25:
        starts["align"] = _first(np.sign(lateral) * (y - y[a]) >= 6, a, b)
    starts["reach"] = _first(z >= z[a] + 5, a, b)
    starts["hold"] = c + 1
    lift = _first(z >= z[c] + 3, c, events["lift10"])
    shift = y[events["lift10"]] - y[c]
    if prelift != "straight":
        direction = {"+Y": 1, "-Y": -1}[prelift]
        if direction * shift < 25:
            raise ValueError("Inward movement inconsistent with STEP 0")
        starts["inner"] = _first(direction * (y - y[c]) >= 3, c, lift)
    elif abs(shift) >= 25:
        raise ValueError("Unexpected inward movement in direct lift")
    starts["lift"] = lift
    starts["withdraw"] = _first(x <= x[c] - 10, events["lift50"], events["back50"])
    if y[t] - y[d] > 50:
        # A small Y drift during long X withdrawal does not imply a turn.
        # Find the corner between dominant -X and +Y travel.
        starts["transfer"] = d + int(np.argmin(x[d:t] + y[d:t]))
    starts["rotate"] = t
    starts["desk"] = events["turn_end"] + 1
    starts["trim"] = _first(x >= x[p] + 5, p, events["descend10"])
    starts["lower"] = _first(z <= z[p] - 5, p, events["descend10"])
    starts["release"] = h + 1
    starts["down"] = events["down3"]
    starts["exit"] = _first(y <= y[h] - 5, h, events["withdraw50"])
    starts["complete"] = events["settle"]
    if np.any(np.diff([*starts.values(), len(xyz)]) <= 0):
        raise ValueError(f"Unordered or empty stages {starts}")
    if starts["complete"] <= events["withdraw50"] or len(xyz) - starts["complete"] < 5:
        raise ValueError("No sustained final hold after exit")
    if np.max(np.linalg.norm(xyz[starts["complete"]:] - xyz[-1], axis=1)) > 1.001:
        raise ValueError("Unstable terminal TCP")
    return starts


def _progress(name, xyz, rotation, clock):
    if name == "complete":
        return np.ones(len(clock))
    if name in {"hold", "release"}:
        distance = clock - clock[0]
    elif name == "rotate":
        # Geodesic distance relative to turn start, below pi for all STEP 0 turns.
        cosine = (np.einsum("ij,nij->n", rotation[0], rotation) - 1) * .5
        distance = np.maximum.accumulate(np.arccos(np.clip(cosine, -1, 1)))
        distance -= distance[0]
    else:
        step = np.linalg.norm(np.diff(xyz, axis=0), axis=1)
        # Suppress sub-0.1 mm sensor jitter during pauses.
        distance = np.r_[0., np.cumsum(np.where(step >= .1, step, 0.))]
    if not np.isfinite(distance).all() or distance[-1] <= 0:
        raise ValueError(f"Invalid {name} progress")
    return distance / distance[-1]


def _targets(starts, xyz, rotation, clock):
    n = len(clock)
    stage = np.empty(n, np.int16)
    progress = np.empty(n, np.float32)
    weight = np.ones(n, np.float32)
    frames = np.arange(n, dtype=np.int32)
    stops = [*list(starts.values())[1:], n]
    for (name, start), stop in zip(starts.items(), stops):
        sl = slice(start, stop)
        stage[sl] = STAGES.index(name)
        progress[sl] = _progress(name, xyz[sl], rotation[sl], clock[sl])
        if start:
            # +/- three observations at each boundary, symmetric on both sides.
            dist = np.minimum(abs(frames - start), abs(frames - (start - 1)))
            np.minimum(weight, .25 + .25 * dist, out=weight)
    done = (stage == STAGES.index("complete")).astype(np.uint8)
    progress_weight = weight.copy()
    progress_weight[np.isin(stage, [STAGES.index("hold"), STAGES.index("release")])] *= .2
    progress_weight[done == 1] = 0
    return dict(frame=frames, stage=stage, progress=progress, weight=weight,
                progress_weight=progress_weight, done=done)


def _read_episode(path, expected, events):
    import h5py  # Offline dependency only

    keys = ("observation.end_position", "observation.end_orientation",
            "action.gripper_command", "observation.prev_gripper_command")
    digest = sha256()
    with h5py.File(path) as f:
        arrays = [f[key][:] for key in keys]
    for value in arrays:
        if len(value) != expected or not np.isfinite(value).all():
            raise ValueError(f"Invalid input in {path}")
        digest.update(value.tobytes())
    xyz, rotation, command, previous = arrays
    xyz = xyz.astype(float) * 1000
    command = command.ravel()
    indices = {k: int(v["obs_row"]) for k, v in events.items()}
    if indices["home"] != 0 or indices["finish"] != expected - 1:
        raise ValueError("Mismatched STEP 0 frame count")
    for key, row in events.items():
        point = np.array([float(row[k]) for k in "xyz"])
        if not np.allclose(xyz[indices[key]], point, rtol=0, atol=.001):
            raise ValueError(f"Mismatched STEP 0 measurement at {key}")
    c, h = indices["close"], indices["open"]
    if not np.array_equal(command, np.r_[np.ones(c), np.zeros(h - c), np.ones(expected - h)]):
        raise ValueError("Command edges disagree with STEP 0")
    if not np.array_equal(previous.ravel(), np.r_[1., command[:-1]]):
        raise ValueError("Previous command is not causal")
    return xyz, rotation[:, 0].astype(float), indices, digest.hexdigest()


def _csv(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def generate(snapshot, step0, out):
    episode_path, event_path = step0 / "episodes.csv", step0 / "events.csv"
    manifest_path, file_path = snapshot / "source_manifest.json", snapshot / "files.json"
    sources = {str(p): sha256(p.read_bytes()).hexdigest()
               for p in (episode_path, event_path, manifest_path, file_path, Path(__file__))}
    episodes = _csv(episode_path)
    manifest = json.loads(manifest_path.read_text())["episodes"]
    files = json.loads(file_path.read_text())
    for rows in (episodes, manifest):
        if [int(row["episode"]) for row in rows] != list(range(150)):
            raise ValueError("Expected all 150 original episodes in order")
    catalog = [{} for _ in episodes]
    for row in _csv(event_path):
        events = catalog[int(row["episode"])]
        if row["event"] in events:
            raise ValueError("Duplicate STEP 0 event")
        events[row["event"]] = row
    parts, records = [], []
    for i, meta in enumerate(episodes):
        path = snapshot / "processed" / f"{i}.h5"
        st = path.stat()
        if files[f"150/processed/{i}.h5"]["copy"] != [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]:
            raise ValueError(f"Frozen snapshot mismatch for {i}")
        n = manifest[i]["frames"]
        xyz, rotation, indices, data_hash = _read_episode(path, n, catalog[i])
        raw = (snapshot.parent / "raw" / "timing" / f"{i}.json").read_bytes()
        timing = json.loads(raw)
        clock = np.array([row["robot_observed_host_s"] for row in timing["frames"]])
        if timing["episode"] != i or len(clock) != n or not np.all(np.diff(clock) > 0):
            raise ValueError(f"Invalid timing for {i}")
        try:
            starts = _boundaries(xyz, indices, meta["prelift"])
            labels = _targets(starts, xyz, rotation, clock)
        except ValueError as exc:
            raise ValueError(f"Episode {i}: {exc}") from exc
        parts.append(dict(episode=np.full(n, i, np.int16), **labels))
        records.append(dict(episode=i, frames=n, starts=starts, prelift=meta["prelift"],
                            layout=meta["layout"], group=meta["group"],
                            tcp_and_command_sha256=data_hash, timing_sha256=sha256(raw).hexdigest()))
    packed = {k: np.concatenate([part[k] for part in parts]) for k in parts[0]}
    coverage = {
        name: dict(episodes=sum(name in row["starts"] for row in records),
                   frames=int(np.sum(packed["stage"] == i))) for i, name in enumerate(STAGES)
    }
    out.mkdir(parents=True, exist_ok=True)
    target = out / "task-labels.npz"
    report = out / "task-labels.json"
    if target.exists() or report.exists():
        raise FileExistsError("Use a fresh directory for the supervision archive")
    with target.open("xb") as handle:
        np.savez_compressed(handle, **packed)
    summary = dict(
        format=FORMAT, stages=STAGES, definitions=STARTS, frames=len(packed["stage"]),
        sha256=sha256(target.read_bytes()).hexdigest(), inputs_sha256=sources, coverage=coverage,
        weights={"weight": "1 except .25/.50/.75 in three frames either side of each boundary",
                 "progress_weight": "absolute weight, scaled by .2 in hold/release, zero at complete",
                 "boundary_frames": int(np.sum(packed["weight"] < 1))},
        progress="Within-stage TCP arc length ignoring steps below .1 mm, monotone SO(3) turn angle, local observation time for dwells, terminal constant 1.",
        warnings=["Offline supervision only. No future information, episode IDs or stage labels as inputs.",
                  "Done indicates stable exit, not grasp success, contact or verified placement.",
                  "Short lateral moves are included in approach. Boundary and dwell reliability are heuristic."],
        episodes=records,
    )
    with report.open("x") as handle:
        json.dump(summary, handle, indent=2)
        handle.write("\n")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("snapshot", "step0", "out"):
        parser.add_argument("--" + option, required=True, type=Path)
    result = generate(**vars(parser.parse_args()))
    print(result["frames"], result["coverage"])
