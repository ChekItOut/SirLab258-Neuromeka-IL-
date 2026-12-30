"""Pin one scratch v9 run against the exact v8-a data, routes and training configuration."""

import argparse
from datetime import datetime
from fcntl import LOCK_EX, flock
from hashlib import sha256
from pathlib import Path
import shutil

from .grasp_labels import FORMAT as LABEL_FORMAT
from .grasp_refinement import FORMAT, SETTINGS
from .path_reference import FORMAT as REFERENCE, TRAIN_MODES
from .series_gate import set_gate
from .series_plan import freeze_code, reference, reserve
from .series_queue import check_code, check_data
from .series_snapshot import DATA_ID, ROOT, WORK, read, write
from .task_context import FORMAT as TASK_FORMAT, LOSS


BASE = WORK / "act-v8-20261228.m4vrpe9v"
NAME = "il-150datasets-v9"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def baseline_config():
    baseline = BASE / "model1"
    cfg = read(baseline / "run.json")
    snapshot = Path(cfg["snapshot"])
    job, = read(BASE / "queue.json")["jobs"]
    if (job["run_sha256"] != digest(baseline / "run.json") or cfg["queue"] != str(BASE)
            or cfg["model_id"] != "il-150datasets-v8" or cfg["dataset_id"] != DATA_ID
            or cfg["task_context"] != TASK_FORMAT or cfg["task_loss"] != LOSS
            or cfg["path_reference"] != REFERENCE or cfg["reference_variant"] != "v8-a"
            or cfg["reference_training"] != TRAIN_MODES or not cfg["guided"]
            or cfg["parent_checkpoint"] is not None or cfg["seed"] != 0
            or cfg.get("gripper_clock") or cfg.get("transition_focus") or cfg.get("pose_residual")
            or cfg["training_mode"] != "optimized" or cfg["episodes"] != read(snapshot / "split.json")
            or cfg["planned_optimizer_steps"] != 194760
            or read(baseline / "series-gate.json")["status"] != "passed"):
        raise ValueError("Unexpected v8-a control")
    check_code(BASE)
    check_data(baseline.resolve())
    return cfg


def checked_labels(queue, cfg):
    report = read(queue / "grasp-labels.json")
    checksum = digest(queue / "grasp-labels.npz")
    if (report["format"] != LABEL_FORMAT or report["labels_sha256"] != checksum
            or report["generator_sha256"] != digest(ROOT / "scripts/act/grasp_labels.py")
            or report["frames"] != cfg["total_frames"] or report["split_sha256"] != cfg["split_sha256"]
            or report["task_labels_sha256"] != cfg["task_labels_sha256"]):
        raise ValueError("Expected v9 labels derived from the pinned v8-a split and task labels")
    return dict(grasp_labels_sha256=checksum, grasp_labels_format=LABEL_FORMAT,
                grasp_report_sha256=digest(queue / "grasp-labels.json"))


def verify(queue):
    job, = read(queue / "queue.json")["jobs"]
    run = (queue / "model1").resolve(strict=True)
    cfg = read(run / "run.json")
    if (job["model_id"] != NAME or job["path"] != str(run) or job["grasp_refinement"] != FORMAT
            or job["run_sha256"] != digest(run / "run.json") or cfg["queue"] != str(queue)
            or cfg["model_id"] != NAME or cfg["grasp_refinement"] != FORMAT
            or cfg["grasp_settings"] != SETTINGS or (queue / "launcher.pid").exists()
            or read(run / "series-gate.json")["status"] != "pending"
            or any(cfg[k] != v for k, v in checked_labels(queue, cfg).items())):
        raise ValueError("Expected one unstarted v9 queue and unchanged grasp labels")
    check_code(queue)
    check_data(run)


def prepare(queue):
    cfg = baseline_config()
    snapshot = Path(cfg["snapshot"])
    grasp = checked_labels(queue, cfg)
    files = ("task-labels.npz", "task-labels.json", *cfg["reference_sha256"])
    if any((queue / item).exists() for item in (
            "model1", "code", "config", "queue.json", "launcher.pid", *files)):
        raise FileExistsError("Use a fresh v9 queue containing the grasp label files")
    for name in files:
        shutil.copyfile(BASE / name, queue / name)
        (queue / name).chmod(0o444)
    for name in ("grasp-labels.npz", "grasp-labels.json"):
        (queue / name).chmod(0o444)
    hashes = reference(queue)
    if (hashes != cfg["initial_sha256"]
            or digest(queue / "config/config.yaml") != digest(BASE / "config/config.yaml")):
        raise ValueError("Scratch ACT, RGB or training configuration differs from v8-a")
    freeze_code(queue, BASE / "code/train",
                extra_modules=("task_history", "task_labels", "task_context", "reference_bank",
                               "reference_route", "path_reference", "pose_residual", "grasp_labels",
                               "grasp_refinement", "v9_plan"))
    baseline = str(BASE / "model1")
    config = dict(cfg, queue=str(queue), model_id=NAME, created_at=datetime.now().astimezone().isoformat(),
                  paired_with=baseline, baseline=baseline, grasp_refinement=FORMAT,
                  grasp_settings=SETTINGS, **grasp)
    runs = WORK / "runs"
    with (runs / ".series-reservation.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        if (any(runs.glob(f"{NAME}-*")) or any(runs.glob(f"*/{NAME}"))
                or (runs / NAME).exists() or (WORK / NAME).exists()):
            raise FileExistsError(NAME)
        name, run = reserve("il-150datasets", 9, runs)
        if name != NAME:
            raise RuntimeError("Expected v9 reservation")
        set_gate(run, "pending")
        for entry in ("labels", "source_manifest.json", "splits.tsv", "split.json", "split_audit.json"):
            (run / entry).symlink_to(snapshot / entry, target_is_directory=entry == "labels")
        write(run / "run.json", config)
        write(run / "status.json", dict(status="queued", model_id=name))
        (queue / "model1").symlink_to(run, target_is_directory=True)
        job = dict(path=str(run), model_id=name, snapshot=150, guided=True, task_context=TASK_FORMAT,
                   path_reference=REFERENCE, grasp_refinement=FORMAT, run_sha256=digest(run / "run.json"))
        write(queue / "queue.json", dict(root=str(ROOT), jobs=[job], initial_sha256=hashes,
                                        config_sha256=digest(queue / "config/config.yaml")))
    verify(queue)
    print(NAME, run, config["frames"], config["planned_optimizer_steps"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("queue", type=Path)
    parser.add_argument("--check", action="store_true", help="verify the prepared queue without starting it")
    args = parser.parse_args()
    folder = args.queue.resolve(strict=True)
    if folder.parent != WORK:
        parser.error("the frozen worker requires a queue directory directly under tmp/act")
    (verify if args.check else prepare)(folder)
