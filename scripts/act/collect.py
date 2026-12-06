"""Explicit RGB collection with the official ACT Collector and Capstone devices."""

import argparse
from contextlib import ExitStack, closing
from copy import deepcopy
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import sys
from time import monotonic, sleep

from scripts.act.dataset import CAMERAS, DEFAULT_ROOT, TASK, Dataset, create_dataset


ROOT = Path(__file__).resolve().parents[2]
OPERATION_PROFILE = ROOT / "scripts/act/team-operation.json"
WORK_START_TRIAL = ROOT / "scripts/act/work-start-trial.json"
QP_WORK_START_ROUTE = ROOT / "scripts/act/work-start-from-home.json"
MEASURED_TRANSLATION_PROFILE = ROOT / "scripts/act/measured-translation-trial.json"
# Only this pair of poses was compared against the bare-arm meshes for commissioning.
_REVIEWED_HOME = (0.005221, 40.003174, -129.99664, 90.00087, 0.000435, 90.507)
_REVIEWED_WORK_START = (43.849361, 22.962401, -137.340755, 66.737001, 48.938397, 123.705194)


def load_record_profile(limits_path, trial_direction):
    from scripts.act.task_absolute import load_operation

    if trial_direction is None:
        path = limits_path or OPERATION_PROFILE
        spec, limits = load_operation(path)
        return path, spec, limits
    if limits_path is not None or trial_direction not in ("from-home", "to-home"):
        raise ValueError("Choose one direction on the built-in low-speed work-start trial")
    spec, limits = load_operation(WORK_START_TRIAL)
    home, start = limits.home, limits.arm_start
    if (home is None or start is None or home.joints_deg != _REVIEWED_HOME or start.joints_deg != _REVIEWED_WORK_START
            or (home.vel_ratio, home.acc_ratio) != (5, 5)
            or max(home.tolerance_deg, start.tolerance_deg) > 0.5
            or start.movej_from_joints_deg or start.movej_exit_targets):
        raise ValueError("The trial requires the reviewed Home and work-start poses, locked routes, "
                         "MoveJ 5/5 and at most 0.5° joint tolerance")
    if trial_direction == "from-home":
        route = {"movej_from_joints_deg": [list(home.joints_deg)]}
    else:
        route = {"movej_exit_targets": ["home"]}
    spec["limits"]["arm_start"].update(route)
    return WORK_START_TRIAL, spec, replace(limits, arm_start=replace(start, **route))


def load_work_start_route(path, limits, ip):
    """Use only the selected robot's approved MoveJ settings in the general QP trial."""
    from scripts.act.task_absolute import load_operation

    route_spec, route_limits = load_operation(path or QP_WORK_START_ROUTE)
    if route_limits.arm_start is None or route_limits.home is None:
        raise ValueError("The work-start route profile must define arm_start and home")
    if ip != route_spec.get("devices", {}).get("ip"):
        if path is None:
            return limits, None
        raise ValueError("The selected robot IP differs from the work-start route profile")
    return replace(limits, home=route_limits.home, enable_p1=route_limits.enable_p1), route_limits.arm_start


def _save_record_trace(trace, path, trial_direction, spec, clean_exit):
    report = trace.save(path)
    print(f"Release trace saved to {path}", flush=True)
    if not (trial_direction and clean_exit):
        return
    target = "Work start" if trial_direction == "from-home" else "Home"
    if any(event["event"] == "work_start_movej_reached" and event["target"] == target
           for event in report["teleop_events"]):
        candidate = path.with_suffix(f".{trial_direction}.candidate.json")
        try:
            with candidate.open("x", encoding="utf-8") as output:
                json.dump(spec, output, indent=2, allow_nan=False)
                output.write("\n")
        except FileExistsError:
            print(f"Existing candidate preserved: {candidate}. No new candidate was written.", flush=True)
        else:
            print(f"Tested settings saved to {candidate}. Use for collection after on-site path approval.", flush=True)


def collection_config(run):
    import yaml
    from data_collector.config import CONFIGS
    from helper.config_utils import CAMERA_CONFIG

    devices = yaml.safe_load((ROOT / "ros2_ws/src/capstone_teleop/config/devices.yaml").read_text())
    config = deepcopy(CONFIGS["default"])
    config.task_config.name = TASK
    config.task_config.data_config.data_dir = str(run / "data")
    config.task_config.data_config.data_viz_dir = str(run / "viz")
    config.task_config.camera_config = CAMERA_CONFIG(
        cam_params={name: {"serial": devices[f"{name}_serial"], "enable_depth": False} for name in CAMERAS})
    config.data_to_collect["camera"] = {name: ["rgb", "intrinsics"] for name in CAMERAS}
    return config


def _read_joint_model(sdk, limits, dt, profile, solver):
    """Read active geometry and joint bounds once, before the trial starts."""
    from scripts.act.joint_teleop import IncrementalJointQP, Indy7Kinematics, JointTeleop
    from scripts.act.task_absolute import _DeadlineStub

    config = sdk.config
    sdk.config = _DeadlineStub(config, limits.rpc_s)
    try:
        mdh = sdk.get_kinematics_params()["mdh"]
        joint_limits = sdk.get_safety_limits()
    finally:
        sdk.config = config
    profile["joint_model"] = {"mdh": mdh, "joint_lower_limits": joint_limits["joint_lower_limits"],
                              "joint_upper_limits": joint_limits["joint_upper_limits"]}
    if solver == "team_qp":
        return Indy7Kinematics(mdh, joint_limits)
    if solver == "mobility_qp":
        model = IncrementalJointQP(mdh, joint_limits, max_translation_mm=limits.linear_mm_s * dt,
                                   max_rotation_deg=limits.angular_deg_s * dt)
        profile["joint_absolute"]["weights_m_per_rad"] = {
            "operator_rotation": model.max_translation / model.max_rotation,
            "zero_spin": model.zero_spin_weight, "joint": model.joint_weight,
            "secondary_tilt": model.tilt_weight, "secondary_yaw": model.yaw_weight,
        }
        profile["joint_absolute"]["range_weight"] = model.range_weight
        return model
    return JointTeleop(mdh, joint_limits)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    motion = parser.add_mutually_exclusive_group()
    motion.add_argument("--limits", type=Path, help="select an explicit operation JSON (default: team-operation.json)")
    motion.add_argument("--trial-work-start-movej", choices=("from-home", "to-home"),
                        help="authorize one direction for this session at MoveJ 5/5; request motion on the Xbox")
    motion.add_argument("--trial-joint", dest="joint_solver", action="store_const", const="exact_ik",
                        help="use measured TCP input and PC IK with SDK Joint Absolute for this session")
    motion.add_argument("--trial-qp", dest="joint_solver", action="store_const", const="mobility_qp",
                        help="prioritize Xbox motion with incremental QP and SDK Joint Absolute")
    motion.add_argument("--team-qp", choices=("low", "native"), nargs="?", const="native",
                        help="team 30 Hz Joint Relative (default: native 0.8/1.0; low: 0.10/0.5)")
    parser.add_argument("--work-start-route", type=Path, metavar="PROFILE",
                        help="override the legacy --trial-qp Home-to-work-start View+A route")
    parser.add_argument("--ip", help="override devices.ip in the operation JSON")
    parser.add_argument("--xbox", help="override devices.xbox in the operation JSON")
    parser.add_argument("--share-code", type=int, help="override devices.share_code in the operation JSON")
    parser.add_argument("--mark7-port", help="override devices.mark7_port in the operation JSON")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--dataset", metavar="ID", help="append to a managed dataset")
    output.add_argument("--new-dataset", metavar="NAME", help="create a managed dataset")
    output.add_argument("--run-dir", type=Path, help="new legacy capture directory")
    parser.add_argument("--dataset-root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--gui", action="store_true", help="open Recorder controls and RGB previews")
    parser.add_argument("--release-trace", type=Path, metavar="NEW_JSON",
                        help="save bounded input, arm and Home diagnostics after the session closes")
    args = parser.parse_args()
    if args.work_start_route is not None and args.joint_solver != "mobility_qp":
        parser.error("--work-start-route requires --trial-qp")
    if not (args.gui or args.dataset or args.new_dataset is not None or args.run_dir):
        parser.error("choose --dataset, --new-dataset, --gui or --run-dir")
    if args.gui and args.run_dir:
        parser.error("--gui uses managed datasets")
    if not sys.stdin.isatty():
        parser.error("an operator terminal is required")
    if args.release_trace is not None:
        path = args.release_trace
        if path.exists() or path.is_symlink() or not path.parent.is_dir():
            parser.error("choose a new release trace file in an existing directory")

    # Official episode plots are files, independent of the Tk operator view.
    os.environ["MPLBACKEND"] = "Agg"
    if args.joint_solver:
        args.limits = MEASURED_TRANSLATION_PROFILE
    try:
        args.limits, spec, limits = load_record_profile(args.limits, args.trial_work_start_movej)
    except (OSError, TypeError, KeyError, ValueError) as exc:
        path = args.limits or (WORK_START_TRIAL if args.trial_work_start_movej else OPERATION_PROFILE)
        parser.error(f"{path}: {exc}")
    if spec.get("controller") == "team_qp":
        args.joint_solver = "team_qp"
        args.team_qp = args.team_qp or "native"
        if args.team_qp == "low":
            limits = replace(limits, vel_ratio=0.10, acc_ratio=0.5)
    devices = spec.get("devices", {})
    if not isinstance(devices, dict):
        parser.error(f"{args.limits}: devices must be a JSON object")
    if args.trial_work_start_movej and args.ip not in (None, devices.get("ip")):
        parser.error("The work-start trial uses the robot IP in the built-in trial profile")
    args.movej_work_start = None
    if args.joint_solver == "team_qp":
        from scripts.act.task_absolute import ArmStart

        # The direct return from the retired work-start pose was never commissioned.
        # Keep only that existing Home exclusion, without loading the trial route.
        args.movej_work_start = ArmStart(_REVIEWED_WORK_START, tolerance_deg=0.5)
    elif args.joint_solver == "mobility_qp":
        try:
            limits, args.movej_work_start = load_work_start_route(args.work_start_route, limits,
                                                                  args.ip or devices.get("ip"))
        except (OSError, TypeError, KeyError, ValueError) as exc:
            parser.error(f"{args.work_start_route or QP_WORK_START_ROUTE}: {exc}")
    for option in ("ip", "xbox", "mark7_port"):
        value = getattr(args, option)
        if value is None:
            value = devices.get(option)
        if not isinstance(value, str) or not value.strip():
            parser.error(f"set devices.{option} in {args.limits} or pass --{option.replace('_', '-')}")
        setattr(args, option, value.strip())
    if args.share_code is None:
        args.share_code = devices.get("share_code")
    if args.share_code is not None and type(args.share_code) is not int:
        parser.error(f"{args.limits}: devices.share_code must be an integer or null")
    if args.trial_work_start_movej:
        spec["devices"] = dict(devices, ip=args.ip, xbox=args.xbox, mark7_port=args.mark7_port,
                               share_code=args.share_code)
    if args.gui:
        from scripts.act.recorder_gui import RecorderWindow

        gui = RecorderWindow(args.dataset_root)
        if args.dataset or args.new_dataset is not None:
            gui.message = "Connecting devices…"
        return gui.run(lambda: _collect(args, spec, limits, gui))
    return _collect(args, spec, limits, gui=None)


def _collect(args, spec, limits, gui):
    with ExitStack() as writer:
        dataset = None
        if args.run_dir:
            run = args.run_dir.resolve()
            run.mkdir()
            (run / "timing").mkdir()
        else:
            dataset_id = args.dataset
            if args.new_dataset is not None:
                dataset_id = create_dataset(args.dataset_root, args.new_dataset)
            if dataset_id:
                dataset = Dataset(args.dataset_root, dataset_id)
            else:
                dataset = _choose_dataset(gui, args.dataset_root)
                if dataset is None:
                    return 0
            writer.callback(dataset.close)
            run = dataset.path
            if gui is not None:
                gui.message = "Connecting devices…"
        return _record(args, run, spec, limits, dataset, writer, gui)


def _open_choice(root, command, value):
    dataset_id = create_dataset(root, value) if command == "create" else value
    return Dataset(root, dataset_id)


def _choose_dataset(gui, root):
    while not gui.closed.is_set() and gui.pending_signal is None:
        command, value = gui.take_command()
        if command in ("create", "select"):
            try:
                return _open_choice(root, command, value)
            except (OSError, KeyError, ValueError) as exc:
                gui.message = str(exc)
        sleep(0.05)
    return None


def _gui_key(gui, session, writer, root):
    command, value = gui.take_command()
    if command in ("save", "discard"):
        if session.pending_episode and value is session._recording_timing.rows:
            return "s" if command == "save" else "e"
    elif command in ("create", "select"):
        if (session.phase != "disarmed" or session.pending_episode
                or session._collection_triggered or session.saving_episode):
            return ""
        if command == "select" and value == session.dataset.path.name:
            return ""
        try:
            dataset = _open_choice(root, command, value)
            if session.select_dataset(dataset):
                writer.close()
                writer.callback(dataset.close)
                gui.message = ""
                print(f"Dataset selected: {dataset.path}", flush=True)
            else:
                dataset.close()
        except (OSError, KeyError, ValueError) as exc:
            gui.message = str(exc)
    return ""


def _record(args, run, spec, limits, dataset, writer, gui):
    from communication.robot import Robot
    from evdev import ecodes
    from scripts.act.mark7 import Mark7Client
    from scripts.act.recording_timing import RecordingTiming, TimedCamera
    from scripts.act.task_absolute import guarded_xbox_scheduler
    from scripts.act.xbox import EvdevXbox, XboxDevice
    from tools.diagnostics.task_absolute_check import terminal_keys

    if gui is not None and gui.pending_signal is not None:
        return 0
    config = collection_config(run)
    team = None
    if args.joint_solver == "team_qp":
        from scripts.act.team_joint import TeamJointTeleop

        team = TeamJointTeleop()
        config.robot_config = replace(config.robot_config, control_dt=1. / team.parameters["control_hz"])
    with ExitStack() as devices:
        trace = None
        profile = {}
        clean_exit = False
        if args.release_trace is not None or limits.detect_tracking_stall or args.trial_work_start_movej or args.joint_solver:
            from tools.diagnostics.release_trace import ReleaseTrace, trial_trace_path

            trace_path = args.release_trace or trial_trace_path()
            profile = {
                "path": str(args.limits.resolve()), "control_dt_s": config.robot_config.control_dt,
                "translation_reference": ("origin_plus_cumulative_joint_offset" if team is not None
                                          else spec["xbox"].get("translation_reference", "previous_target")),
                ("joint_relative" if team is not None else "joint_absolute" if args.joint_solver else "task_absolute"): {
                    "vel_ratio": limits.vel_ratio, "acc_ratio": limits.acc_ratio},
                "tracking_limit": None if team is not None else spec["limits"].get("tracking_limit"),
                "detect_tracking_stall": limits.detect_tracking_stall,
                **({"arm_start": spec["limits"]["arm_start"]} if limits.arm_start is not None else {}),
                **({"trial_work_start_movej": args.trial_work_start_movej} if args.trial_work_start_movej else {}),
                "movej": (None if limits.home is None else
                          {"vel_ratio": limits.home.vel_ratio, "acc_ratio": limits.home.acc_ratio}),
            }
            if args.joint_solver:
                profile["joint_relative" if team is not None else "joint_absolute"].update(
                    solver=args.joint_solver,
                    qdes_source="Pre-send GetControlData observation if available; SDK 3.4.2.2 omits qdes.",
                )
            if team is not None:
                profile["team_parameters"] = team.parameters
                profile["team_sdk_speed"] = args.team_qp
                profile["tcp_step_limit_applied"] = False
                profile["home_locked_origin"] = {"joints_deg": list(args.movej_work_start.joints_deg),
                                                 "tolerance_deg": args.movej_work_start.tolerance_deg}
            elif args.movej_work_start is not None:
                profile["work_start_route"] = {"path": str((args.work_start_route or QP_WORK_START_ROUTE).resolve()),
                                               "home": asdict(limits.home), "enable_p1": limits.enable_p1,
                                               "routes": asdict(args.movej_work_start)}
            trace = ReleaseTrace(profile=profile)

            def save_trace(exc_type, exc, traceback):
                _save_record_trace(trace, trace_path, args.trial_work_start_movej, spec, clean_exit and exc_type is None)

            devices.push(save_trace)
        source = devices.enter_context(closing(EvdevXbox.connect(args.xbox, share_code=args.share_code)))
        if source.device.info.bustype != ecodes.BUS_USB:
            raise ValueError("Expected an evdev USB device")
        xbox = XboxDevice(source, control_dt=config.robot_config.control_dt, **spec["xbox"])
        if trace is not None:
            source.capture_raw_axes = True
            xbox.input_observer = trace.observe_input
        mark7 = devices.enter_context(closing(Mark7Client.connect(args.mark7_port)))
        cameras = {}
        for name, params in config.task_config.camera_config.cam_params.items():
            camera = TimedCamera(params["serial"])
            devices.callback(camera.stop)
            cameras[name] = camera
            camera.start()
        deadline = monotonic() + 8.
        while pending := [camera.serial for camera in cameras.values() if not camera.ready]:
            if gui is not None and gui.pending_signal is not None:
                return 0
            if monotonic() >= deadline:
                raise RuntimeError(f"Timed out waiting for first RGB frame from RealSense {', '.join(pending)}")
            sleep(0.05)
        if gui is not None and gui.pending_signal is not None:
            return 0
        robot = Robot(robot_ip=args.ip, gripper_config=None)
        joint_controller = (_read_joint_model(robot.robot_client, limits, config.robot_config.control_dt,
                                              profile, args.joint_solver)
                            if args.joint_solver else None)
        timing = RecordingTiming(run / "timing", cameras,
                                 action_source=("fk_of_origin_plus_acked_move_tele_j_rel" if team is not None
                                                else "fk_of_acked_move_tele_j" if args.joint_solver else None),
                                 joint_solver=args.joint_solver,
                                 control_dt_s=config.robot_config.control_dt if team is not None else None)
        lock = ROOT / ".act_deploy/task_absolute.lock"
        with guarded_xbox_scheduler(config, robot=robot, xbox=xbox, mark7=mark7, limits=limits,
                                    lock_path=lock, camera=cameras, recording_timing=timing,
                                    release_trace=trace, joint_controller=joint_controller,
                                    work_start_route=args.movej_work_start, team_controller=team,
                                    operational_team=team is not None) as session:
            if team is not None:
                profile["initial_translation_mm_s"] = 1000. * xbox.translation_speed
            if args.joint_solver:
                state = session.latest_robot_state
                frames = {key: state.get(key) for key in ("ref_frame", "tool_frame")}
                profile["startup_frames"] = frames
                print(f"Joint control uses base / flange. Controller ref_frame={frames['ref_frame']}, "
                      f"tool_frame={frames['tool_frame']}.", flush=True)
            if dataset is not None and not session.select_dataset(dataset):
                raise RuntimeError("Could not attach the selected Dataset to the Collector")
            read_gui_key = None
            pending_signal = None
            if gui is not None:
                gui.cameras = cameras
                gui.message = ""
                gui.session = session
                xbox.recorder_action = lambda: gui.take_button(timing.rows)
                read_gui_key = lambda: _gui_key(gui, session, writer, args.dataset_root)
                pending_signal = lambda: gui.pending_signal
            backend = {None: "Task Absolute", "exact_ik": "PC IK / Joint Absolute",
                       "mobility_qp": "Mobility QP / Joint Absolute",
                       "team_qp": "Team QP / Joint Relative (30 Hz)"}[args.joint_solver]
            print(f"Motion profile: {args.limits.resolve()} ({backend} SDK vel_ratio={limits.vel_ratio:g}, "
                  f"acc_ratio={limits.acc_ratio:g}). Output: {run}.", flush=True)
            if team is not None:
                print(f"Automatic ARM requires neutral input. Translation {profile['initial_translation_mm_s']:g} mm/s. "
                      "Share = ARM/DISARM; View+Y = Home; Menu = record from Home/stop; s/e = save/discard.", flush=True)
            else:
                print("DISARM on entry. Share = ARM/DISARM; Menu = record/stop; s/e = save/discard.", flush=True)
            if limits.arm_start is not None:
                if args.trial_work_start_movej:
                    print(f"Session-only MoveJ trial {args.trial_work_start_movej} at 5/5. "
                          "Wait for operator request.", flush=True)
                print(f"Every Share ARM requires the work start. J1–J6 (deg) "
                      f"{list(limits.arm_start.joints_deg)}, ±{limits.arm_start.tolerance_deg:g}° per joint.",
                      flush=True)
            route = args.movej_work_start or limits.arm_start
            if team is None and route is not None and limits.home is not None:
                origins = (f"Home (±{route.tolerance_deg:g}° per joint)"
                           if route.movej_from_joints_deg == (limits.home.joints_deg,)
                           else str(len(route.movej_from_joints_deg)))
                print(f"View+A = work start. Approved MoveJ origins: {origins}. "
                      f"Work-start exits: {', '.join(route.movej_exit_targets) or 'locked'}.", flush=True)
            with terminal_keys() as read_key:
                ok = session.run(read_key, read_gui_key=read_gui_key, pending_signal=pending_signal)
            clean_exit = ok and session.phase == "disarmed" and session.stop_confirmed
            print(f"phase={session.phase}, idle_stop_confirmed={session.stop_confirmed}, error={session.error}")
            return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
