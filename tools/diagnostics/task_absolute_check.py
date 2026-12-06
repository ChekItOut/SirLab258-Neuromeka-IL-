"""Explicit STEP 09-B diagnostics. The motion check uses the guarded official Collector."""

import argparse
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from importlib.metadata import version
import json
import os
from pathlib import Path
from select import select
import sys
import termios
from time import monotonic, sleep
import tty


@contextmanager
def terminal_keys():
    fd = sys.stdin.fileno()
    settings = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        yield lambda: os.read(fd, 1).decode("ascii", errors="replace") if select([fd], [], [], 0)[0] else ""
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, settings)


def inspect_sdk(ip, rpc_s, *, fault_details=False):
    import grpc
    from neuromeka import IndyDCP3
    from scripts.act.task_absolute import _DeadlineStub, _ack

    sdk = IndyDCP3(robot_ip=ip)
    for service in ("control", "rtde", "config"):
        setattr(sdk, service, _DeadlineStub(getattr(sdk, service), rpc_s))
    reads = (
        ("control", sdk.get_robot_data), ("motion", sdk.get_motion_data),
        ("teleop", sdk.get_teleop_state),
    )
    if fault_details:
        sdk.device = _DeadlineStub(sdk.device, rpc_s)
        reads += (("stop", sdk.get_stop_state), ("violation", sdk.get_violation_data),
                  ("desired_measured", sdk.get_control_state), ("servos", sdk.get_servo_data),
                  ("safety_function", sdk.get_safety_function_state), ("safety_control", sdk.get_safety_control_data),
                  ("violation_queue", sdk.get_violation_message_queue), ("control_info", sdk.get_control_info),
                  ("joint_limits", sdk.get_joint_limit_config), ("safety_limits", sdk.get_safety_limits),
                  ("safety_stop_config", sdk.get_safety_stop_config), ("tool_property", sdk.get_tool_property),
                  ("load_factors", sdk.get_load_factors), ("collision_model", sdk.get_collision_model_state),
                  ("collision_policy", sdk.get_coll_policy), ("teleop_params", sdk.get_teleop_params),
                  ("program", sdk.get_program_data))
    else:
        reads += (("controller_home", sdk.get_home_pos),)
    from tools.diagnostics.release_trace import host_clock_anchor

    result = {"host_clock": host_clock_anchor(), "sdk_version": version("neuromeka")}
    requested_at, observed_at, failures = {}, {}, {}
    for key, read in reads:
        requested_at[key] = monotonic()
        try:
            result[key] = _ack(read(), key, read=True)
        except (RuntimeError, grpc.RpcError) as exc:
            if not fault_details:
                raise
            failures[key] = str(exc)
        finally:
            observed_at[key] = monotonic()
    result["requested_host_s"] = requested_at
    result["observed_host_s"] = observed_at
    if failures:
        result["read_errors"] = failures
    print(json.dumps(result, indent=2))


def inspect_xbox(path, share_code):
    from scripts.act.xbox import EvdevXbox

    xbox = EvdevXbox.connect(path, share_code=share_code)
    print(xbox.device.name, xbox.device.info, flush=True)
    previous = None
    try:
        while True:
            sample = replace(xbox.read(), timestamp=0)
            if sample != previous:
                print(sample, flush=True)
                previous = sample
            sleep(0.05)
    except KeyboardInterrupt:
        return
    finally:
        xbox.close()


def check_motion(ip, path, share_code, config_path, trace_path=None):
    from communication.robot import Robot
    from data_collector.config import CONFIGS
    from helper.config_utils import CAMERA_CONFIG
    from scripts.act.task_absolute import guarded_xbox_scheduler, load_operation
    from scripts.act.xbox import EvdevXbox, XboxDevice

    spec, limits = load_operation(config_path)
    root = Path(__file__).resolve().parents[2]
    work = root / "tmp/act/step09b"
    lock = root / ".act_deploy/task_absolute.lock"
    config = deepcopy(CONFIGS["default"])
    config.task_config.camera_config = CAMERA_CONFIG(cam_params={})
    config.task_config.data_config.data_dir = str(work / "discard-only")
    config.task_config.data_config.data_viz_dir = str(work / "discard-only-viz")
    config.data_to_collect["camera"] = {}
    if not sys.stdin.isatty():
        raise ValueError("STEP 09-B motion check requires an operator terminal")
    trace = None
    if trace_path is not None or limits.detect_tracking_stall:
        from tools.diagnostics.release_trace import ReleaseTrace, trial_trace_path

        trace_path = trace_path or trial_trace_path()
        if trace_path.exists() or trace_path.is_symlink() or not trace_path.parent.is_dir():
            raise ValueError("Choose a new release trace file in an existing directory")
        trace = ReleaseTrace(profile={"path": str(config_path.resolve()), "control_dt_s": config.robot_config.control_dt,
                                      "detect_tracking_stall": limits.detect_tracking_stall})
    print("DISARM on entry. Camera and Mark7 are absent. Episodes can only be discarded.", flush=True)
    source = EvdevXbox.connect(path, share_code=share_code)
    try:
        from evdev import ecodes

        if source.device.info.bustype != ecodes.BUS_USB:
            raise ValueError("Expected an evdev USB device")
        xbox = XboxDevice(source, control_dt=config.robot_config.control_dt, **spec["xbox"])
        if trace is not None:
            source.capture_raw_axes = True
            xbox.input_observer = trace.observe_input
        robot = Robot(robot_ip=ip, gripper_config=None)
        with guarded_xbox_scheduler(
            config, robot=robot, xbox=xbox, mark7=None, limits=limits, lock_path=lock, release_trace=trace,
        ) as session, terminal_keys() as read_key:
            print("Before the first movement, verify mode and stop with Share twice, without Menu.", flush=True)
            ok = session.run(read_key, allow_save=False)
            print(f"phase={session.phase}, idle_stop_confirmed={session.stop_confirmed}, error={session.error}")
            return 0 if ok else 1
    finally:
        source.close()
        if trace is not None:
            trace.save(trace_path)
            print(f"Release trace saved to {trace_path}", flush=True)


def replay_joint_targets(trace_path, model_path, held_frames=None):
    """Replay recorded goals with ideal joint tracking, without constructing any device."""
    from itertools import groupby

    import numpy as np
    from scripts.act.joint_teleop import JointTeleop
    from tools.diagnostics.release_trace import _pose_delta

    trace = json.loads(trace_path.read_text())
    captured = trace["profile"].get("joint_model")
    if model_path is None and captured is not None:
        arm = JointTeleop(captured["mdh"], captured)
    else:
        model_path = model_path or Path(__file__).resolve().parents[2] / "tmp/act/ga12-investigation-kinematics.json"
        calibration = json.loads(model_path.read_text())
        arm = JointTeleop(calibration["get_kinematics_params"]["mdh"], calibration["get_safety_limits"])
    period = trace["profile"]["control_dt_s"]
    rows = trace["frames"]
    if held_frames:
        if len({r["episode"] for r in rows}) != 1 or trace["profile"].get("translation_reference") != "measured_tcp":
            raise ValueError("Held-input replay requires one measured_tcp episode")
        first, last = held_frames
        rows = [r for r in rows if first <= r["frame"] <= last]
        if ([r["frame"] for r in rows] != list(range(first, last + 1)) or not rows
                or any(not np.any(r["translation_input"]) or np.any(r["rotation_input"]) for r in rows)):
            raise ValueError("Select consecutive frames with translation and no rotation input")
    if not rows:
        raise ValueError("Trace has no command frames")
    episodes = []
    for episode, stream in groupby(rows, key=lambda r: r["episode"]):
        samples = list(stream)
        seed = np.array(samples[0]["measured_joints_deg"], dtype=float)
        initial_pose = arm.pose(seed)
        applied = initial_pose.copy()
        path, errors, durations, intervals = [seed], [], [], []
        step_speeds, steps = [], []
        result = {"episode": episode, "input_frames": len(samples)}
        # Summarize real Joint Absolute evidence separately from the ideal replay
        # below, which ends at the first unsolved original request.
        accepted = [row for row in samples if row.get("acked") and "target_joints_deg" in row]
        if len(accepted) >= 2:
            for label, values, clock in (("command", "target_joints_deg", "sent_at_s"),
                                         ("feedback", "measured_joints_deg", "observation_at_s")):
                times = np.diff([row[clock] for row in accepted])
                steps_deg = np.diff([row[values] for row in accepted], axis=0)
                usable = times > 0
                if np.any(usable):
                    speeds = steps_deg[usable] / times[usable, None]
                    result[f"recorded_peak_{label}_deg_s"] = np.max(np.abs(speeds), axis=0).tolist()
        for row in samples:
            if str(row["sdk_code"]) != "0":
                result["end_reason"] = f'Original SDK command unconfirmed at frame {row["frame"]}'
                break
            request = np.array(row.get("requested_tcp_mm_deg", row["target_tcp_mm_deg"]), dtype=float)
            if held_frames:
                delta = request[:3] - row["measured_tcp_mm_deg"][:3]
                request[:3] = applied[:3] + delta
            start = monotonic()
            try:
                q_wire, next_pose = arm.command(path[-1], request)
            except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
                result.update(first_unsolved_frame=row["frame"], end_reason=str(exc))
                break
            durations.append(1000 * (monotonic() - start))
            step_speeds.append(np.abs(q_wire - path[-1]) / period)
            steps.append(_pose_delta(applied, next_pose))
            applied = next_pose
            path.append(q_wire)
            errors.append(_pose_delta(applied, request))
            if row.get("frame_interval_s") is not None:
                intervals.append(1000 * row["frame_interval_s"])
        joints = np.array(path)
        result.update(solved_frames=len(errors), modeled_xyz_change_mm=(applied[:3] - initial_pose[:3]).tolist(),
                      q_min_deg=joints.min(axis=0).tolist(), q_max_deg=joints.max(axis=0).tolist())
        if errors:
            result.update(max_request_fk_error_mm_deg=np.max(errors, axis=0).tolist(),
                          max_applied_tcp_step_mm_deg=np.max(steps, axis=0).tolist(),
                          peak_command_deg_s_at_nominal_period=np.max(step_speeds, axis=0).tolist(),
                          prepare_ms_p50_p95_max=np.percentile(durations, [50, 95, 100]).tolist())
        if intervals:
            result["original_frame_ms_p50_p95"] = np.percentile(intervals, [50, 95]).tolist()
        if held_frames:
            result["whole_segment_requested_xyz_mm"] = np.sum(
                [np.subtract(r["target_tcp_mm_deg"][:3], r["measured_tcp_mm_deg"][:3]) for r in samples],
                axis=0).tolist()
        episodes.append(result)
    return {"trace": str(trace_path), "nominal_period_s": period,
            "input": "measured-relative increments" if held_frames else "absolute recorded TCP goals",
            "tracking_assumption": "previous float32 joint command attained instantly",
            "episodes": episodes}


def main():
    if sys.argv[1:2] == ["replay-joint"]:
        replay = argparse.ArgumentParser(prog="act replay-joint", description=replay_joint_targets.__doc__)
        replay.add_argument("trace", type=Path)
        replay.add_argument("--kinematics", type=Path, help="override the recorded or historical controller model")
        replay.add_argument("--held-frames", type=int, nargs=2, metavar=("FIRST", "LAST"),
                            help="reapply measured-relative translation increments from the predicted TCP")
        args = replay.parse_args(sys.argv[2:])
        print(json.dumps(replay_joint_targets(args.trace, args.kinematics, args.held_frames),
                         indent=2, allow_nan=False))
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sdk-status", action="store_true", help="read-only IndyDCP3 status")
    mode.add_argument("--xbox-status", action="store_true", help="read-only evdev input until Ctrl+C")
    mode.add_argument("--arm-check", type=Path, metavar="APPROVED_JSON", help="explicitly allow STEP 09-B movement")
    parser.add_argument("--ip")
    parser.add_argument("--xbox")
    parser.add_argument("--share-code", type=int)
    parser.add_argument("--rpc-s", type=float)
    parser.add_argument("--fault-details", action="store_true",
                        help="with --sdk-status, include desired motion, protection events, tool and limit settings")
    parser.add_argument("--release-trace", type=Path, metavar="NEW_JSON",
                        help="with --arm-check, save bounded release timing diagnostics after exit")
    args = parser.parse_args()
    if args.release_trace is not None and args.arm_check is None:
        parser.error("--release-trace requires --arm-check")
    if args.fault_details and not args.sdk_status:
        parser.error("--fault-details requires --sdk-status")
    if args.sdk_status:
        if not args.ip or args.rpc_s is None:
            parser.error("--sdk-status requires --ip and --rpc-s")
        from scripts.act.task_absolute import _positive
        _positive(args.rpc_s)
        inspect_sdk(args.ip, args.rpc_s, fault_details=args.fault_details)
    elif not args.xbox:
        parser.error("--xbox is required")
    elif args.xbox_status:
        inspect_xbox(args.xbox, args.share_code)
    elif not args.ip:
        parser.error("--arm-check requires --ip")
    else:
        return check_motion(args.ip, args.xbox, args.share_code, args.arm_check, args.release_trace)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
