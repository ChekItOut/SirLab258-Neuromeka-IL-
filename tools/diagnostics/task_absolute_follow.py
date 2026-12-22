"""Manually replay the first 34 Episode 14 targets through Task Absolute."""

import argparse
from bisect import bisect_right
from contextlib import ExitStack
from dataclasses import replace
from fcntl import LOCK_EX, LOCK_NB, flock
from importlib.metadata import version
import json
from pathlib import Path
import signal
import sys
from threading import Event
from time import monotonic

import h5py
import numpy as np
from helper.config_utils import CAMERA_CONFIG
from helper.extra_utils import NN_CONTROL_STATE

from scripts.act.infer import CONTROL_DT, OPERATION, ROOT, _config, _Controller, _InferenceTrace, _TaskRobot
from scripts.act.task_absolute import _ack, _vector, load_operation
from scripts.act.tracking_stall import _angle_deg
from scripts.act.xbox import rpy_matrix
from tools.diagnostics.task_absolute_check import terminal_keys


DATASET = ROOT / "tmp/act/datasets/95842424b6c1"
EPISODE = DATASET / "data/capstone_act_rgb/14.h5"
TIMING = DATASET / "timing/14.json"
ACT_TRACE = ROOT / "tmp/act/field-infer.Gj2BPi6u/action-tcp.json"
TARGET_COUNT = 34


def collection_reference(limits):
    with h5py.File(EPISODE, "r") as episode:
        targets = [limits.pose(target) for target in episode["tele_abs_control_0"][:TARGET_COUNT]]
        poses = episode["p_0"][:TARGET_COUNT]
        speeds = episode["pdot_0"][:TARGET_COUNT]
    timing = json.loads(TIMING.read_text())["frames"][:TARGET_COUNT]
    reference = []
    for target, pose, speed, frame in zip(targets, poses, speeds, timing):
        reference.append({
            "phase": "replay",
            "sdk_target_tcp_mm_deg": target.tolist(),
            "observed_tcp_mm_deg": pose.tolist(),
            "observed_tcp_velocity_mm_deg_s": speed.tolist(),
            "observation_host_s": frame["robot_observed_host_s"],
            "sdk_sent_host_s": frame["arm_sent_host_s"],
            "sdk_reply_host_s": frame["arm_accepted_host_s"],
            "sdk_acknowledged": True,
        })
    if len(reference) != TARGET_COUNT:
        raise ValueError("Expected all 34 recorded Episode 14 targets and observations")
    return targets, reference


def first_crossing(times, xs, level):
    for i in range(1, len(xs)):
        if xs[i - 1] < level <= xs[i]:
            fraction = (level - xs[i - 1]) / (xs[i] - xs[i - 1])
            return times[i - 1] + fraction * (times[i] - times[i - 1])
    return None


def tracking_summary(rows):
    commands = [row for row in rows if row.get("sdk_acknowledged")]
    observations = [row for row in rows if "observed_tcp_mm_deg" in row]
    active = [row for row in commands if row["phase"] in ("replay", "policy")]
    result = {"streamed_targets_acknowledged": len(active)}
    if not active or not observations:
        return result

    ack_times = [row["sdk_reply_host_s"] for row in commands]
    rotations = [rpy_matrix(np.deg2rad(row["sdk_target_tcp_mm_deg"][3:])) for row in commands]
    stable = []
    for row in observations:
        observed_at = row["observation_host_s"]
        index = bisect_right(ack_times, observed_at) - 1
        if index < 0:
            continue
        target = commands[index]["sdk_target_tcp_mm_deg"]
        actual = row["observed_tcp_mm_deg"]
        row["position_error_mm"] = float(np.linalg.norm(np.subtract(target[:3], actual[:3])))
        row["rotation_error_deg"] = float(_angle_deg(rotations[index], rpy_matrix(np.deg2rad(actual[3:]))))
        row["target_ack_age_ms"] = (observed_at - ack_times[index]) * 1000
        if row["phase"] in ("replay", "policy") and 330 <= target[0] <= 380:
            stable.append(row)

    result["stream_s"] = active[-1]["sdk_reply_host_s"] - active[0]["sdk_sent_host_s"]
    result["x330_to_380_ack_window_observations"] = len(stable)
    if stable:
        result["x330_to_380_ack_window"] = {
            "tcp_speed_median_mm_s": float(np.median([
                np.linalg.norm(row["observed_tcp_velocity_mm_deg_s"][:3]) for row in stable
            ])),
            "position_error_median_mm": float(np.median([row["position_error_mm"] for row in stable])),
            "rotation_error_median_deg": float(np.median([row["rotation_error_deg"] for row in stable])),
        }
    target_times = [row["sdk_reply_host_s"] for row in active]
    target_x = [row["sdk_target_tcp_mm_deg"][0] for row in active]
    observed_times = [row["observation_host_s"] for row in observations]
    observed_x = [row["observed_tcp_mm_deg"][0] for row in observations]
    delays = {}
    for x in (320, 340, 360, 375):
        target_at = first_crossing(target_times, target_x, x)
        actual_at = first_crossing(observed_times, observed_x, x)
        delays[str(x)] = None if target_at is None or actual_at is None else (actual_at - target_at) * 1000
    result["first_upward_crossing_delay_ms_by_x_mm"] = delays
    result["peak_observed_x_speed_mm_s"] = max(row["observed_tcp_velocity_mm_deg_s"][0] for row in observations)
    return result


class _FollowTrace(_InferenceTrace):
    phase = "replay"

    def observe(self, state, requested_at):
        super().observe(state, requested_at)
        self.current["phase"] = self.phase

    def save(self):
        self.metadata["tracking_summary"] = tracking_summary(self.rows)
        super().save()


class _FollowArm(_TaskRobot):
    def get_robot_data(self):
        requested_at = monotonic()
        state = super().get_robot_data()
        # Sample the existing mode check and Idle readback. No extra RPCs during stopping.
        if self.trace.phase != "replay" and "p" in state and "pdot" in state:
            self.trace.observe(state, requested_at)
        return state

    def stop_owned(self):
        if self.owns_teleop:
            self.trace.phase = "stop_readback"
        super().stop_owned()


class _FollowController(_Controller):
    def exec_soft_stop(self, last_action, control_period, mode="task_abs"):
        self.arm.trace.phase = "soft_stop"
        super().exec_soft_stop(last_action, control_period, mode)


class _RecordedTargets:
    use_gripper = False

    def __init__(self, targets, trace):
        self.targets = targets
        self.trace = trace
        self.reset()

    def reset(self):
        self.index = 0

    def __call__(self, **_):
        if self.index == len(self.targets):
            self.trace.current["phase"] = "replay_end"
            return {"robot_action_0": self.targets[-1], "control_state": NN_CONTROL_STATE.TASK_FINISH}
        target = self.targets[self.index]
        self.trace.current["source_frame"] = self.index
        self.index += 1
        return {"robot_action_0": target, "control_state": NN_CONTROL_STATE.TASK_IN_PROGRESS}


def run(trace_path, *, vel_ratio=None, acc_ratio=None):
    spec, limits = load_operation(OPERATION)
    robot, task = _config(EPISODE, spec, limits)
    limits = replace(
        limits,
        vel_ratio=limits.vel_ratio if vel_ratio is None else vel_ratio,
        acc_ratio=limits.acc_ratio if acc_ratio is None else acc_ratio,
    )
    control = robot.robot_params[robot.robot_ids[0]]["control"]
    control.update(vel_scale=limits.vel_ratio, acc_scale=limits.acc_ratio)
    task = replace(task, camera_config=CAMERA_CONFIG(cam_params={}))
    targets, reference = collection_reference(limits)
    metadata = {
        "mode": "task_abs", "dataset_id": DATASET.name, "episode": 14, "source_frames_inclusive": [0, 33],
        "control_dt_s": CONTROL_DT, "vel_ratio": limits.vel_ratio, "acc_ratio": limits.acc_ratio,
        "sdk_version": version("neuromeka"), "clock": "host monotonic seconds",
        "collection_reference": {"hdf5": str(EPISODE), "timing": str(TIMING), **tracking_summary(reference)},
        "interpretation": ("34 targets at 30 Hz may finish before speed reaches steady state. "
                           "A missing X crossing is unobserved. Collection continued beyond frame 33."),
    }
    if ACT_TRACE.is_file():
        prior = json.loads(ACT_TRACE.read_text())
        metadata["act_10_reference"] = {"trace": str(ACT_TRACE), **tracking_summary(prior["frames"])}

    disarm = Event()
    with ExitStack() as stack:
        lock = stack.enter_context((ROOT / ".act_deploy/task_absolute.lock").open("a"))
        flock(lock, LOCK_EX | LOCK_NB)
        stream = stack.enter_context(trace_path.open("x", encoding="utf-8"))
        trace = _FollowTrace(stream, metadata)
        stack.callback(trace.save)
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            previous = signal.signal(sig, lambda *_: disarm.set())
            stack.callback(signal.signal, sig, previous)

        arm = _FollowArm(spec["devices"]["ip"], limits, disarm, trace=trace)
        stack.callback(arm.close)
        state = arm.require_idle()
        filters = _ack(arm._sdk.get_teleop_params(), "GetTeleOpParams", read=True)
        metadata["teleop_params"] = filters
        metadata["teleop_params_observed_host_s"] = monotonic()
        _vector([filters[key] for key in ("smooth_factor", "cutoff_freq", "error_gain")], 3)
        for key in ("ref_frame", "tool_frame"):
            metadata[key] = _vector(state[key], 6).tolist()
            if np.any(metadata[key]):
                raise RuntimeError(f"{key} differs from the zero frame recorded for Episode 14")
        controller = _FollowController(robot, task, arm, cameras={})
        controller.nn_policy = _RecordedTargets(targets, trace)

        print(f"Task Absolute at 30 Hz, SDK speed/acceleration ratios {limits.vel_ratio:g} / {limits.acc_ratio:g}",
              flush=True)
        print(f"TeleOp parameters (read only): {filters}", flush=True)
        with terminal_keys() as read_key:
            print("DISARMED. At recorded Home with Mark7 open, press 2 for one 34-target replay. "
                  "Press 0, q or Ctrl+C to DISARM and exit.", flush=True)
            while not disarm.is_set():
                key = read_key()
                if key in ("0", "q"):
                    return
                if key == "2":
                    break
                disarm.wait(0.02)
            if disarm.is_set():
                return
            try:
                controller.exec_nn_control(len(targets) * CONTROL_DT + limits.rpc_s)
                while not controller.finished.wait(0.02):
                    if read_key() in ("0", "q"):
                        disarm.set()
            finally:
                metadata["operator_disarm_requested"] = disarm.is_set()
                disarm.set()
                controller.exec_nn_control_stop()
            if controller.error:
                metadata["controller_error"] = controller.error
                raise RuntimeError(controller.error)
            if not metadata["operator_disarm_requested"] and controller.nn_policy.index != len(targets):
                raise RuntimeError("Replay ended before all 34 recorded targets were sent")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", required=True, type=Path, help="Write a new JSON trace on exit")
    parser.add_argument("--vel-ratio", type=float, help="MoveTeleL speed ratio for this trial (default: 0.05)")
    parser.add_argument("--acc-ratio", type=float, help="MoveTeleL acceleration ratio for this trial (default: 0.5)")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.error("An interactive terminal is required for ARM and DISARM")
    try:
        run(args.trace, vel_ratio=args.vel_ratio, acc_ratio=args.acc_ratio)
    except Exception as exc:
        parser.exit(1, f"Task Absolute follow: {exc}\n")


if __name__ == "__main__":
    main()
