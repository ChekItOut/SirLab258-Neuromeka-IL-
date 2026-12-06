"""Read-only fixture validation with the official local policy and no hardware clients."""

import argparse
from collections import defaultdict
from importlib import import_module
from importlib.metadata import version
from importlib.util import find_spec
import os
from pathlib import Path
import pickle
import site
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import patch


def block_device_io(event, args):
    if event == "socket.connect":
        raise RuntimeError("Network connections are disabled in this diagnostic")
    if event == "open" and isinstance(args[0], (str, bytes)):
        path = os.fsdecode(args[0])
        if path.startswith(("/dev/input/", "/dev/ttyACM", "/dev/ttyUSB", "/dev/serial/",
                            "/dev/video", "/dev/bus/usb/", "/dev/hidraw")):
            raise RuntimeError(f"Hardware device opening is disabled: {path}")


sys.addaudithook(block_device_io)

import h5py
import numpy as np
import torch
import torchvision
import yaml


def check_imports_and_gpu():
    print(f"Python {sys.version.split()[0]} {sys.executable}")
    settings = Path(sys.prefix, "pyvenv.cfg").read_text()
    assert "include-system-site-packages = false" in settings and not site.ENABLE_USER_SITE
    for name in ("neuromeka", "numpy", "protobuf", "pillow", "pyyaml", "torch", "torchvision",
                 "pyrealsense2", "evdev", "h5py", "opencv-python", "matplotlib", "getch", "ruamel.yaml"):
        print(f"{name}=={version(name)}")
    assert find_spec("rclpy") is None
    for name in ("neuromeka", "pyrealsense2", "evdev", "nrmk_il", "data_collector.collector",
                 "middle_level_controller.act_il.model", "middle_level_controller.act_il.controller",
                 "scripts.act.xbox", "scripts.act.mark7", "scripts.act.integration"):
        module = import_module(name)
        print(f"Import {name} {module.__file__}")
    from evdev import ecodes

    assert ecodes.BTN_Y != ecodes.BTN_X and ecodes.KEY_RECORD != ecodes.BTN_MODE
    print(f"CUDA available={torch.cuda.is_available()}, runtime={torch.version.cuda}")
    assert torch.cuda.is_available() and torch.version.cuda == "12.8"
    arch_list = torch.cuda.get_arch_list()
    print(torch.cuda.get_device_name(), torch.cuda.get_device_capability(), arch_list)
    assert torch.cuda.get_device_capability() == (12, 0) and "sm_120" in arch_list
    with torch.inference_mode():
        matrix = torch.ones((64, 64), device="cuda")
        torch.testing.assert_close(matrix @ matrix, torch.full_like(matrix, 64))
        cached = torchvision.models.ResNet18_Weights.IMAGENET1K_V1
        assert (Path(torch.hub.get_dir()) / "checkpoints" / cached.url.rsplit("/", 1)[-1]).is_file()
        backbone = torchvision.models.resnet18(weights=cached).cuda().eval()
        output = backbone(torch.zeros((1, 3, 224, 224), device="cuda"))
        assert output.shape == (1, 1000) and output.is_cuda and torch.isfinite(output).all()
        torch.cuda.synchronize()
        print(f"CUDA matmul {tuple(matrix.shape)}; ResNet18 {tuple(output.shape)} finite GPU output")


def use_training_import_shims():
    """Expose only import-time names needed by the official policy in .venv_act."""
    def unavailable(*_args, **_kwargs):
        raise AssertionError("SDK construction is forbidden in this diagnostic")

    sdk = ModuleType("neuromeka")
    sdk.IndyDCP3 = unavailable
    sdk.BlendingType = sdk.StopCategory = None
    sdk.control_msgs = SimpleNamespace(TELE_TASK_ABSOLUTE=0, TELE_JOINT_ABSOLUTE=10)
    ruamel = ModuleType("ruamel")
    ruamel_yaml = ModuleType("ruamel.yaml")
    ruamel_yaml.YAML = lambda: SimpleNamespace(load=yaml.safe_load)
    sys.modules.update({"neuromeka": sdk, "ruamel": ruamel, "ruamel.yaml": ruamel_yaml})
    print("Train-side import shims: SDK names only; YAML read with installed PyYAML")


class TrainGripperHistory:
    """Adapt NumPy 2 scalar assignment at the official wrapper's history buffer."""

    def __init__(self, tensor):
        self.tensor = tensor

    def to(self, device):
        return self.tensor.to(device)

    def __setitem__(self, index, value):
        self.tensor[index] = float(value)


def infer(environment, checkpoint, episode, result, device="cuda", match_training_rgb=False):
    if environment == "train":
        use_training_import_shims()
    from helper.config_utils import CAMERA_CONFIG, MODEL_CONFIG, ROBOT_CONFIG, TASK_CONFIG
    from helper.math_utils import MathFunc
    from middle_level_controller.act_il.model import NN_policy
    from nrmk_il.dataset.imitation_dataset import ImageLoadDataset
    from nrmk_il.policies.selection import ControlMode, GripperMode

    checkpoint_config = yaml.safe_load((checkpoint / "config.yaml").read_text())
    cfg = checkpoint_config["policy"]
    image_keys = [key for key in cfg["input_shapes"] if key.startswith("observation.images.rgb.")]
    cameras = [key.rsplit(".", 1)[-1] for key in image_keys]
    if cameras not in (["wrist", "left"], ["cam1", "cam2"]):
        raise ValueError(f"Expected an approved two-RGB checkpoint, got {cameras}")
    # The official local constructor reads and unpickles the original trusted artifacts.
    original_load = torch.load
    with patch("torch.load", side_effect=lambda *args, **kwargs: original_load(
        *args, **({"map_location": device} | kwargs)
    )):
        local = NN_policy(ROBOT_CONFIG(), TASK_CONFIG(
            name="offline_checkpoint_check", data_config=None,
            camera_config=CAMERA_CONFIG(cam_params={name: {"serial": "offline"} for name in cameras}),
            model_config=MODEL_CONFIG(model_dir=str(checkpoint), device=device, success_threshold=1.0),
        ))
    if match_training_rgb:
        import cv2

        height, width = cfg["input_shapes"][image_keys[0]][-2:]

        def resize_like_training(chw):
            rgb = chw.permute(1, 2, 0).numpy().astype(np.uint8)
            return torch.from_numpy(cv2.resize(rgb, (width, height))).permute(2, 0, 1).float()

        local.image_resize = resize_like_training
    assert local.control_mode == ControlMode.TASK_SPACE and local.gripper_mode == GripperMode.BINARY
    assert not local.policy.training
    assert local.policy.expected_image_keys == image_keys
    assert local.policy.config.input_shapes == cfg["input_shapes"]
    print(f"NumPy {np.__version__}, {len(local.policy.state_dict())} state entries, camera order {cameras}")

    captured = defaultdict(list)

    def record_inputs(prefix, batch):
        assert list(batch) == list(cfg["input_shapes"])
        for key, shape in cfg["input_shapes"].items():
            value = batch[key]
            assert value.shape == (1, *shape) and value.dtype == torch.float32 and torch.isfinite(value).all()
            captured[f"{prefix}/{key}"].append(value.detach().cpu().clone().numpy())

    normalize = local.policy.normalize_inputs
    normalize.register_forward_pre_hook(lambda _module, args: record_inputs("input", args[0]))
    normalize.register_forward_hook(lambda _module, _args, output: record_inputs("normalized", output))

    def record_chunk(_module, _args, output):
        actions = output[0]["actions"]
        assert actions.shape == (1, cfg["chunk_size"], 10) and torch.isfinite(actions).all()
        captured["chunk"].append(actions.detach().cpu().clone().numpy())

    local.policy.model.register_forward_hook(record_chunk)

    def reset():
        local.reset()
        if environment == "train":
            # NumPy 2 preserves float32 through clip/round, which Torch 2.7's
            # indexed assignment rejects. Leave the official math and state intact.
            local.prev_gripper_cmd = TrainGripperHistory(local.prev_gripper_cmd)

    def read_observation(raw, index):
        return dict(
            qpos=np.rad2deg(raw["observation.qpos"][index]),
            qvel=np.rad2deg(raw["observation.qvel"][index]),
            end_pose=np.concatenate((raw["observation.end_position"][index] * 1000,
                np.rad2deg(MathFunc.rotMat_to_euler(raw["observation.end_orientation"][index, 0])))),
            end_vel=np.concatenate((raw["observation.end_linear_velocity"][index] * 1000,
                np.rad2deg(raw["observation.end_angular_velocity"][index]))),
            gripper_pos=np.array([None]), grasp_state=np.array([None]),
            **{f"images.rgb.{name}": raw[key][index] for name, key in zip(cameras, image_keys)},
        )

    def step(observation):
        output = local(**observation)
        action = output["action"]
        assert action.shape == (13,) and np.isfinite(action).all()
        rotation = action[3:12].reshape(3, 3)
        np.testing.assert_allclose(rotation.T @ rotation, np.eye(3), atol=1e-5, rtol=0)
        np.testing.assert_allclose(np.linalg.det(rotation), 1, atol=1e-5, rtol=0)
        sdk_pose = output["robot_action_0"]
        np.testing.assert_allclose(sdk_pose[:3], action[:3] * 1000, atol=1e-6, rtol=0)
        np.testing.assert_allclose(MathFunc.euler_to_rotMat(*np.deg2rad(sdk_pose[3:])), rotation, atol=1e-5, rtol=0)
        gripper = output["gripper_action_0"]
        assert gripper == np.rint(np.clip(action[-1], 0, 1))
        captured["tcp_m"].append(action[:3])
        captured["rotation"].append(rotation)
        captured["gripper_raw"].append(action[-1])
        captured["gripper_binary"].append(int(gripper))
        captured["sdk_tcp_mm_deg"].append(sdk_pose)
        return action

    with h5py.File(episode, "r") as raw, torch.inference_mode():
        reset()
        first = read_observation(raw, 0)
        first_action = step(first)
        count = min(cfg["n_action_steps"], len(raw[image_keys[0]]) - 1)
        for index in range(1, count + 1):
            step(read_observation(raw, index))
            assert len(captured["chunk"]) == 1 + index // count
        reset()
        assert not local.policy._action_queue
        assert torch.equal(local.prev_gripper_cmd.to("cpu"), torch.ones((1, 1)))
        np.testing.assert_allclose(step(first), first_action, atol=1e-6, rtol=1e-5)
        assert len(captured["chunk"]) == 2 + count // cfg["n_action_steps"]
    # Record all loaded statistics for a direct NumPy 2.x / 1.x check.
    with (checkpoint / "dataset_stats.pkl").open("rb") as stream:
        for key, stats in pickle.load(stream).items():
            for name, value in stats.items():
                captured[f"stats/{key}/{name}"].append(value)

    image_size = cfg["input_shapes"][image_keys[0]][-2:]
    dataset = ImageLoadDataset([int(episode.stem)], str(episode.parent), cameras, image_size, cfg["chunk_size"],
                               **(checkpoint_config.get("extra") or {}))
    dataset.use_augmentation = False
    train_image = dataset[0]
    for key in image_keys:
        baseline = train_image[key].numpy()
        wrapper = captured[f"input/{key}"][0][0]
        resize_name = "OpenCV" if match_training_rgb else "TorchVision"
        print(f"Dataset OpenCV vs local {resize_name} {key}: max_abs={np.max(np.abs(baseline - wrapper)):.8g}")
        if match_training_rgb:
            np.testing.assert_array_equal(baseline, wrapper)
    print(f"Chunk {captured['chunk'][0].shape}; {count + 1} steps -> 2 forwards; reset -> 1 forward")
    print(f"Train diagnostic scalar conversion active={environment == 'train'}")
    print(f"First TCP mm/deg {captured['sdk_tcp_mm_deg'][0]}, gripper {captured['gripper_binary'][0]}")
    with result.open("xb") as output:
        np.savez(output, **{key: np.stack(values) for key, values in captured.items()})


def compare(train, deploy):
    with np.load(train) as reference, np.load(deploy) as actual:
        assert reference.files == actual.files
        for key in reference.files:
            first, second = reference[key], actual[key]
            assert first.dtype == second.dtype and np.isfinite(first).all() and np.isfinite(second).all()
            if key.startswith("stats/") or key == "gripper_binary":
                np.testing.assert_array_equal(second, first)
                atol, rtol = 0, 0
            else:
                atol, rtol = (1e-4 if key == "sdk_tcp_mm_deg" else 1e-6), 1e-5
                np.testing.assert_allclose(second, first, atol=atol, rtol=rtol)
            print(f"{key}: max_abs={np.max(np.abs(second - first)):.8g}, atol={atol}, rtol={rtol}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("imports")
    policy = commands.add_parser("infer")
    policy.add_argument("environment", choices=("train", "deploy"))
    for arg in ("checkpoint", "episode", "result"):
        policy.add_argument(arg, type=Path)
    policy.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    policy.add_argument("--match-training-rgb", action="store_true")
    comparison = commands.add_parser("compare")
    comparison.add_argument("train", type=Path)
    comparison.add_argument("deploy", type=Path)
    args = parser.parse_args()
    if args.command == "imports":
        check_imports_and_gpu()
    elif args.command == "infer":
        infer(args.environment, args.checkpoint, args.episode, args.result, args.device, args.match_training_rgb)
    else:
        compare(args.train, args.deploy)


if __name__ == "__main__":
    main()
