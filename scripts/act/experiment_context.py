"""Shared field-evaluation settings. Only called before opening hardware."""

from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import platform
import subprocess

PROTOCOL = "field-v1"
DEPLOY = Path("external/neuromeka-il")
LOCAL_CODE = ["scripts/act/" + name + ".py" for name in (
    "infer", "infer_temporal", "integration", "recording_timing", "task_absolute",
    "mark7", "dataset", "experiment_record", "experiment_zones", "experiment_context", "experiment_trace",
    "experiment_metrics",
)] + ["tools/diagnostics/task_absolute_check.py"]
IL_CODE = [
    "deploy/middle_level_controller/act_il/controller.py", "deploy/middle_level_controller/act_il/model.py",
    "deploy/communication/robot.py", "deploy/helper/controller_utils.py", "deploy/helper/math_utils.py",
    "deploy/helper/config_utils.py", "deploy/helper/extra_utils.py",
    "train/nrmk_il/src/nrmk_il/policies/normalize.py", "train/nrmk_il/src/nrmk_il/policies/selection.py",
    "train/nrmk_il/src/nrmk_il/policies/ACT/modeling_act.py",
    "train/nrmk_il/src/nrmk_il/policies/ACT/configuration_act.py", "train/nrmk_il/src/nrmk_il/helper/utils.py",
]


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def _git(root, files):
    def git(*args):
        return subprocess.check_output(["git", "--no-optional-locks", "-C", str(root), *args],
                                       text=True, stderr=subprocess.DEVNULL, timeout=10).rstrip("\n")
    snapshot = {"sha256": {p: sha256((root / p).read_bytes()).hexdigest()
                           for p in files if (root / p).is_file()}}
    try:
        status = git("status", "--porcelain=v1", "--untracked-files=all", "--", *files)
        snapshot.update(commit=git("rev-parse", "HEAD"), dirty=bool(status), changes=status.splitlines())
    except (OSError, subprocess.SubprocessError):
        snapshot.update(commit=None, dirty=None)
    return snapshot


def _versions():
    versions = {"python": platform.python_version()}
    for name in ("torch", "torchvision", "numpy", "opencv-python", "pyrealsense2", "neuromeka"):
        try:
            versions[name] = version(name)
        except PackageNotFoundError:
            versions[name] = None
    return versions


def describe_context(root, checkpoint, meta, limits, cameras):
    """No user prompts, device enumeration or RPCs. Keep private connection details out of Git."""
    import yaml

    local = LOCAL_CODE.copy()
    if meta.get("inference_mode") != "temporal_ensembling":
        local.remove("scripts/act/infer_temporal.py")
    if meta.get("handle_guidance"):
        local.extend(["scripts/act/infer_guided.py", "scripts/act/guided_action.py"])
    if meta.get("gripper_clock"):
        local.append("scripts/act/gripper_features.py")
    if meta.get("task_context"):
        local.extend(["scripts/act/task_context.py", "scripts/act/task_history.py", "scripts/act/task_labels.py"])
    if meta.get("path_reference"):
        local.extend(["scripts/act/path_reference.py", "scripts/act/reference_route.py"])
    if meta.get("pose_residual"):
        local.append("scripts/act/pose_residual.py")
    if meta.get("grasp_refinement"):
        local.append("scripts/act/grasp_refinement.py")
    code = {"local": _git(root, local), "il": _git(root / DEPLOY, IL_CODE)}
    settings = yaml.safe_load((checkpoint / "config.yaml").read_text())
    policy = settings["policy"]
    cfg = {
        "protocol": PROTOCOL, "mode": "temporal" if meta.get("inference_mode") == "temporal_ensembling" else "base",
        "coeff": meta.get("temporal_ensemble_coeff"), "duration_s": meta["policy_duration_s"],
        "control": meta["mode"], "device": "cuda", "code": code, "versions": _versions(),
        "input_files": {k: sha256((checkpoint / k).read_bytes()).hexdigest()
                        for k in ("config.yaml", "dataset_stats.pkl")},
        "preprocessing": {
            "pipeline": "RGB8 / crop / cv2.resize linear / CHW float32 / 255 / ACT normalization",
            "crop": (settings.get("extra") or {}).get("image_crop"),
            **{k: policy.get(k) for k in ("input_shapes", "output_shapes", "input_normalization_modes",
                                          "output_normalization_modes", "use_success_detector")},
        },
        "mark7_sha256": sha256((root / "ros2_ws/src/capstone_mark7/config/mark7.yaml").read_bytes()).hexdigest(),
        "guard": {"enforce_tcp_bounds": limits.enforce_tcp_bounds, "tcp_min_mm": limits.tcp_min_mm,
                  "tcp_max_mm": limits.tcp_max_mm, "rpc_s": limits.rpc_s, "settle_s": limits.settle_s,
                  "home_deg": list(limits.home.joints_deg), "home_joint_norm_tolerance_deg": 0.5,
                  "approved": getattr(limits, "approved", None), "teleop": "TELE_RAW / TELE_TASK_ABSOLUTE",
                  "stop_fallback": "CAT2", "collector_stall_detector": False, "collector_tracking_limit": False},
        **{k: meta.get(k) for k in ("control_dt_s", "vel_ratio", "acc_ratio", "chunk_size", "n_action_steps",
                                    "checkpoint_n_action_steps", "temporal_ensemble_momentum", "handle_guidance")},
    }
    if meta.get("gripper_clock"):
        cfg["gripper_clock"] = meta["gripper_clock"]
    if meta.get("task_context"):
        cfg["task_context"] = meta["task_context"]
    if meta.get("path_reference"):
        cfg["path_reference"] = meta["path_reference"]
    if meta.get("pose_residual"):
        cfg["pose_residual"] = meta["pose_residual"]
    if meta.get("grasp_refinement"):
        cfg["grasp_refinement"] = meta["grasp_refinement"]
    env = {key: os.environ.get(var, "").strip() or "unknown" for key, var in
           (("layout", "ACT_LAYOUT_ID"), ("basket", "ACT_BASKET_ID"), ("contents", "ACT_CONTENTS"))}
    env.update(cameras=cameras, rgb={"width": 640, "height": 480, "fps": 60, "format": "rgb8"},
               robot="Indy7", gripper="Mark7")
    return cfg, env
