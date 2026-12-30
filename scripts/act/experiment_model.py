"""Identify a deployed ACT policy without importing PyTorch or loading a pickle."""

import csv
from hashlib import sha256
import json
import math
from pathlib import Path
import re

import yaml


_WEIGHTS = "policy_last.ckpt"


def _digest(path):
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _read(path, warnings):
    try:
        text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(text) if path.suffix == ".yaml" else json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("expected a mapping")
        json.dumps(data, allow_nan=False)
        return data
    except FileNotFoundError:
        return {}
    except (OSError, TypeError, ValueError, yaml.YAMLError) as error:
        warnings.append(f"{path}: {error}")
        return {}


def _counter(value):
    try:
        number = float(value)
        if number.is_integer() and number >= 0 and not isinstance(value, bool):
            return int(number)
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _directory_epoch(bundle):
    match = re.fullmatch(r"epoch-(\d+)", bundle.name)
    return int(match[1]) if match else None


def _epoch(bundle, meta):
    number = _counter(meta.get("cumulative_epoch", meta.get("epoch")))
    return _directory_epoch(bundle) if number is None else number


def _step(meta):
    return _counter(meta.get("cumulative_optimizer_step", meta.get("step")))


def _candidates(run):
    # Older runs keep the final deployment copy in train/weights and the epoch
    # bundles in checkpoints. Avoid walking the raw and processed datasets.
    roots = [run, run / "checkpoints", *run.glob("train/weights/*/*")]
    bundles = {p.parent.resolve() for root in roots for p in root.glob(f"epoch-*/{_WEIGHTS}")}
    if bundles:
        return bundles
    return {root.resolve() for root in roots if (root / _WEIGHTS).is_file()}


def _find_origin(bundle, runs, digest, meta, warnings):
    """Prefer a local run. A detached deployment copy needs a unique exact match."""
    run = None
    for parent in (bundle, *bundle.parents):
        if parent == runs:
            break
        if (parent / "run.json").is_file():
            run = parent
            break
        if parent.parent == runs:
            if parent != bundle:
                run = parent
            break
    epoch = _epoch(bundle, meta)
    if _directory_epoch(bundle) not in (None, epoch):
        warnings.append("Directory and checkpoint metadata disagree on epoch. Identity scoped to this path.")
        return run, bundle, True
    if run and epoch is not None:
        return run, bundle, False

    # Real ACT files usually share both size and header. Compare a small slice
    # first, and always verify the complete SHA-256 before attributing a copy.
    weights = bundle / _WEIGHTS
    size = weights.stat().st_size

    def sample(path):
        with path.open("rb") as stream:
            stream.seek(size // 2)
            return stream.read(4096)

    fingerprint = sample(weights)
    roots = {run} if run else {p.parent.resolve() for p in runs.glob("*/run.json")}
    matches = []
    for root in roots:
        for candidate in _candidates(root):
            if candidate == bundle:
                continue
            path = candidate / _WEIGHTS
            try:
                if path.stat().st_size != size or sample(path) != fingerprint or _digest(path) != digest:
                    continue
            except OSError as error:
                warnings.append(f"{path}: {error}")
                continue
            record = _read(candidate / "checkpoint.json", warnings)
            if epoch is not None and epoch != _epoch(candidate, record):
                continue
            if _step(meta) is not None and _step(meta) != _step(record):
                continue
            matches.append((root, candidate))
    if len(matches) == 1:
        root, candidate = matches[0]
        return root, candidate, False
    if matches:
        warnings.append("Ambiguous weights across training checkpoints. Identity scoped to this path.")
    return run, bundle, bool(matches)


def _metrics(directories, epoch, step, completion, warnings):
    if epoch is None:
        return {}
    for directory in directories:
        path = directory / "train-metrics.csv"
        try:
            with path.open(encoding="utf-8", newline="") as stream:
                for row in csv.DictReader(stream):
                    if _counter(row.get("cumulative_epoch")) == epoch:
                        if step is None or _step(row) in (None, step):
                            return row
                        warnings.append(f"{path}: step differs at epoch {epoch}")
        except FileNotFoundError:
            continue
        except (OSError, ValueError, csv.Error) as error:
            warnings.append(f"{path}: {error}")
    final = _mapping(completion.get("final_training_metrics") or completion.get("last"))
    if _counter(final.get("cumulative_epoch")) == epoch:
        if step is None or _step(final) in (None, step):
            return final
    return {}


def _dataset(record, runs, warnings):
    # Handle supervision reuses the exact staged split in source_run, including
    # for variant B which does not inherit that run's policy weights.
    source = record.get("source_run")
    dataset_id = record.get("dataset_id")
    if isinstance(source, str) and source and dataset_id:
        original = _read(runs / Path(source).name / "run.json", warnings)
        if original.get("dataset_id") == dataset_id:
            record = {**original, **record}
        elif original:
            warnings.append("Dataset ID differs from source_run. Ignored source metadata.")
    split = _mapping(record.get("split"))
    converted = _mapping(_mapping(record.get("conversion")).get("train"))
    episodes = record.get("episodes", split.get("train", converted.get("episodes")))
    if isinstance(episodes, dict):
        episodes = episodes.get("train")
    if episodes is None and isinstance(record.get("labels_per_episode"), list):
        episodes = record["labels_per_episode"]
    return dict(dataset_id=dataset_id, dataset_name=record.get("dataset_name"),
                episodes=len(episodes) if isinstance(episodes, list) else _counter(episodes),
                frames=_counter(record.get("frames", split.get("train_frames", converted.get("frames")))),
                manifest_sha256=record.get("source_manifest_sha256") or record.get("manifest_sha256"))


def _lineage(record, meta, base):
    init = _mapping(record.get("initialization"))
    parent = (record.get("parent_checkpoint") or meta.get("initialized_from")
              or record.get("source_checkpoint") or record.get("v1_checkpoint")
              or init.get("parent_act_checkpoint") or init.get("act_checkpoint")
              or base.get("pretrained_ckpt_dir"))
    if record.get("resumed_from") or record.get("resume") or record.get("optimizer_state_restored"):
        kind = "resume"
    elif parent:
        kind = "fine_tune"
    elif "parent_checkpoint" in record or "parent_act_checkpoint" in init or "act_checkpoint" in init:
        kind = "scratch"
    else:
        kind = "unknown"
    return dict(training_type=kind, parent_checkpoint=parent, resumed_from=record.get("resumed_from"),
                source_run=record.get("source_run"), parent_run=record.get("parent_run"),
                parent_weights_sha256=record.get("parent_weights_sha256") or record.get("source_weights_sha256")
                or record.get("source_checkpoint_sha256") or record.get("v1_checkpoint_sha256"))


def describe_model(checkpoint: Path, runs: Path) -> dict:
    """Read the selected policy and optional training sidecars. Never write to a run.

    The model key includes training provenance and weight bytes. Configuration,
    normalization statistics and deployment code belong to the inference key.
    """
    bundle = Path(checkpoint).resolve(strict=True)
    if bundle.name == _WEIGHTS and bundle.is_file():
        bundle = bundle.parent
    runs = Path(runs).resolve()
    digest = _digest(bundle / _WEIGHTS)
    warnings = []
    meta = _read(bundle / "checkpoint.json", warnings)
    run, origin, ambiguous = _find_origin(bundle, runs, digest, meta, warnings)
    if origin != bundle:
        meta = _read(origin / "checkpoint.json", warnings)
    record = _read(run / "run.json", warnings) if run else {}
    if not record:
        warnings.append("Training run metadata unavailable.")
    completion = {}
    if run:
        completion = _read(run / "completion.json", warnings) or _read(run / "completed.json", warnings)
    epoch = _epoch(origin, meta)
    step = _step(meta)
    final = _mapping(completion.get("training") or completion.get("train") or completion)
    expected = completion.get("weights_sha256")
    if expected == digest and epoch is None:
        epoch = _counter(final.get("cumulative_epoch"))
    is_final = epoch is not None and _counter(final.get("cumulative_epoch")) == epoch
    if is_final and expected and expected != digest:
        warnings.append("Weights differ from the completion record for this epoch. Ignored training metrics.")
        metrics = {}
    else:
        if is_final and step is None:
            step = _step(final)
        directories = [origin.parent, run] if run and origin != run else [origin]
        metrics = _metrics(directories, epoch, step, completion, warnings)
    if step is None:
        step = _step(metrics)
    try:
        loss = float(metrics["total_loss"])
        if not math.isfinite(loss):
            loss = None
    except (KeyError, TypeError, ValueError, OverflowError):
        loss = None

    config = _read(origin / "config.yaml", warnings)
    base, policy = _mapping(config.get("base")), _mapping(config.get("policy"))
    runtime_dir = origin.parent if run and origin != run else origin
    runtime = _read(runtime_dir / "training-runtime.json", warnings)
    training = {**base, **_mapping(config.get("train")), **_mapping(record.get("training")), **record}
    name = (record.get("model_id") or meta.get("model_id") or record.get("model_alias")
            or meta.get("model_alias") or (run or bundle).name)
    run_name = run.name if run else None
    run_key = str(run) if run and run.parent != runs else run_name
    key = [digest, run_key, epoch, step]
    if ambiguous:
        key.append(str(bundle))
    model_id = sha256(json.dumps(key, separators=(",", ":")).encode()).hexdigest()
    return dict(
        id=model_id, name=Path(str(name)).name, run=run_name, epoch=epoch, step=step,
        checkpoint=str(bundle), weights_sha256=digest, warnings=warnings,
        training_checkpoint=str(origin) if run else None, loss=loss,
        continuation_epoch=_counter(metrics.get("continuation_epoch", meta.get("continuation_epoch"))),
        continuation_step=_counter(metrics.get("continuation_optimizer_step", meta.get("continuation_optimizer_step"))),
        **_dataset(record, runs, warnings), **_lineage(record, meta, base),
        architecture=dict(policy_class=base.get("policy_class"), **{k: policy.get(k) for k in (
            "vision_backbone", "dim_model", "chunk_size", "robot_mode", "control_mode", "output_shapes",
            "n_heads", "n_encoder_layers", "n_decoder_layers", "use_vae", "latent_dim", "dropout", "kl_weight")}),
        training={k: training[k] for k in ("seed", "batch_size", "optimizer", "lr", "lr_backbone",
                  "weight_decay", "steps_per_epoch", "sampling", "loss", "variant", "mode", "change",
                  "labels_sha256", "handle_weight", "relative_weight", "startup_loss") if k in training},
        training_mode=runtime.get("training_mode"),
        git=dict(repo_commit=record.get("repo_commit"), official_commit=record.get("official_commit"),
                 dirty=record.get("git_dirty"), official_train_sha256=runtime.get("official_train_sha256")),
    )
