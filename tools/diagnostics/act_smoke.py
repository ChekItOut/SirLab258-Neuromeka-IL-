"""Validate the official ACT code from an isolated copy of its train directory."""

import argparse
import pickle
import runpy
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

import cv2
import h5py
import numpy as np
import torch
import torchvision
import yaml
from torch.nn.modules.module import register_module_forward_hook
from torch.optim.optimizer import (
    register_optimizer_step_post_hook,
    register_optimizer_step_pre_hook,
)

import nrmk_il
from nrmk_il.config.configuration_base import BaseConfig
from nrmk_il.dataset.imitation_dataset import ImageLoadDataset, load_data
from nrmk_il.helper.utils import MathFunc, get_base_dir
from nrmk_il.policies import ACTConfig, ACTPolicy


TASK = "test_single_robot_gripper"
SEED = 0
EPISODES = 5
FRAMES = 100
BATCH_SIZE = 32
CAMERAS = ("wrist", "left")
SMOKE_CONFIG = Path("config/capstone_smoke/smoke.yaml")


def check_gpu():
    print(f"Python {sys.version.split()[0]} {sys.executable}")
    print(f"torch {torch.__version__}, torchvision {torchvision.__version__}, "
          f"numpy {np.__version__}, h5py {h5py.__version__}")
    print(f"Installed nrmk_il {nrmk_il.__file__}")
    assert Path(nrmk_il.__file__).is_relative_to(sys.prefix)
    assert find_spec("neuromeka") is None and find_spec("rclpy") is None
    print(f"cuda.is_available={torch.cuda.is_available()}, CUDA wheel={torch.version.cuda}")
    assert torch.cuda.is_available(), "Run in a session with access to the NVIDIA device files"
    props = torch.cuda.get_device_properties(0)
    capability = torch.cuda.get_device_capability()
    arch_list = torch.cuda.get_arch_list()
    architecture = f"sm_{capability[0]}{capability[1]}"
    print(f"GPU {props.name}, {props.total_memory / 1024**2:.0f} MiB, "
          f"compute capability={capability}, arch_list={arch_list}")
    assert architecture in arch_list

    torch.manual_seed(SEED)
    matrix = torch.randn((512, 512), device="cuda", requires_grad=True)
    product = matrix @ matrix.T
    assert product.is_cuda and torch.isfinite(product).all()
    product.square().mean().backward()
    assert matrix.grad.is_cuda and torch.isfinite(matrix.grad).all()

    weights = torchvision.models.ResNet18_Weights.IMAGENET1K_V1
    cache = Path(torch.hub.get_dir()) / "checkpoints" / weights.url.rsplit("/", 1)[-1]
    assert cache.is_file(), f"Missing ResNet18 cache, run setup first: {cache}"
    resnet = torchvision.models.resnet18(weights=weights).cuda().eval()
    with torch.inference_mode():
        logits = resnet(torch.randn((1, 3, 224, 224), device="cuda"))
        assert logits.shape == (1, 1000) and logits.is_cuda and torch.isfinite(logits).all()
    torch.cuda.synchronize()
    print(f"CUDA matmul={tuple(product.shape)}, backward=finite, ResNet18={tuple(logits.shape)}")


def generate():
    official = Path("config/fake_data_example/single_robot_gripper_task.yaml")
    cfg = yaml.safe_load(official.read_text())
    cfg["base"].update(seed=SEED, num_workers=1, logging=False)
    cfg["train"].update(num_epochs=1, batch_size=BATCH_SIZE)
    policy = cfg["policy"]
    policy["input_shapes"] = {
        f"observation.images.rgb.{name}": [3, 224, 224] for name in CAMERAS
    } | policy["input_shapes"]
    policy["input_normalization_modes"] = {
        f"observation.images.rgb.{name}": "mean_std" for name in CAMERAS
    } | policy["input_normalization_modes"]
    SMOKE_CONFIG.parent.mkdir()
    SMOKE_CONFIG.write_text(yaml.safe_dump(cfg, sort_keys=False))

    np.random.seed(SEED)
    generator = "unit_test/generate_synthetic_data.py"
    sys.argv = [generator, "--task", TASK, "--robot", "single_robot_gripper"]
    runpy.run_path(generator, run_name="__main__")


def describe_hdf(folder):
    paths = sorted(folder.glob("*.h5"))
    assert [p.stem for p in paths] == list(map(str, range(EPISODES)))
    layout = None
    for path in paths:
        with h5py.File(path, "r") as episode:
            current = {key: (data.shape, str(data.dtype)) for key, data in episode.items()}
            assert all(shape[0] == FRAMES for shape, _ in current.values())
            assert layout is None or current == layout
            layout = current
    print(f"{folder}: {len(paths)} episodes x {FRAMES} frames")
    for key, (shape, dtype) in layout.items():
        print(f"  {key}: {shape} {dtype}")


def check_data():
    raw_dir = Path("data") / TASK
    processed_dir = Path("processed_data") / TASK
    describe_hdf(raw_dir)
    describe_hdf(processed_dir)
    with h5py.File(raw_dir / "0.h5", "r") as raw, h5py.File(processed_dir / "0.h5", "r") as processed:
        commands = raw["gripper_command_0"][:]
        assert commands.shape == (FRAMES, 1) and commands.dtype == np.float32
        assert ((0 <= commands) & (commands <= 1)).all()
        np.testing.assert_array_equal(processed["action.gripper_command"][:], commands)
        np.testing.assert_array_equal(processed["observation.prev_gripper_command"][1:], commands[:-1])
        target = raw["tele_abs_control_0"][:]
        assert target.shape == (FRAMES, 6) and target.dtype == np.float32
        np.testing.assert_allclose(processed["action.end_pos"][:], target[:, :3] / 1000)
        rotation = MathFunc.euler_to_rotMat(*np.deg2rad(target[0, 3:]))
        np.testing.assert_allclose(processed["action.end_ori"][0, 0], rotation, atol=1e-6)
        print(f"Synthetic gripper range {commands.min():.6f}..{commands.max():.6f}")

    cfg = yaml.safe_load(SMOKE_CONFIG.read_text())
    policy = ACTConfig(**cfg["policy"])
    loader, success_loader, stats = load_data(
        BaseConfig(**cfg["base"]), cfg["train"], list(CAMERAS), [224, 224], policy.chunk_size,
        use_success_detector=policy.use_success_detector,
    )
    batch = next(iter(loader))
    expected = {
        **{key: (BATCH_SIZE, *shape) for key, shape in policy.input_shapes.items()},
        "action.end_pos": (BATCH_SIZE, policy.chunk_size, 3),
        "action.end_ori": (BATCH_SIZE, policy.chunk_size, 9),
        "action.gripper_command": (BATCH_SIZE, policy.chunk_size, 1),
        "is_pad": (BATCH_SIZE, policy.chunk_size),
        "is_success": (BATCH_SIZE, 1),
    }
    for key, shape in expected.items():
        dtype = torch.bool if key in ("is_pad", "is_success") else torch.float32
        assert batch[key].shape == shape and batch[key].dtype == dtype
        assert torch.isfinite(batch[key]).all()
        print(f"  batch {key}: {tuple(batch[key].shape)} {batch[key].dtype}")
    assert len(loader) > 0 and len(success_loader) > 0
    assert torch.isfinite(stats["action.end_pos"]["std"]).all()
    print(f"Official DataLoader batches={len(loader)}, success batches={len(success_loader)}")


def train():
    """Observe the official training CLI using PyTorch hooks."""
    bc_batches = EPISODES * FRAMES // BATCH_SIZE
    losses = []
    updates = 0
    parameter = None
    before = None

    def record_loss(module, _args, output):
        if isinstance(module, ACTPolicy):
            metrics = output[0]
            # The official loop accumulates into the first detached tensor in place.
            losses.append((metrics["loss"].detach().clone(), metrics["success_loss"].detach().clone()))

    def before_update(optimizer, _args, _kwargs):
        nonlocal parameter, before
        if updates == 0:
            parameter = next(
                p for group in optimizer.param_groups for p in group["params"] if p.grad is not None
            )
            assert parameter.is_cuda and torch.isfinite(parameter.grad).all()
            before = parameter.detach().clone()

    def after_update(_optimizer, _args, _kwargs):
        nonlocal updates
        updates += 1
        if updates == 1:
            assert not torch.equal(before, parameter.detach())
            print("First official AdamW step changed a CUDA parameter", flush=True)
            subprocess.run(["nvidia-smi", "--query-gpu=memory.used,utilization.gpu,driver_version",
                            "--format=csv"], check=False)

    torch.cuda.reset_peak_memory_stats()
    handles = [register_module_forward_hook(record_loss),
               register_optimizer_step_pre_hook(before_update),
               register_optimizer_step_post_hook(after_update)]
    try:
        sys.argv = ["imitate.py", "--config-path", str(SMOKE_CONFIG.parent.resolve()),
                    "--config-name", SMOKE_CONFIG.stem, "hydra.run.dir=../hydra"]
        runpy.run_path("imitate.py", run_name="__main__")
    finally:
        for handle in handles:
            handle.remove()

    assert len(losses) == updates > bc_batches
    bc_loss = torch.stack([bc for bc, _ in losses[:bc_batches]])
    success_loss = torch.stack([success for _, success in losses[bc_batches:]])
    assert torch.isfinite(bc_loss).all() and torch.isfinite(success_loss).all()
    print(f"BC updates={bc_batches}, loss mean={bc_loss.mean().item():.8f}, "
          f"first={bc_loss[0].item():.8f}, last={bc_loss[-1].item():.8f}")
    print(f"Success head updates={len(success_loss)}, BCE mean={success_loss.mean().item():.8f}")
    print(f"CUDA peak allocated={torch.cuda.max_memory_allocated() / 1024**2:.1f} MiB, "
          f"reserved={torch.cuda.max_memory_reserved() / 1024**2:.1f} MiB")


def infer():
    checkpoint, = (Path("weights") / TASK).glob("*/policy_last.ckpt")
    cfg = yaml.safe_load((checkpoint.parent / "config.yaml").read_text())
    with (checkpoint.parent / "dataset_stats.pkl").open("rb") as stats_file:
        saved_stats = pickle.load(stats_file)
    stats = {key: {name: torch.from_numpy(value) for name, value in stat.items()}
             for key, stat in saved_stats.items()}
    config = ACTConfig(**cfg["policy"])
    policy = ACTPolicy(config, stats)
    policy.load_state_dict(torch.load(checkpoint, map_location="cpu", weights_only=True), strict=True)
    policy.cuda().eval()
    assert not policy.training
    dataset_dir = str(Path("processed_data") / TASK)
    dataset = ImageLoadDataset([0], dataset_dir, list(CAMERAS), [224, 224], config.chunk_size)
    dataset.use_augmentation = False

    with h5py.File(Path(dataset_dir) / "0.h5", "r") as episode:
        first = dataset[0]
        for camera in CAMERAS:
            key = f"observation.images.rgb.{camera}"
            rgb = cv2.resize(episode[key][0], (224, 224)).transpose(2, 0, 1).astype(np.float32) / 255
            np.testing.assert_allclose(first[key].numpy(), rgb, rtol=1e-7, atol=1e-8)

    def input_at(index):
        sample = dataset[index]
        batch = {}
        for key, shape in config.input_shapes.items():
            assert sample[key].shape == tuple(shape) and sample[key].dtype == torch.float32
            batch[key] = sample[key].unsqueeze(0).cuda()
        return batch

    chunks = []

    def capture_chunk(_model, _inputs, output):
        chunks.append(output[0]["actions"].detach().clone())

    capture = policy.model.register_forward_hook(capture_chunk)
    with torch.inference_mode():
        policy.reset()
        outputs = []
        for index in range(config.n_action_steps + 1):
            result = policy.select_action(input_at(index))
            assert torch.isfinite(result["success_probability"]).all()
            outputs.append(result["actions"])
            assert len(chunks) == 1 + index // config.n_action_steps

        chunk_shape = (1, config.chunk_size, config.action_dim)
        assert all(chunk.shape == chunk_shape and torch.isfinite(chunk).all() for chunk in chunks)
        actions = torch.cat(outputs)
        assert actions.shape == (config.n_action_steps + 1, 13) and torch.isfinite(actions).all()
        rotations = actions[:, 3:12].reshape(-1, 3, 3)
        identity = torch.eye(3, device="cuda").expand_as(rotations)
        torch.testing.assert_close(rotations.transpose(1, 2) @ rotations, identity, atol=1e-5, rtol=0)
        torch.testing.assert_close(torch.linalg.det(rotations), torch.ones_like(actions[:, 0]), atol=1e-5, rtol=0)
        pos_stats = stats["action.end_pos"]
        expected_pos = chunks[0][0, 0, :3] * pos_stats["std"].cuda() + pos_stats["mean"].cuda()
        torch.testing.assert_close(actions[0, :3], expected_pos)
        binary_gripper = actions[:, -1].clamp(0, 1).round()
        assert ((binary_gripper == 0) | (binary_gripper == 1)).all()

        policy.reset()
        assert not policy._action_queue
        torch.testing.assert_close(policy.select_action(input_at(0))["actions"], outputs[0])
        assert len(chunks) == 3
    capture.remove()
    print(f"Strict checkpoint load {checkpoint.resolve()}")
    print(f"Chunk {chunk_shape}, action per step {tuple(outputs[0].shape)}, "
          f"2 forwards for {len(outputs)} steps + 1 after reset")
    print(f"First absolute TCP xyz (m) {actions[0, :3].tolist()}")
    print(f"First rotation det={torch.linalg.det(rotations[0]).item():.8f}; "
          f"gripper raw={actions[0, -1].item():.8f}, binary={binary_gripper.tolist()}")


if __name__ == "__main__":
    stages = {"gpu": check_gpu, "generate": generate, "data": check_data, "train": train, "infer": infer}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=stages)
    stage = parser.parse_args().stage
    if stage != "gpu":
        assert Path(get_base_dir()) == Path.cwd(), "Expected the isolated official train directory"
    stages[stage]()
