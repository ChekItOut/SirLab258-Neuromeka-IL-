"""Freeze one scratch v8-b, holding the v8-a inputs, labels and split fixed."""
from datetime import datetime
from fcntl import flock, LOCK_EX
from hashlib import sha256
from pathlib import Path
import shutil
import sys
from tempfile import mkdtemp

from .path_reference import FORMAT as REFERENCE, TRAIN_MODES
from .pose_residual import FORMAT, SETTINGS
from .residual_bank import FORMAT as BANK
from .series_gate import set_gate
from .series_plan import freeze_code, reference
from .series_queue import check_code, check_data
from .series_snapshot import DATA_ID, ROOT, WORK, read, write
from .task_context import FORMAT as TASK_FORMAT, LOSS

BASE = WORK / "act-v8-20261228.m4vrpe9v"
NAME = "il-150datasets-v8-b"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def prepare(queue):
    baseline = BASE / "model1"
    cfg = read(baseline / "run.json")
    snapshot = Path(cfg["snapshot"])
    if any((queue / item).exists() for item in ("model1", "config", "queue.json", "launcher.pid")):
        raise FileExistsError("Already reserved or prepared")
    if (cfg["model_id"] != "il-150datasets-v8" or cfg["task_context"] != TASK_FORMAT
            or cfg["path_reference"] != REFERENCE or cfg["reference_variant"] != "v8-a"
            or cfg["reference_training"] != TRAIN_MODES or cfg["task_loss"] != LOSS
            or cfg["parent_checkpoint"] is not None or not cfg["guided"] or cfg["seed"] != 0
            or cfg.get("gripper_clock") or cfg.get("transition_focus") or cfg.get("pose_residual")
            or cfg["training_mode"] != "optimized" or cfg["episodes"] != read(snapshot / "split.json")
            or cfg["planned_optimizer_steps"] != 194760 or cfg["queue"] != str(BASE)
            or read(baseline / "series-gate.json")["status"] != "passed"):
        raise ValueError("Unexpected source for v8-b")
    check_data(baseline.resolve())
    bank = read(queue / "residual.json")
    probe = read(queue / "composition-check.json")
    if (bank["format"] != BANK or bank["source_v8"] != str(BASE)
            or bank["train_ids"] != cfg["episodes"]["train"] or bank["shape"] != SETTINGS["shape"]
            or bank["residual_sha256"] != digest(queue / "residual.npy")
            or bank["split_sha256"] != cfg["split_sha256"]
            or bank["task_labels_sha256"] != cfg["task_labels_sha256"]
            or bank["teacher_continuity"]["seam_worst_slot_mm"]["max"] > 1e-4
            or bank["teacher_continuity"]["seam_worst_slot_deg"]["max"] > 1e-4
            or probe["validation"] != cfg["episodes"]["validation"] or probe["frames"] != cfg["validation_frames"]
            or probe["stage_estimator"] != str((baseline / cfg["model_id"]).resolve(strict=True))
            or not (probe["xyz_roundtrip_mm"]["max"] < .001 and probe["rotation_roundtrip_deg"]["max"] < .001)):
        raise ValueError("Check the v8-b bank and preflight")
    for name in ("task-labels.npz", "task-labels.json", *cfg["reference_sha256"]):
        shutil.copyfile(BASE / name, queue / name)
        (queue / name).chmod(0o444)
    refs = dict(cfg["reference_sha256"])
    for name in ("residual.npy", "residual.json", "composition-check.json"):
        (queue / name).chmod(0o444)
        refs[name] = digest(queue / name)
    hashes = reference(queue)
    if (hashes != cfg["initial_sha256"]
            or digest(queue / "config/config.yaml") != digest(BASE / "config/config.yaml")):
        raise ValueError("Expected the same scratch weights and settings as v8-a")
    freeze_code(queue, BASE / "code/train",
                extra_modules=("task_history", "task_labels", "task_context", "reference_bank",
                               "reference_route", "path_reference", "pose_residual", "residual_bank",
                               "residual_check", "v8b_plan"))
    runs = WORK / "runs"
    with (runs / ".series-reservation.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        if (any(runs.glob(f"{NAME}-*")) or any(runs.glob(f"*/{NAME}"))
                or (runs / NAME).exists() or (WORK / NAME).exists()):
            raise FileExistsError(NAME)
        run = Path(mkdtemp(prefix=f"{NAME}-{DATA_ID}-", dir=runs))
        set_gate(run, "pending")
        config = dict(cfg, queue=str(queue), model_id=NAME, created_at=datetime.now().astimezone().isoformat(),
                      paired_with=str(baseline), baseline=str(baseline), reference_variant="v8-b",
                      pose_residual=FORMAT, residual_settings=SETTINGS, reference_sha256=refs)
        for entry in ("labels", "source_manifest.json", "splits.tsv", "split.json", "split_audit.json"):
            (run / entry).symlink_to(snapshot / entry, target_is_directory=entry == "labels")
        write(run / "run.json", config)
        write(run / "status.json", dict(status="queued", model_id=NAME))
        (queue / "model1").symlink_to(run, target_is_directory=True)
        job = dict(path=str(run), model_id=NAME, snapshot=150, guided=True, task_context=TASK_FORMAT,
                   path_reference=REFERENCE, pose_residual=FORMAT, run_sha256=digest(run / "run.json"))
        write(queue / "queue.json", dict(root=str(ROOT), jobs=[job], initial_sha256=hashes,
                                        config_sha256=digest(queue / "config/config.yaml")))
    check_code(queue)
    check_data(run)
    print(NAME, run, config["frames"], config["planned_optimizer_steps"])


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(strict=True))
