"""Save and restore epoch-boundary state around the official ACT training loop."""

import argparse
from contextlib import nullcontext
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import random
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory

import hydra
import numpy as np
from omegaconf import OmegaConf
import torch

import imitate


STATE_FILE = "training_state.pt"
WEIGHTS_FILE = "policy_last.ckpt"
TRAINING_MODES = ("optimized", "original")


def _training_mode(value):
    mode = value if value is not None else os.environ.get("ACT_TRAINING_MODE", "optimized")
    if mode not in TRAINING_MODES:
        raise ValueError(f"Invalid ACT training mode {mode!r}. Choose optimized or original.")
    return mode


def add_training_mode(parser):
    parser.add_argument("--training-mode", choices=TRAINING_MODES, type=_training_mode,
                        default=os.environ.get("ACT_TRAINING_MODE", "optimized"),
                        help="Training runtime only. Overrides ACT_TRAINING_MODE (default optimized).")


def _sha256(path):
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _training_config(config):
    options = OmegaConf.to_container(config, resolve=True)
    options["base"].pop("pretrained_ckpt_dir", None)
    options["train"].pop("num_epochs")
    return options


def _dataset_files(dataset_dir):
    files = {}
    for path in sorted(Path(dataset_dir).glob("*.h5")):
        stat = path.stat()
        files[path.name] = (stat.st_size, stat.st_mtime_ns)
    return files


def _rng_state(loader):
    numpy_state = list(np.random.get_state())
    numpy_state[1] = torch.as_tensor(numpy_state[1].astype(np.int64))
    return dict(
        python=random.getstate(), numpy=numpy_state, torch=torch.get_rng_state(),
        cuda=torch.cuda.get_rng_state_all() if torch.cuda.is_available() else [],
        loader=loader.generator.get_state(),
    )


def _restore_rng(state, loader):
    numpy_state = list(state["numpy"])
    numpy_state[1] = numpy_state[1].numpy().astype(np.uint32)
    if len(state["cuda"]) != torch.cuda.device_count():
        raise ValueError("Visible CUDA device count differs from the saved training state")
    random.setstate(state["python"])
    np.random.set_state(tuple(numpy_state))
    torch.set_rng_state(state["torch"])
    if state["cuda"]:
        torch.cuda.set_rng_state_all(state["cuda"])
    loader.generator.set_state(state["loader"])


def _load_resume(bundle):
    path = bundle / STATE_FILE
    if not path.is_file():
        raise FileNotFoundError(f"Missing {path}. Use the pretrained checkpoint option for a weight-only start.")
    state = torch.load(path, map_location="cpu", weights_only=True)
    if state["version"] != 1 or state["weights_sha256"] != _sha256(bundle / WEIGHTS_FILE):
        raise ValueError(f"Unsupported state version or mismatched policy weights in {bundle}")
    return state


def _save_checkpoint(directory, epoch, state, policy):
    target = directory / f"epoch-{epoch}"
    if target.exists():
        raise FileExistsError(target)
    with TemporaryDirectory(dir=directory, prefix=".checkpoint-") as temp:
        bundle = Path(temp) / "bundle"
        bundle.mkdir()
        torch.save(policy.state_dict(), bundle / WEIGHTS_FILE)
        state["weights_sha256"] = _sha256(bundle / WEIGHTS_FILE)
        torch.save(state, bundle / STATE_FILE)
        for name in ("config.yaml", "dataset_stats.pkl"):
            copyfile(directory / name, bundle / name)
        with (bundle / "checkpoint.json").open("x") as stream:
            json.dump(dict(cumulative_epoch=epoch, cumulative_optimizer_step=state["step"],
                           optimizer_state_saved=True), stream, indent=2)
        bundle.rename(target)
    print(f"Saved training checkpoint at epoch {epoch}, step {state['step']} [{target}]", flush=True)


def _train(original, options, bundle, resume, checkpoint_every, *, extra_metrics=(),
           training_mode=None, **kwargs):
    config = kwargs["config"]
    mode = _training_mode(training_mode)
    if config.dagger_mode or kwargs["success_dataloader"] is not None:
        if bundle is not None or checkpoint_every:
            raise ValueError("Training-state checkpoints are supported for the standard ACT behavior cloning loop")
        print("ACT training mode: original (DAGGER or success detector)", flush=True)
        return original(**kwargs)

    loader = kwargs["train_dataloader"]
    policy, optimizer, scheduler = (kwargs[key] for key in ("policy", "optimizer", "lr_scheduler"))
    batches_per_epoch = len(loader)
    directory = Path(config.ckpt_dir)
    data_files = _dataset_files(config.dataset_dir)
    versions = {
        "torch": str(torch.__version__),
        "cuda": torch.version.cuda,
        "official_train_sha256": _sha256(Path(imitate.__file__)),
    }
    initial_epoch = initial_step = 0
    if resume is not None:
        if (resume["config"] != options or resume["data_files"] != data_files
                or resume["batches_per_epoch"] != batches_per_epoch or resume["versions"] != versions):
            raise ValueError("Training settings, processed data or PyTorch runtime differ from the checkpoint")
        if (scheduler is None) != (resume["scheduler"] is None):
            raise ValueError("Scheduler differs from the checkpoint")
        policy.load_state_dict(torch.load(bundle / WEIGHTS_FILE, map_location="cpu", weights_only=True))
        optimizer.load_state_dict(resume["optimizer"])
        if scheduler is not None:
            scheduler.load_state_dict(resume["scheduler"])
        loader.dataset.camera_names = resume["camera_names"]
        copyfile(bundle / "dataset_stats.pkl", directory / "dataset_stats.pkl")
        initial_epoch, initial_step = resume["epoch"], resume["step"]
        _restore_rng(resume["rng"], loader)
        print(f"Resumed ACT training at epoch {initial_epoch}, step {initial_step} [{bundle}]", flush=True)
    elif config.pretrained_ckpt_dir is not None:
        parent = Path(config.pretrained_ckpt_dir) / "checkpoint.json"
        if parent.is_file():
            previous = json.loads(parent.read_text())
            initial_epoch = previous["cumulative_epoch"]
            initial_step = previous["cumulative_optimizer_step"]

    # The runtime choice must not change the Hydra configuration or resume fingerprint.
    optimized = mode == "optimized"
    if optimized:
        from .train_optimized import optimized_training
        runtime = optimized_training(policy, loader)
    else:
        runtime = nullcontext(loader)
    detach, progress = imitate.detach_dict, imitate.update_pbar
    num_epochs = kwargs["train_config"]["num_epochs"]
    with (directory / "train-metrics.csv").open("x", newline="", buffering=1) as stream:
        writer = csv.writer(stream)
        writer.writerow(("cumulative_epoch", "cumulative_optimizer_step", "continuation_epoch",
                         "continuation_optimizer_step", "total_loss", "reconstruction_l1", "kl_divergence",
                         *extra_metrics))
        sums = dict.fromkeys(("l1_loss", "kld_loss", *extra_metrics), 0.0)
        pending = []

        def collect_metrics(values):
            summary = detach(values)
            if optimized:
                # train_bc mutates its first detached values in place. Snapshot
                # each pair now, then do the same ordered Python sums at epoch end.
                pending.append(torch.stack((summary["l1_loss"], summary["kld_loss"])))
            for key in (extra_metrics if optimized else sums):
                sums[key] += float(summary.get(key, 0.0))
            return summary

        def epoch_finished(pbar, values):
            if optimized:
                if len(pending) != batches_per_epoch:
                    raise RuntimeError("Unexpected ACT metric count at epoch boundary")
                for l1, kl in torch.stack(pending).cpu().tolist():
                    sums["l1_loss"] += l1
                    sums["kld_loss"] += kl
                pending.clear()
            completed = values["epoch"] + 1
            segment_steps = completed * batches_per_epoch
            epoch, step = initial_epoch + completed, initial_step + segment_steps
            loss = float(values["loss"])
            writer.writerow((epoch, step, completed, segment_steps, loss,
                             *(value / batches_per_epoch for value in sums.values())))
            stream.flush()
            if completed == num_epochs or (checkpoint_every and epoch % checkpoint_every == 0):
                state = dict(
                    version=1, epoch=epoch, step=step, batches_per_epoch=batches_per_epoch,
                    config=options, data_files=data_files, versions=versions,
                    optimizer=optimizer.state_dict(),
                    scheduler=scheduler.state_dict() if scheduler is not None else None,
                    rng=_rng_state(loader), camera_names=list(loader.dataset.camera_names),
                )
                _save_checkpoint(directory, epoch, state, policy)
            for key in sums:
                sums[key] = 0.0
            progress(pbar, {"epoch": epoch, "loss": loss})

        with runtime as active_loader:
            kwargs["train_dataloader"] = active_loader
            record = dict(training_mode=mode, **versions, initial_epoch=initial_epoch,
                          initial_step=initial_step, batches_per_epoch=batches_per_epoch,
                          matmul_tf32=torch.backends.cuda.matmul.allow_tf32,
                          cudnn_tf32=torch.backends.cudnn.allow_tf32,
                          compile_backbone=optimized, mmap=optimized, async_copy=optimized,
                          deferred_metrics=optimized)
            if optimized:
                record.update(layout_optimization=False, triton_default_fp_fusion=0,
                              backbone="resnet18", frozen_bn_precomputed=True)
            with (directory / "training-runtime.json").open("x") as output:
                json.dump(record, output, indent=2)
                output.write("\n")
            print(f"ACT training mode: {mode} [{directory / 'training-runtime.json'}]", flush=True)
            imitate.detach_dict, imitate.update_pbar = collect_metrics, epoch_finished
            try:
                return original(**kwargs)
            finally:
                imitate.detach_dict, imitate.update_pbar = detach, progress


def main():
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    add_training_mode(parser)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--checkpoint-every", type=int, default=0)
    args, hydra_args = parser.parse_known_args()
    if args.checkpoint_every < 0:
        parser.error("--checkpoint-every must be nonnegative")
    caller = Path(os.environ.get("ACT_TRAIN_CALLER_DIR", Path.cwd()))
    bundle = (caller / args.resume).resolve(strict=True) if args.resume else None
    sys.argv[1:] = hydra_args

    @hydra.main(version_base=None, config_path=None)
    def run(config):
        if bundle is not None and config["base"].get("pretrained_ckpt_dir") is not None:
            raise ValueError("Choose either --resume or base.pretrained_ckpt_dir")
        resume = _load_resume(bundle) if bundle else None
        settings = _training_config(config)
        original_train, original_base = imitate.train_bc, imitate.BaseConfig

        def reserve_checkpoint_dir(**kwargs):
            base = original_base(**kwargs)
            Path(base.ckpt_dir).mkdir(parents=True, exist_ok=base.dagger_mode)
            return base

        imitate.BaseConfig = reserve_checkpoint_dir
        imitate.train_bc = lambda **kw: _train(original_train, settings, bundle, resume, args.checkpoint_every,
                                               training_mode=args.training_mode, **kw)
        try:
            imitate.main.__wrapped__(config)
        finally:
            imitate.train_bc, imitate.BaseConfig = original_train, original_base

    run()


if __name__ == "__main__":
    main()
