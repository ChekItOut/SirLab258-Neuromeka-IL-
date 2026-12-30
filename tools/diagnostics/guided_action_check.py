"""CPU-only wiring check. Three saved observations, no updates or hardware I/O."""

import argparse
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import h5py
import numpy as np

from scripts.act import guided_experiment as experiment, handle_experiment as ab


def check(directory):
    import imitate
    import torch
    from nrmk_il.dataset.imitation_dataset import ImageLoadDataset
    from scripts.act import train
    from scripts.act.train_mmap import mapped_loader
    from scripts.act.train_optimized import _training_forward
    from tools.diagnostics.act_decoder_dropout_check import load_policy

    torch.manual_seed(0)
    torch.set_num_threads(2)
    settings = experiment.plan("A")
    targets, counts = experiment.read_labels(experiment.LABELS)
    with h5py.File(ab.DATA / "0.h5") as file:
        close = int(np.flatnonzero(file["action.gripper_command"][:, 0] == 0)[0])
        early = int(np.flatnonzero(file["observation.end_position"][:, 0] >= .315)[0])
    ticks = [early, close - 1, close + 1]
    assert (targets[ticks[:2], 5] > 0).all() and (targets[ticks[2], 4:] == 0).all()
    policy = load_policy(ab.PARENT)
    ordinary_keys = set(policy.state_dict())
    optimizer, _ = experiment.guided_optimizer(
        imitate.make_optimizer, settings, dict(settings, weight_decay=1e-4), "act", policy)
    guide = policy.model.handle_guidance
    params = [id(p) for group in optimizer.param_groups for p in group["params"]]
    assert len(params) == len(set(params)) == sum(p.requires_grad for p in policy.parameters())
    assert all(k.startswith("model.handle_guidance.") for k in set(policy.state_dict()) - ordinary_keys)
    assert len(optimizer.param_groups) == 3 and not optimizer.state
    dataset = ImageLoadDataset(list(range(60)), str(ab.DATA), ["cam1", "cam2"], (224, 224), 20)
    dataset.use_augmentation = False
    loader = torch.utils.data.DataLoader(dataset, batch_sampler=[ticks])
    report = dict(episode=0, frames=ticks, device="cpu", optimizer_steps=0,
                  parent=str(ab.PARENT), valid_rows=np.sum(counts, axis=0).tolist(),
                  labels_sha256=train._sha256(experiment.LABELS),
                  new_parameters=sum(p.numel() for p in guide.parameters()))

    def cpu_forward(data, policy):
        assert ab.TARGET not in data
        keys = (*policy.config.input_shapes, *policy.config.output_shapes, "is_pad")
        return _training_forward(policy, {k: data[k] for k in keys})

    def consume(**kwargs):
        data = next(iter(kwargs["train_dataloader"]))
        torch.testing.assert_close(data[ab.TARGET], torch.from_numpy(targets[ticks]))
        observed = {k: data[k] for k in policy.config.input_shapes}
        # Compare the estimate before and after enabling the CVAE posterior.
        estimates = []
        def record(_module, _args, result):
            estimates.append(result)

        with guide.register_forward_hook(record):
            rng = torch.get_rng_state()
            values, prediction = imitate.forward_pass(dict(data), policy)
            # Differentiate the normalized TCP output alone. The vendor
            # unnormalizer disables gradients on deployed positions.
            jac, maps = torch.autograd.grad(prediction[:, 0, :3].sum(),
                                            (estimates[0], guide.projection.weight), retain_graph=True)
            norms = [jac[:, :2].norm(), jac[:, 2:4].norm(), *maps.flatten(1).norm(dim=1)]
            assert all(torch.isfinite(g) and g > 0 for g in norms)
            report["normalized_tcp_sum_gradient_norms"] = dict(zip(
                ("uv", "delta", "handle_map", "finger_map"), map(float, norms), strict=True))
            grads = torch.autograd.grad(values["loss"], tuple(guide.parameters()))
            assert all(torch.isfinite(g).all() and g.norm() > 0 for g in grads)
            report["combined_loss"] = float(values["loss"].detach())
            torch.set_rng_state(rng)
            changed = dict(data, **{ab.TARGET: torch.zeros_like(data[ab.TARGET])})
            with torch.no_grad():
                other, replay = imitate.forward_pass(changed, policy)
                torch.testing.assert_close(prediction, replay, atol=0, rtol=0)
                assert other["loss"].item() != report["combined_loss"]
                report["changed_labels_max_action_delta"] = (prediction - replay).abs().max().item()
            policy.reset()
            with torch.no_grad():
                action = policy.select_action(dict(observed))["actions"]
            torch.testing.assert_close(estimates[0], estimates[-1], atol=0, rtol=0)
            report["posterior_vs_inference_max_estimate_delta"] = (estimates[0] - estimates[-1]).abs().max().item()
            assert action.shape == (3, 13)
        for name, slot in (("handle_u", 0), ("relative_u", 2)):
            def perturb(_module, _args, out):
                changed = out.clone()
                changed[:, slot] += .05
                return changed

            policy.reset()
            with torch.no_grad(), guide.register_forward_hook(perturb):
                moved = policy.select_action(dict(observed))["actions"]
                difference = (moved[:, :3] - action[:, :3]).abs().max().item() * 1000
                assert np.isfinite(difference) and difference > 0
                report[name + "_plus_005_max_tcp_axis_delta_mm"] = difference
        assert not optimizer.state
        # Only a temporary, untrained CPU fixture. Never write into runs/.
        for name in ("config.yaml", "dataset_stats.pkl"):
            copyfile(ab.PARENT / name, directory / name)
        state = dict(version=1, step=0, optimizer=optimizer.state_dict())
        train._save_checkpoint(directory, 0, state, policy)

    with mapped_loader(loader), patch.object(imitate, "forward_pass", cpu_forward):
        experiment.guided_loop(consume, dict(settings, steps_per_epoch=1), targets, None,
                               policy=policy, optimizer=optimizer, train_dataloader=loader,
                               config=SimpleNamespace(ckpt_dir=str(directory)))
    bundle = directory / "epoch-0"
    saved = train._load_resume(bundle)
    assert saved["handle_auxiliary"] == {"embedded": experiment.FORMAT}
    optimizer.load_state_dict(saved["optimizer"])
    policy.load_state_dict(torch.load(bundle / train.WEIGHTS_FILE, map_location="cpu", weights_only=True))
    report["strict_state_reload"] = True
    il = ab.ROOT / "external/neuromeka-il"
    paths = [ab.ROOT, il / "deploy", il / "train/nrmk_il/src"]
    command = [ab.ROOT / ".venv_deploy/bin/python", "-B", "-m", "tools.diagnostics.guided_deploy_check",
               bundle, ab.ROOT / f"tmp/act/datasets/{ab.DATASET_ID}/data/capstone_act_rgb/0.h5"]
    result = subprocess.run(command, check=True, text=True, stdout=subprocess.PIPE, cwd=ab.ROOT,
                            env=dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, paths))))
    report["deployment"] = json.loads(result.stdout)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Optional new JSON file")
    args = parser.parse_args()
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    with TemporaryDirectory() as root, redirect_stdout(sys.stderr):
        report = check(Path(root))
    message = json.dumps(report, indent=2, allow_nan=False)
    if args.output:
        with args.output.open("x") as stream:
            print(message, file=stream)
    print(message)


if __name__ == "__main__":
    main()
