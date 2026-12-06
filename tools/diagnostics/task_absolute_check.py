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


def main():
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
