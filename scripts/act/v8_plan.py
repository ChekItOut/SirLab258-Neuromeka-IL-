"""Freeze one independently trained v8-a, reusing only the pinned v7 data and settings."""
from datetime import datetime
from fcntl import flock, LOCK_EX
from hashlib import sha256
from pathlib import Path
import shutil
import sys

import numpy as np

from .path_reference import FORMAT, SHAPE, TRAIN_MODES
from .reference_route import CAMERA, build_keys, select, same_layout
from .series_gate import set_gate
from .series_plan import freeze_code, reference, reserve
from .series_queue import check_code, check_data
from .series_snapshot import ROOT, WORK, read, write
from .task_context import FORMAT as TASK_FORMAT, LOSS

BASE = WORK / "act-v7-20261227.qV0BjcW0"
NAME = "il-150datasets-v8"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def prepare_routes(queue, snapshot, split):
    import h5py

    train = split["train"]
    metadata = read(queue / "paths.json")
    if (metadata["train_ids"] != train or metadata["shape"] != list(SHAPE)
            or metadata["waypoint_tick"] != 60 or metadata["horizons"] != [4, 9, 19]
            or digest(queue / "paths.npy") != metadata["paths_sha256"]
            or metadata["split_sha256"] != digest(snapshot / "split.json")
            or metadata["task_labels_sha256"] != digest(BASE / "task-labels.npz")):
        raise ValueError("v8 reference bank not derived from pinned v7 training set")
    keys = build_keys(snapshot, train)
    lookup = {ep: i for i, ep in enumerate(train)}
    route_rows = []
    for ep in range(len(train)+len(split["validation"])):
        with h5py.File(snapshot / "processed" / f"{ep}.h5") as file:
            frame = file[CAMERA][0]
        index = select(frame, keys, exclude=lookup.get(ep, -1))
        if not -1 <= index < len(train) or index == lookup.get(ep):
            raise ValueError("Invalid v8 route or self-selection")
        route_rows.append((index, bool(index >= 0 and same_layout(frame, keys[index]))))
    report = read(queue / "routes.json")
    if (report["train_ids"] != train or report["choices"] != [i for i, _ in route_rows]
            or report["matches"] != [a for _, a in route_rows]):
        raise ValueError("Initial reference detection differs from offline audit")
    for name, table in (("keys.npy", keys), ("route-inputs.npy", np.asarray(route_rows, np.float32))):
        with (queue / name).open("xb") as stream:
            np.save(stream, table, allow_pickle=False)
        (queue / name).chmod(0o444)
    return {name: digest(queue / name) for name in (
        "keys.npy", "paths.npy", "paths.json", "routes.json", "route-inputs.npy")}


def prepare(queue):
    baseline = BASE / "model1"
    v7 = read(baseline / "run.json")
    snapshot = Path(v7["snapshot"])
    if any((queue / item).exists() for item in ("model1", "queue.json", "launcher.pid")):
        raise FileExistsError("v8 already reserved")
    if (v7["model_id"] != "il-150datasets-v7" or v7["task_context"] != TASK_FORMAT
            or v7["task_loss"] != LOSS or not v7["guided"] or v7["parent_checkpoint"] is not None
            or v7.get("gripper_clock") or v7.get("transition_focus") or v7["seed"] != 0
            or v7["training_mode"] != "optimized" or v7["episodes"] != read(snapshot / "split.json")
            or read(baseline / "series-gate.json")["status"] != "passed"):
        raise ValueError("Unexpected v7 baseline")
    check_data(baseline.resolve())
    refs = prepare_routes(queue, snapshot, v7["episodes"])
    hashes = reference(queue)
    if (hashes != v7["initial_sha256"]
            or digest(queue / "config/config.yaml") != digest(BASE / "config/config.yaml")):
        raise ValueError("Expected the original v7 scratch ACT, RGB and configuration")
    for name in ("task-labels.npz", "task-labels.json"):
        shutil.copyfile(BASE / name, queue / name)
        (queue / name).chmod(0o444)
    freeze_code(queue, BASE / "code/train",
                extra_modules=("task_history", "task_labels", "task_context", "reference_bank",
                               "reference_route", "path_reference", "v8_plan"))
    runs = WORK / "runs"
    with (runs / ".series-reservation.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        if (any(runs.glob(f"{NAME}-*")) or any(runs.glob(f"*/{NAME}"))
                or (runs / NAME).exists() or (WORK / NAME).exists()):
            raise FileExistsError(NAME)
        name, run = reserve("il-150datasets", 8, runs)
        if name != NAME:
            raise RuntimeError("Unexpected v8 reservation")
        set_gate(run, "pending")
        config = dict(v7, queue=str(queue), model_id=name, created_at=datetime.now().astimezone().isoformat(),
                      paired_with=str(baseline), baseline=str(baseline), path_reference=FORMAT,
                      reference_sha256=refs, reference_bank_shape=list(SHAPE), reference_variant="v8-a",
                      reference_training=TRAIN_MODES,
                      reference_motion_offsets=[4, 9, 19], reference_goal_offset=60,
                      reference_source="train only, self excluded, first cam2 RGB, one fixed route",
                      reference_condition="detached predicted phase mix and local progress, absolute on matching layout")
        for entry in ("labels", "source_manifest.json", "splits.tsv", "split.json", "split_audit.json"):
            (run / entry).symlink_to(snapshot / entry, target_is_directory=entry=="labels")
        write(run / "run.json", config)
        write(run / "status.json", dict(status="queued", model_id=name))
        (queue / "model1").symlink_to(run, target_is_directory=True)
        job = dict(path=str(run), model_id=name, snapshot=150, guided=True,
                   task_context=TASK_FORMAT, path_reference=FORMAT, run_sha256=digest(run / "run.json"))
        write(queue / "queue.json", dict(root=str(ROOT), jobs=[job], initial_sha256=hashes,
                                        config_sha256=digest(queue / "config/config.yaml")))
    check_code(queue)
    check_data(run)
    print(name, run, config["frames"], config["planned_optimizer_steps"])


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(strict=True))
