"""Serial, non-interactive queue. An unselected run remains deployment-blocked."""

import csv
from datetime import datetime
from hashlib import sha256
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from time import monotonic
import traceback

from .series_gate import set_gate
from .series_snapshot import identity, read, write


class SharedFailure(RuntimeError):
    """Continuing would reuse an invalid common environment."""


def now():
    return datetime.now().astimezone().isoformat()


def check_code(queue):
    for name, checksum in read(queue / "code-sha256.json").items():
        if sha256((queue / "code" / name).read_bytes()).hexdigest() != checksum:
            raise SharedFailure(f"Frozen worker code changed: {name}")
    if sha256((queue / "config/config.yaml").read_bytes()).hexdigest() != read(queue / "queue.json")["config_sha256"]:
        raise SharedFailure("Shared settings changed")
    if shutil.disk_usage(queue).free < 12 * 1024**3:
        raise SharedFailure("Insufficient disk for ACT epoch bundles")


def check_data(run):
    config = read(run / "run.json")
    snapshot = Path(config["snapshot"])
    if config.get("grasp_refinement"):
        for ext, key in (("npz", "grasp_labels_sha256"), ("json", "grasp_report_sha256")):
            path = Path(config["queue"]) / f"grasp-labels.{ext}"
            if sha256(path.read_bytes()).hexdigest() != config[key]:
                raise SharedFailure(f"V9 grasp supervision changed: {key}")
    if config.get("path_reference"):
        for name, checksum in config["reference_sha256"].items():
            if sha256((Path(config["queue"]) / name).read_bytes()).hexdigest() != checksum:
                raise SharedFailure(f"v8 reference file changed: {name}")
    if config.get("task_context"):
        for path, key in [(Path(config["queue"]) / "task-labels.npz", "task_labels_sha256"),
                          (snapshot / "split_audit.json", "split_audit_sha256")]:
            if sha256(path.read_bytes()).hexdigest() != config[key]:
                raise SharedFailure(f"v7 preparation changed: {key}")
        if not (run / "labels").samefile(snapshot / "labels"):
            raise SharedFailure("Expected split-specific v7 labels")
    if config.get("alignment_sha256"):
        audit = Path(config["queue"]) / "alignment.json"
        if sha256(audit.read_bytes()).hexdigest() != config["alignment_sha256"]:
            raise SharedFailure("Alignment preflight changed")
        if not (run / "labels").samefile(snapshot / "labels"):
            raise SharedFailure("Gripper series must use the frozen v3 labels")
    files = read(snapshot / "files.json")
    if sha256((snapshot / "split.json").read_bytes()).hexdigest() != config["split_sha256"]:
        raise ValueError("Split changed")
    if sha256((snapshot / "source_manifest.json").read_bytes()).hexdigest() != config["source_manifest_sha256"]:
        raise ValueError("Manifest changed")
    for name, spec in files.items():
        path = (snapshot.parent if name.startswith(snapshot.name + "/") else snapshot.parent / "raw") / name
        if identity(path) != spec["copy"]:
            raise ValueError(f"Frozen file changed: {path}")
    ids = config["episodes"]["train"]
    if (len(files) != 3 * (len(ids) + len(config["episodes"]["validation"]))
            or len(list((snapshot / "train").iterdir())) != len(ids)):
        raise ValueError("Incomplete data snapshot")
    for i, ep in enumerate(ids):
        if (snapshot / "train" / f"{i}.h5").resolve(strict=True) != (
                snapshot / "processed" / f"{ep}.h5").resolve(strict=True):
            raise ValueError("Changed train index mapping")
    if config["guided"]:
        from .series_labels import generate

        labels = snapshot / "labels"
        if not labels.exists():
            if config.get("alignment_sha256") or config.get("task_context"):
                raise SharedFailure("Missing frozen guidance labels")
            generate(snapshot, snapshot.parent / "raw", snapshot / "processed", ids, labels)
        report = read(labels / "coverage.json")
        checksum = sha256((labels / "labels.npz").read_bytes()).hexdigest()
        if (report["labels_sha256"] != checksum or report["train"] != ids
                or report["validation"] != config["episodes"]["validation"]):
            raise ValueError("Label hash or fit split mismatch")
        if config.get("alignment_sha256") or config.get("task_context"):
            if checksum != config["labels_sha256"] or report["coverage"]["train"] != config["training_labels"]:
                raise SharedFailure("Pinned guidance changed")
            return
        config["labels_sha256"] = checksum
        config["training_labels"] = report["coverage"]["train"]
        write(run / "run.json", config)


def choose(records):
    """Safety veto first, then lowest mean rotation among losses within 1% of best."""
    if [r["epoch"] for r in records] != list(range(10, 121, 10)):
        raise ValueError("Incomplete validation sweep")
    if any(r["rotation_179_detected"] for r in records):
        return None, "near_half_turn_at_saved_checkpoint"
    if not records[-1]["safety_passed"]:
        return None, "final_epoch_failed: " + ", ".join(records[-1]["safety_failures"])
    safe = [r for r in records if r["safety_passed"]]
    best = min(r["val_loss"] for r in safe)
    shortlist = [r for r in safe if r["val_loss"] <= best * 1.01]
    return min(shortlist, key=lambda r: (r["rotation_mean_deg"], r["val_loss"], -r["epoch"])), None


def evaluate_run(run):
    from . import train
    from .series_eval import evaluate

    config = read(run / "run.json")
    output = run / "checkpoints"
    init = read(run / "initialization.json")
    runtime = read(output / "training-runtime.json")
    if (not all(runtime[k] for k in ("mmap", "async_copy", "compile_backbone", "deferred_metrics"))
            or runtime["training_mode"] != "optimized" or runtime["matmul_tf32"]):
        raise RuntimeError("Unexpected training runtime")
    with (output / "train-metrics.csv").open() as f:
        history = [{k: float(v) for k, v in row.items()} for row in csv.DictReader(f)]
    if (len(history) != 120 or history[-1]["cumulative_optimizer_step"] != config["planned_optimizer_steps"]
            or not all(math.isfinite(v) for row in history for v in row.values())):
        raise ValueError("Incomplete or invalid training metrics")
    evaluation = {}
    if config.get("grasp_refinement"):
        evaluation["grasp_refinement"] = config["grasp_refinement"]
    if config.get("pose_residual"):
        evaluation["pose_residual"] = config["pose_residual"]
    if config.get("path_reference"):
        evaluation["reference_dir"] = Path(config["queue"])
    if config.get("task_context"):
        check_data(run)
        evaluation.update(task_path=Path(config["queue"]) / "task-labels.npz",
                          common_ids=config["common_validation"])
    results = []
    for epoch in range(10, 121, 10):
        checkpoint = output / f"epoch-{epoch}"
        state = train._load_resume(checkpoint)
        if (state["step"] != config["steps_per_epoch"] * epoch or state["epoch"] != epoch
                or state["config"]["series"]["model_id"] != config["model_id"]
                or train._sha256(checkpoint / "dataset_stats.pkl") != init["dataset_stats_sha256"]
                or train._sha256(checkpoint / "config.yaml") != train._sha256(output / "config.yaml")):
            raise ValueError(f"Unverified training checkpoint {epoch}")
        metrics = evaluate(checkpoint, Path(config["snapshot"]) / "processed",
                           config["episodes"]["validation"], config["guided"], **evaluation)
        if config.get("task_context"):
            keys = ("task_context", "task_loss", "task_labels_sha256", "history_lags", "split_sha256")
            if (metrics["gripper_clock"] or not metrics.get("task")
                    or any(state["config"]["series"][k] != config[k] for k in keys)):
                raise ValueError("Checkpoint does not match v7")
        if config.get("path_reference"):
            keys = ("path_reference", "reference_sha256", "reference_training")
            if (metrics.get("reference_weight_mean", 0) <= 0
                    or any(state["config"]["series"][k] != config[k] for k in keys)):
                raise ValueError("Missing or inconsistent v8 reference")
        if config.get("grasp_refinement"):
            keys = ("grasp_refinement", "grasp_settings", "grasp_labels_format",
                    "grasp_labels_sha256", "grasp_report_sha256")
            if (metrics.get("grasp_refinement") != config["grasp_refinement"]
                    or any(state["config"]["series"][k] != config[k] for k in keys)):
                raise ValueError("Inconsistent V9 checkpoint")
        if config.get("pose_residual"):
            if (metrics["pose_residual"] != config["pose_residual"] or any(
                    state["config"]["series"][k] != config[k] for k in ("pose_residual","residual_settings"))):
                raise ValueError("Incorrect v8-b action representation")
        if config.get("alignment_sha256"):
            keys = ("gripper_clock", "transition_focus", "transition_weight", "alignment_sha256")
            if (metrics["gripper_clock"] != config["gripper_clock"]
                    or any(state["config"]["series"][k] != config[k] for k in keys)):
                raise ValueError("Checkpoint features do not match the gripper experiment")
        if metrics["val_frames"] != config["validation_frames"] or metrics["start_count"] != sum(
                map(len, config["episodes"].values())):
            raise ValueError("Validation did not cover the specified data")
        record = dict(epoch=epoch, recorded_at=now(), step=state["step"], weights_sha256=state["weights_sha256"],
                      train_loss=history[epoch - 1]["total_loss"], **metrics)
        results.append(record)
        write(run / "validation.json", results)
        print(f"epoch {epoch}: {record}", flush=True)
        del state
    winner, reason = choose(results)
    if (config.get("alignment_sha256") or config.get("task_context")) and not reason:
        unsafe = [r["epoch"] for r in results if not r["safety_passed"]]
        if unsafe:
            winner, reason = None, f"failed_safety_at_epochs: {unsafe}"
    if config.get("path_reference") and winner is not None:
        fallback = {}
        for mode in ("relative_only", "unmatched"):
            fallback[mode] = evaluate(output / f"epoch-{winner['epoch']}",
                                      Path(config["snapshot"]) / "processed",
                                      config["episodes"]["validation"], config["guided"],
                                      **evaluation, reference_mode=mode)
            write(run / "reference-fallback.json", fallback)
            if not fallback[mode]["safety_passed"]:
                reason = f"failed_reference_mode: {mode}: {fallback[mode]['safety_failures']}"
                winner = None
                break
    write(run / "selection.json", dict(selected=winner, blocked_reason=reason,
                                       final_training_metrics=history[-1]))


def worker(run, module, *args):
    log = run / ("train.log" if module == "series_train" else "validation.log")
    with log.open("xb") as stream:
        result = subprocess.run([sys.executable, "-Bu", "-m", f"scripts.act.{module}", *args, str(run)],
                                stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 6000))
            tail = stream.read().decode(errors="replace")
        message = f"{module} returned {result.returncode}. {log}\n{tail}"
        shared = ("No space left on device", "CUDA driver version is insufficient",
                  "No CUDA GPUs are available", "CUDA device unavailable", "CUDA error: unknown error",
                  "ACT/RGB initialization differs", "Unexpected ACT training settings",
                  "Paired ACT inputs or initialization differ", "ModuleNotFoundError:",
                  "Unexpected ACT train loader", "Unexpected training runtime")
        if any(key in tail for key in shared):
            raise SharedFailure(message)
        raise RuntimeError(message)


def execute(queue):
    plan = read(queue / "queue.json")
    started = monotonic()
    with (queue / "launcher.pid").open("x") as output:
        print(os.getpid(), file=output)
    summary = dict(started_at=now(), jobs=[], status="running", pid=os.getpid())

    def stop(_signal, _frame):
        raise SharedFailure("Series service stop requested")

    signal.signal(signal.SIGTERM, stop)
    shared_error = None
    for job in plan["jobs"]:
        run = Path(job["path"])
        start = monotonic()
        entry = dict(**job, started_at=now())
        summary["jobs"].append(entry)

        def update(status):
            entry.update(status=status, elapsed_s=monotonic()-start, updated_at=now())
            write(run / "status.json", entry)
            write(queue / "status.json", summary)
            print(now(), job["model_id"], status, flush=True)

        try:
            if shared_error:
                raise SharedFailure("Shared pipeline unavailable: " + shared_error)
            update("preparing")
            try:
                check_code(queue)
                if job.get("task_context"):
                    if sha256((run / "run.json").read_bytes()).hexdigest() != job["run_sha256"]:
                        raise SharedFailure("Reserved task experiment settings changed")
                if "gripper_clock" in job:
                    config = read(run / "run.json")
                    keys = ("model_id", "guided", "gripper_clock", "transition_focus", "transition_weight")
                    if (not config.get("alignment_sha256") or Path(config["queue"]) != queue
                            or any(config[key] != job[key] for key in keys)):
                        raise SharedFailure("Gripper configuration does not match queue")
                check_data(run)
            except Exception as exc:
                if "gripper_clock" in job:
                    raise SharedFailure(f"Common gripper preflight failed: {exc}") from exc
                raise
            update("training")
            training = monotonic()
            worker(run, "series_train")
            entry["training_seconds"] = monotonic() - training
            update("validating")
            verification = monotonic()
            worker(run, "series_queue", "validate")
            selection = read(run / "selection.json")
            entry["validation_seconds"] = monotonic() - verification
            entry.update(selection)
            if selection["selected"] is None:
                set_gate(run, "failed", reason=selection["blocked_reason"])
                status, code = "blocked", 2
            else:
                winner = selection["selected"]
                bundle = run / "checkpoints" / f"epoch-{winner['epoch']}"
                gate = set_gate(run, "passed", selected=bundle)
                if gate["sha256"]["policy_last.ckpt"] != winner["weights_sha256"]:
                    raise RuntimeError("Selected weights changed")
                alias = run / job["model_id"]
                alias.symlink_to(bundle.relative_to(run), target_is_directory=True)
                entry.update(alias=str(alias), checkpoint=str(bundle))
                status, code = "passed", 0
        except Exception as error:
            detail = str(error)
            (run / "error.log").write_text(traceback.format_exc())
            entry["error"] = detail[-1800:]
            set_gate(run, "failed", reason=entry["error"])
            status, code = "failed", 1
            if isinstance(error, SharedFailure) or getattr(error, "errno", None) == 28:
                shared_error = shared_error or detail[-1000:]
                status = "pipeline_error"
            print(traceback.format_exc(), flush=True)
        entry.update(ended_at=now(), exit_code=code)
        update(status)
        write(run / "completion.json", entry)
        (run / "exit-code").write_text(f"{code}\n")
    code = max(item["exit_code"] for item in summary["jobs"])
    summary.update(status="completed" if not code else "completed_with_blocks_or_errors",
                   ended_at=now(), elapsed_s=monotonic()-started, exit_code=code)
    write(queue / "status.json", summary)
    (queue / "exit-code").write_text(f"{code}\n")
    return code


if __name__ == "__main__":
    action, path = sys.argv[1:]
    directory = Path(path).resolve(strict=True)
    if action == "validate":
        evaluate_run(directory)
    elif action == "run":
        sys.exit(execute(directory))
    else:
        raise ValueError("Expected run or validate")
