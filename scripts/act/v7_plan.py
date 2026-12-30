"""Reserve the single v7 experiment. Does not train or modify the v3 run."""
from datetime import datetime
from fcntl import flock, LOCK_EX
from hashlib import sha256
from pathlib import Path
import sys

import yaml

from .series_gate import set_gate
from .series_plan import V3_QUEUE, freeze_code, reference, reserve
from .series_queue import check_code, check_data
from .series_snapshot import ROOT, WORK, read, write
from .task_context import FORMAT, LOSS
from .task_history import LAGS
from .task_labels import FORMAT as LABEL_FORMAT, STAGES


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def prepare(queue):
    if any((queue / key).exists() for key in ("model1", "queue.json", "launcher.pid")):
        raise FileExistsError("v7 already reserved")
    snapshot = queue / "snapshot/150"
    base = read(V3_QUEUE / "model3/run.json")
    split = read(snapshot / "split.json")
    audit = read(snapshot / "split_audit.json")
    report = read(snapshot / "labels/coverage.json")
    task = read(queue / "task-labels.json")
    counts = [x["frames"] for x in read(snapshot / "source_manifest.json")["episodes"]]
    devices = yaml.safe_load((ROOT / "ros2_ws/src/capstone_teleop/config/devices.yaml").read_bytes())
    shared = sorted(set(base["episodes"]["validation"]) & set(split["validation"]))
    if (base["model_id"] != "il-150datasets-v3" or not base["guided"]
            or base["parent_checkpoint"] is not None or base["seed"] != 0
            or base["source_manifest_sha256"] != digest(snapshot / "source_manifest.json")
            or any(devices[k + "_serial"] != v for k, v in base["camera_serials"].items())
            or len(shared) != 11 or shared != audit["common_validation"]
            or sorted(split["train"] + split["validation"]) != list(range(150))
            or split["train"] != sorted(split["train"]) or len(split["train"]) != 135
            or sum(counts[i] for i in split["train"]) != base["frames"]
            or any(report[k] != v for k, v in split.items())
            or task["format"] != LABEL_FORMAT or task["stages"] != list(STAGES)
            or task["sha256"] != digest(queue / "task-labels.npz")):
        raise ValueError("v3 or v7 split, cameras or labels mismatch")
    hashes = reference(queue)
    if hashes != base["initial_sha256"] or digest(queue / "config/config.yaml") != digest(
            V3_QUEUE / "config/config.yaml"):
        raise ValueError("Expected the original scratch ACT, RGB and v3 settings")
    freeze_code(queue, V3_QUEUE / "code/train",
                extra_modules=("task_history", "task_labels", "task_context", "v7_snapshot", "v7_plan"))
    with (WORK / "runs/.series-reservation.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        runs = WORK / "runs"
        name = "il-150datasets-v7"
        if (any(runs.glob(f"{name}-*")) or any(runs.glob(f"*/{name}"))
                or (runs / name).exists() or (WORK / name).exists()):
            raise FileExistsError(name)
        name, run = reserve("il-150datasets", 7, runs)
        set_gate(run, "pending")
        config = dict(base, queue=str(queue), index=1, snapshot=str(snapshot), model_id=name,
                      created_at=datetime.now().astimezone().isoformat(), paired_with=None,
                      episodes=split, split_sha256=digest(snapshot / "split.json"),
                      split_audit_sha256=digest(snapshot / "split_audit.json"), common_validation=shared,
                      training_labels=report["coverage"]["train"], labels_sha256=report["labels_sha256"],
                      task_context=FORMAT, task_labels_sha256=task["sha256"], task_loss=LOSS,
                      history_lags=list(LAGS), stage_names=list(STAGES), baseline=str(V3_QUEUE / "model3"))
        for entry in ("labels", "source_manifest.json", "splits.tsv", "split.json", "split_audit.json"):
            (run / entry).symlink_to(snapshot / entry, target_is_directory=entry == "labels")
        write(run / "run.json", config)
        write(run / "status.json", dict(status="queued", model_id=name))
        (queue / "model1").symlink_to(run, target_is_directory=True)
        job = dict(path=str(run), model_id=name, snapshot=150, guided=True,
                   task_context=FORMAT, run_sha256=digest(run / "run.json"))
        write(queue / "queue.json", dict(root=str(ROOT), jobs=[job], initial_sha256=hashes,
                                        config_sha256=digest(queue / "config/config.yaml")))
    check_code(queue)
    check_data(run)
    print(name, run, config["frames"], config["planned_optimizer_steps"])


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(strict=True))
