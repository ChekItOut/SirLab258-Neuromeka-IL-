"""Reserve three fresh run directories and freeze the exact queue implementation."""

import argparse
from datetime import datetime
from fcntl import flock, LOCK_EX
from hashlib import sha256
from pathlib import Path
import shutil
from tempfile import mkdtemp

import yaml

from .series_gate import set_gate
from .series_snapshot import DATA_ID, ROOT, WORK, SEED, SOURCES, read, split, write


MODELS = (("left-center-60datasets", 5, 60, True), ("il-150datasets", 2, 150, False),
          ("il-150datasets", 3, 150, True))
V3_QUEUE = WORK / "act-series-20261224.ZfXtbx6W"
GRIPPER_VARIANTS = ((True, False), (False, True), (True, True))  # clock, transition focus


def freeze_code(queue, origin=SOURCES[60] / "train", *, extra_modules=()):
    code = queue / "code"
    lib = code / "scripts/act"
    lib.mkdir(parents=True)
    for module in ("series_snapshot", "series_train", "series_eval", "series_queue", "series_gate",
                   "series_labels", "series_plan", "experiment_store", "experiment_context",
                   "train", "train_optimized", "train_mmap", "startup_loss", "guided_experiment",
                   "guided_action", "handle_experiment", "handle_labels", "guided_labels",
                   "guided_projection", "guided_detection", "joint_teleop", "gripper_features",
                   *extra_modules):
        shutil.copyfile(ROOT / f"scripts/act/{module}.py", lib / f"{module}.py")
    shutil.copytree(origin / "nrmk_il", code / "train/nrmk_il", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copyfile(origin / "imitate.py", code / "train/imitate.py")
    shutil.copyfile(ROOT / "scripts/act/series_start.sh", queue / "start.sh")
    for name in ("ga12-investigation-kinematics.json", "handle-ab/labels-60.npz"):
        dest = code / "tmp/act" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(WORK / name, dest)
    manifest = {}
    for path in code.rglob("*"):
        if path.is_file():
            path.chmod(0o444)
            manifest[str(path.relative_to(code))] = sha256(path.read_bytes()).hexdigest()
    write(queue / "code-sha256.json", manifest)
    (code / "tmp/act/cache").symlink_to(WORK / "cache", target_is_directory=True)


def reference(queue):
    import imitate
    from .series_train import random_policy, initial_hashes

    # Preserve the recorded RGB mean/std and the fixed ACT architecture.
    config = yaml.safe_load((SOURCES[60] / "train/config/capstone_act_rgb.yaml").read_text())
    config["policy"]["pretrained_backbone_weights"] = None
    config["train"]["num_epochs"] = 120
    config["series_managed"] = True
    (queue / "config").mkdir()
    file = queue / "config/config.yaml"
    file.write_text(yaml.safe_dump(config, sort_keys=False))
    file.chmod(0o444)
    imitate.set_seed(SEED)
    policy = random_policy(imitate.make_policy, imitate.ACTConfig(**config["policy"]), "act", None)
    return initial_hashes(policy)


def reserve(prefix, version, runs):
    while True:
        name = f"{prefix}-v{version}"
        if not (any(runs.glob(f"{name}-*")) or any(runs.glob(f"*/{name}"))
                or (runs / name).exists() or (WORK / name).exists()):
            return name, Path(mkdtemp(prefix=f"{name}-{DATA_ID}-", dir=runs))
        version += 1


def gripper_reference(queue, hashes):
    """Reuse the immutable v3 data and labels, never the trained parameters."""
    plan = read(V3_QUEUE / "queue.json")
    run = (V3_QUEUE / "model3").resolve(strict=True)
    config = read(run / "run.json")
    init = read(run / "initialization.json")
    snapshot = V3_QUEUE / "snapshot/150"
    if (plan["jobs"][2]["path"] != str(run) or config["model_id"] != "il-150datasets-v3"
            or config["snapshot"] != str(snapshot) or config["episodes"] != split(150)):
        raise ValueError("Unexpected v3 reference run or dataset")
    if (sha256((queue / "config/config.yaml").read_bytes()).hexdigest() != plan["config_sha256"]
            or hashes != plan["initial_sha256"] or init != dict(
                trainable_sha256=hashes, seed=SEED, rgb_weights=None, parent=None,
                dataset_stats_sha256=sha256((run / "checkpoints/dataset_stats.pkl").read_bytes()).hexdigest(),
                train_frames=config["frames"])):
        raise ValueError("The shared config, random initialization or statistics differ from v3")
    labels = read(snapshot / "labels/coverage.json")
    if (sha256((snapshot / "source_manifest.json").read_bytes()).hexdigest() != config["source_manifest_sha256"]
            or labels["source_manifest_sha256"] != config["source_manifest_sha256"]
            or labels["labels_sha256"] != config["labels_sha256"]
            or sha256((snapshot / "labels/labels.npz").read_bytes()).hexdigest() != config["labels_sha256"]
            or any(labels[part] != ids for part, ids in config["episodes"].items())
            or labels["coverage"]["train"] != config["training_labels"]):
        raise ValueError("The v3 manifest, label data or fit split changed")
    report = read(queue / "alignment.json")
    if (report["passed"] is not True or report["frames"] != 231136
            or report["frames"] != config["total_frames"] or report["transitions"] != 300):
        raise ValueError("Gripper alignment preflight did not pass on the full v3 dataset")
    return config, dict(paired_with=str(run), labels_sha256=config["labels_sha256"],
                        training_labels=config["training_labels"],
                        alignment_sha256=sha256((queue / "alignment.json").read_bytes()).hexdigest())


def prepare(queue, *, gripper=False):
    from .guided_experiment import FORMAT

    if (queue / "queue.json").exists():
        raise FileExistsError("Series already reserved")
    serials = yaml.safe_load((ROOT / "ros2_ws/src/capstone_teleop/config/devices.yaml").read_text())
    cameras = {key: serials[key + "_serial"] for key in ("cam1", "cam2")}
    if list(cameras.values()) != ["317222074298", "844212071939"]:
        raise ValueError(f"Unexpected camera assignment: {cameras}")
    hashes = reference(queue)
    models = MODELS
    if gripper:
        baseline, shared = gripper_reference(queue, hashes)
        models = [("il-150datasets", version, 150, True) for version in (4, 5, 6)]
        freeze_code(queue, V3_QUEUE / "code/train")
    else:
        freeze_code(queue)
    jobs = []
    with (WORK / "runs/.series-reservation.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        for index, (prefix, version, n, guided) in enumerate(models, 1):
            snapshot = (V3_QUEUE if gripper else queue) / "snapshot" / str(n)
            episodes = read(snapshot / "split.json")
            if episodes != split(n):
                raise ValueError("Unexpected episode split")
            meta = read(snapshot / "source_manifest.json")
            original = read(snapshot / "run.json")
            counts = [entry["frames"] for entry in meta["episodes"]]
            frames = sum(counts[ep] for ep in episodes["train"])
            config = dict(series_managed=True,
                          dataset_id=DATA_ID, dataset_name="IL-version1", snapshot=str(snapshot),
                          source_run=str(SOURCES[n]), source_manifest_sha256=original["source_manifest_sha256"],
                          official_commit=original["official_commit"], initial_sha256=hashes,
                          split_sha256=sha256((snapshot / "split.json").read_bytes()).hexdigest(),
                          episodes=episodes, train_episode_count=len(episodes["train"]), frames=frames,
                          total_frames=sum(counts), validation_frames=sum(counts)-frames,
                          camera_serials=cameras, camera_names=list(cameras), parent_checkpoint=None,
                          initial_vision_backbone="random ResNet18, weights=None", seed=SEED,
                          guided=guided,
                          training_mode="optimized", batch_size=128, epochs=120,
                          steps_per_epoch=frames // 128, planned_optimizer_steps=120 * (frames // 128),
                          optimizer="AdamW", lr=1e-5, lr_backbone=1e-5, weight_decay=1e-4, dropout=.1,
                          base_loss="L1 + 10 * KL", nominal_fps=30, chunk_size=20, n_action_steps=10,
                          temporal_ensemble_training=False, checkpoint_every_epochs=10,
                          sampling="global shuffle, drop_last", waco=False, output_correction=False)
            if guided:
                config.update(guidance_format=FORMAT, head_lr=1e-5, handle_weight=.002,
                              relative_weight=.002, confidence_weight=.0001)
            features = {}
            if gripper:
                changed = [key for key, value in config.items() if baseline[key] != value]
                if changed:
                    raise ValueError(f"Unexpected changes from v3: {changed}")
                clock, focus = GRIPPER_VARIANTS[index - 1]
                features = dict(gripper_clock=clock, transition_focus=focus,
                                transition_weight=32.0 if focus else 0.0)
                config.update(**shared, **features)
            else:
                config["paired_with"] = jobs[1]["path"] if index == 3 else None
            name, run = reserve(prefix, version, WORK / "runs")
            set_gate(run, "pending")
            config.update(model_id=name, queue=str(queue), index=index,
                          created_at=datetime.now().astimezone().isoformat())
            if guided:
                (run / "labels").symlink_to(snapshot / "labels", target_is_directory=True)
            for file in ("source_manifest.json", "splits.tsv", "split.json"):
                (run / file).symlink_to(snapshot / file)
            write(run / "run.json", config)
            write(run / "status.json", dict(status="queued", model_id=name))
            jobs.append(dict(path=str(run), model_id=name, snapshot=n, guided=guided, **features))
            (queue / f"model{index}").symlink_to(run, target_is_directory=True)
            print(name, run, frames, config["planned_optimizer_steps"])
    write(queue / "queue.json", dict(root=str(ROOT), jobs=jobs, initial_sha256=hashes,
                                    config_sha256=sha256((queue / "config/config.yaml").read_bytes()).hexdigest()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("queue", type=Path)
    parser.add_argument("--gripper", action="store_true", help="Use the v3 snapshot and gripper ablations")
    args = parser.parse_args()
    prepare(args.queue.resolve(strict=True), gripper=args.gripper)
