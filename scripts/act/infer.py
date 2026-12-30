"""Run the pinned local ACT controller with the Capstone Task Absolute boundary."""

import argparse
from contextlib import ExitStack, nullcontext
from dataclasses import replace
from fcntl import LOCK_EX, LOCK_NB, flock
from functools import partial
import json
from math import isfinite
from pathlib import Path
import signal
import sys
from threading import Event
from time import monotonic, sleep

import yaml
from communication.robot import Robot
from helper.config_utils import CAMERA_CONFIG, MODEL_CONFIG, ROBOT_CONFIG, TASK_CONFIG
from helper.extra_utils import NN_CONTROL_STATE, ROBOT_STATE
from middle_level_controller.act_il.controller import NN_controller
from middle_level_controller.act_il.model import NN_policy
from neuromeka import StopCategory, control_msgs

from scripts.act.dataset import CAMERAS
from scripts.act.experiment_zones import AREAS, ZONE_HINT
from scripts.act.integration import bind_local_mark7_policy, bind_training_rgb_resize
from scripts.act.mark7 import Mark7Client
from scripts.act.recording_timing import TimedCamera
from scripts.act.series_gate import check_series_gate
from scripts.act.task_absolute import _ARM_READBACK_S, _DeadlineStub, _GuardedScheduler, _ack, _vector, load_operation
from tools.diagnostics.task_absolute_check import terminal_keys


ROOT = Path(__file__).resolve().parents[2]
OPERATION = ROOT / ".act_deploy/operation.json"
CONTROL_DT = 1 / 30


class _Disarmed(Exception):
    """The operator requested DISARM."""


class _InferenceTrace:
    """Buffer the existing observations and commands until the robot has stopped."""

    def __init__(self, stream, metadata, *, basket_position=None, experiment=None):
        self.stream, self.metadata = stream, metadata
        self.experiment = experiment
        self.rows = []
        self.current = None
        self.export_predictions = None
        self.policy_inputs = None
        self.field = None
        if basket_position is not None:
            self.field = {"basket_position": basket_position, "outcome": None, "stop_reason": None,
                          "termination": "not_started", "stop_confirmed": False}
            self.metadata["field_trial"] = self.field

    def observe(self, state, requested_at):
        self.current = {
            "phase": "policy", "observation_requested_host_s": requested_at,
            "observation_host_s": monotonic(), "observed_tcp_mm_deg": state["p"],
            "observed_tcp_velocity_mm_deg_s": state["pdot"],
        }
        if self.field is not None:
            self.current.update(observed_q_deg=state["q"], observed_qdot_deg_s=state["qdot"],
                                observed_op_state=state["op_state"], observed_locked_joint=state.get("locked_joint"))
        self.rows.append(self.current)

    def command(self, target):
        row = self.current
        if row is None:
            row = {"phase": "soft_stop"}
            self.rows.append(row)
        row.update(sdk_target_tcp_mm_deg=target, sdk_acknowledged=False)
        return row

    def save(self):
        if self.export_predictions is not None:
            try:
                self.export_predictions()
            except Exception as exc:
                self.field["prediction_export_error"] = str(exc) or type(exc).__name__
        if self.policy_inputs is not None:
            try:
                self.policy_inputs.save()
            except Exception as exc:
                self.field["policy_input_export_error"] = str(exc) or type(exc).__name__
        json.dump({"metadata": self.metadata, "frames": self.rows}, self.stream, indent=2)
        self.stream.write("\n")

    def record_field_result(self):
        if not self.rows or not self.field["stop_confirmed"]:
            return
        try:
            while True:
                outcome = input("Task outcome [success/failure/unknown, Enter=unknown]: ").strip().lower()
                if outcome in ("success", "failure", "unknown", ""):
                    break
            self.field["outcome"] = outcome or "unknown"
            self.field["stop_reason"] = input("Field stop reason [Enter=unrecorded]: ").strip() or None
        except (EOFError, KeyboardInterrupt):
            pass


class _TracedPolicy(NN_policy):
    def __init__(self, robot_config, task_config, trace):
        super().__init__(robot_config, task_config)
        self.trace = trace

    def __call__(self, **kwargs):
        row = self.trace.current if self.trace is not None else None
        if row is None:
            return super().__call__(**kwargs)
        row.update(chunk_start=not self.policy._action_queue, policy_started_host_s=monotonic())
        try:
            if self.trace.policy_inputs is not None:
                previous = self.prev_gripper_cmd[0].tolist() if self.use_gripper else None
                self.trace.policy_inputs.begin(row, previous)
            if self.trace.experiment is not None:
                self.trace.experiment.observe(row)
            output = super().__call__(**kwargs)
            if self.trace.experiment is not None:
                self.trace.experiment.action(row)
            if self.trace.field is not None and self.use_gripper:
                row["gripper_command"] = int(output["gripper_action_0"])
            return output
        finally:
            row["policy_finished_host_s"] = monotonic()


class _TaskRobot(Robot):
    # Optional observers, shared with a conditioned policy for one run.
    command_clock = None
    task_history = None
    # Reuse the Recorder's SDK readback rules with no Collector trace or Xbox state.
    get_robot_data = _GuardedScheduler.get_robot_data
    _is_approved_ga12 = _GuardedScheduler._is_approved_ga12
    _require_ready_drives = _GuardedScheduler._require_ready_drives
    _motion_data = _GuardedScheduler._motion_data
    _is_idle = _GuardedScheduler._is_idle
    require_idle = _GuardedScheduler._require_idle
    _is_teleop_mode = _GuardedScheduler._is_teleop_mode

    def __init__(self, ip, limits, disarm, trace=None):
        super().__init__(robot_ip=ip, gripper_config=None)
        self._sdk = self.robot_client
        for name in ("control", "rtde", "config"):
            setattr(self._sdk, name, _DeadlineStub(getattr(self._sdk, name), limits.rpc_s))
        self.limits = limits
        self.disarm = disarm
        self.trace = trace
        self.experiment = trace.experiment if trace is not None else None
        self.owns_teleop = False
        self.last_target = None
        self._method = control_msgs.TELE_TASK_ABSOLUTE
        self._connection_flag_optional = None
        self._release_trace = self._stall_detector = self._recording_timing = None
        self.operational_team = False

    def close(self):
        for name in ("boot", "control", "device", "config", "rtde", "cri"):
            getattr(self._sdk, f"{name}_channel").close()

    def _check_disarm(self):
        if self.disarm.is_set():
            raise _Disarmed

    def get_state(self):
        self._check_disarm()
        trace = self.trace if self.owns_teleop else None
        requested_at = monotonic() if trace is not None else None
        state = self.get_robot_data()
        if trace is not None:
            trace.observe(state, requested_at)
        elif self.experiment is not None:
            self.experiment.initial(state)
        if self.command_clock is not None and self.owns_teleop:
            observed = trace.current["observation_host_s"] if trace is not None else monotonic()
            self.command_clock.observe(observed)
            if trace is not None:
                trace.current["gripper_elapsed_s"] = self.command_clock.elapsed
        _vector(state["q"], 6)
        if self.task_history is not None and self.owns_teleop:
            # One row per control tick, even while consuming a cached chunk.
            self.task_history.observe(state["q"], state["qdot"], state["p"][:3])
        return state

    def _wait_idle(self):
        deadline = monotonic() + self.limits.settle_s
        while True:
            state = self.get_robot_data()
            if self._is_idle(state):
                return state
            if monotonic() >= deadline:
                raise TimeoutError("Idle, stopped motion and empty queue unconfirmed")
            sleep(0.02)

    def start_teleop(self, mode="task_abs"):
        if mode != "task_abs" or self.owns_teleop:
            raise RuntimeError("Expected one explicit Task Absolute ARM")
        for _ in range(2):
            self._check_disarm()
            self.limits.pose(self.require_idle()["p"])
            self._require_ready_drives(check_controller=True)
            _ack(self._sdk.stop_teleop(), "StopTeleOp before ARM")
            self.limits.pose(self._wait_idle()["p"])
            self._require_ready_drives()
            self._check_disarm()
            self.owns_teleop = True  # A deadline can expire after the controller accepts StartTeleOp.
            _ack(self._sdk.start_teleop(method=self._method), "StartTeleOp")
            sleep(_ARM_READBACK_S)
            self._check_disarm()
            state = self.get_robot_data()
            if self._is_teleop_mode(state):
                print("ARM confirmed: TELE_OP / TELE_RAW / Task Absolute", flush=True)
                return
            if not self._is_idle(state):
                break
        raise RuntimeError("Task Absolute mode unconfirmed")

    def tele_move(self, action, mode="task_abs", vel_scale=0.05, acc_scale=0.5):
        self._check_disarm()
        if mode != "task_abs" or not self.owns_teleop:
            raise RuntimeError("MoveTeleL requires confirmed Task Absolute ownership")
        gate = None
        if self.trace is not None and self.trace.field is not None and self.trace.current is not None:
            gate = self.trace.current["send_gate"] = {}
        try:
            ready = self._is_teleop_mode(observation=gate)
        finally:
            if gate is not None:
                gate["observed_host_s"] = monotonic()
        if not ready:
            raise RuntimeError("MoveTeleL requires confirmed Task Absolute ownership")
        target = self.limits.pose(action).tolist()
        row = self.trace.command(target) if self.trace is not None else None
        self._check_disarm()
        # Robot.tele_move discards the reply. Use its exact SDK call and require the ACK.
        if row is not None:
            row["sdk_sent_host_s"] = monotonic()
        reply = self._sdk.movetelel_abs(tpos=target, vel_ratio=vel_scale, acc_ratio=acc_scale)
        if row is not None:
            row["sdk_reply_host_s"] = monotonic()
            if self.experiment is not None:
                status = reply.get("response", reply) if isinstance(reply, dict) else None
                if isinstance(status, dict):
                    row["sdk_code"] = status.get("code")
                if row["phase"] == "soft_stop":
                    row["processing_end_s"] = row["sdk_reply_host_s"]
        _ack(reply, "MoveTeleL")
        if row is not None:
            row["sdk_acknowledged"] = True
        self.last_target = target
        if self.task_history is not None:
            self.task_history.command(target[:3])

    def move_gripper(self, mode, value):
        self._check_disarm()
        row = self.trace.current if self.experiment is not None else None
        if row is None and self.command_clock is None and self.task_history is None:
            return super().move_gripper(mode, value)
        previous = self.gripper_client.last_written_command
        try:
            super().move_gripper(mode, value)
        except Exception:
            if row is not None:
                row["gripper_error"] = True
            raise
        finally:
            done = monotonic()
            if row is not None:
                row["processing_end_s"] = done
        written = self.gripper_client.last_written_command
        if written != previous:
            if row is not None:
                row["gripper_sent_s"] = done
            if self.command_clock is not None:
                self.command_clock.sent(written, done)
            if self.task_history is not None and self.owns_teleop:
                self.task_history.gripper(written)

    def stop_owned(self):
        if not self.owns_teleop:
            return
        self.owns_teleop = False
        if self.experiment is not None and self.trace.field is not None:
            self.trace.field["stop_started_s"] = monotonic()
        try:
            _ack(self._sdk.stop_teleop(), "StopTeleOp")
            self._wait_idle()
        except Exception as stop_error:
            if self.experiment is not None and self.trace.field is not None:
                self.trace.field["cat2_requested_s"] = monotonic()
            try:
                _ack(self._sdk.stop_motion(stop_category=StopCategory.CAT2), "StopMotion CAT2")
                self._wait_idle()
            except Exception as fallback_error:
                raise RuntimeError(f"Stop unconfirmed: {stop_error}. CAT2: {fallback_error}") from fallback_error
            if self.trace is not None and self.trace.field is not None:
                self.trace.field["stop_confirmed"] = True
            raise RuntimeError(f"StopTeleOp failed: {stop_error}. CAT2 stop confirmed") from stop_error
        if self.trace is not None and self.trace.field is not None:
            self.trace.field["stop_confirmed"] = True
        print("DISARM confirmed: Idle, stopped motion, empty queue", flush=True)


class _Controller(NN_controller):
    def __init__(self, robot_config, task_config, arm, cameras):
        self.robot_config, self.task_config = robot_config, task_config
        self.robot_ids, self.task_name = robot_config.robot_ids, task_config.name
        self.arm = arm
        self.finished = Event()
        self.error = None
        super().__init__(robot={self.robot_ids[0]: arm}, camera=cameras)

    def set_teleop(self, robot_id, mode="task_abs"):
        self.robot[robot_id].start_teleop(mode)

    def set_idle(self, robot_id):
        robot = self.robot[robot_id]
        if robot.owns_teleop:
            robot.stop_owned()
        else:
            robot.require_idle()

    def exec_soft_stop(self, last_action, control_period, mode="task_abs"):
        self.arm._check_disarm()
        if self.arm.experiment is not None and self.arm.trace.field is not None:
            self.arm.trace.field["loop_exit"] = self.control_state.name
        if self.control_state == NN_CONTROL_STATE.ROBOT_FAIL:
            raise RuntimeError("Robot reported failure during inference")
        if self.arm.last_target is not None:
            if self.arm.trace is not None:
                self.arm.trace.current = None
            super().exec_soft_stop({self.robot_ids[0]: self.arm.last_target}, control_period, mode)

    def _nn_control_fn(self, duration):
        field = self.arm.trace.field if self.arm.trace is not None else None
        termination = "controller_finished"
        try:
            super()._nn_control_fn(duration)
            if self.arm.last_target is None:
                raise RuntimeError("Inference finished without a motion ACK. Check the recorded Home pose.")
        except _Disarmed:
            termination = "operator_disarm"
            print("Operator DISARM requested", flush=True)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
        finally:
            try:
                self.arm.stop_owned()
            except Exception as exc:
                self.error = f"{self.error}. {exc}" if self.error else str(exc)
            if field is not None:
                field.update(termination="controller_error" if self.error else termination, controller_error=self.error)
                if self.arm.experiment is not None:
                    field["stop_finished_s"] = monotonic()
                    field["ga12_drive_checks"] = self.arm._connection_flag_optional
            self._control_triggered = False
            self.finished.set()


def _config(checkpoint, spec, limits):
    devices = spec["devices"]
    if limits.home is None or (limits.vel_ratio, limits.acc_ratio) != (0.05, 0.5):
        raise ValueError("Use the existing Task Absolute profile with Home and ratios 0.05 / 0.5")
    robot = ROBOT_CONFIG(robot_params={0: {
        "ip": devices["ip"],
        "home_pos": list(limits.home.joints_deg),
        "gripper": {"enable": False},
        "control": {"vel_scale": limits.vel_ratio, "acc_scale": limits.acc_ratio,
                    "move_vel_scale": limits.home.vel_ratio, "move_acc_scale": limits.home.acc_ratio},
    }}, control_dt=CONTROL_DT)
    path = ROOT / "ros2_ws/src/capstone_teleop/config/devices.yaml"
    camera_devices = yaml.safe_load(path.read_text())
    task = TASK_CONFIG(
        name="capstone_act_rgb",
        camera_config=CAMERA_CONFIG(cam_params={
            name: {"serial": camera_devices[f"{name}_serial"], "enable_depth": False} for name in CAMERAS
        }),
        model_config=MODEL_CONFIG(model_dir=str(checkpoint), device="cuda"),
        data_config=None,
    )
    return robot, task


def _run(checkpoint, duration, trace_path=None, *, vel_ratio=None, policy_factory=None,
         basket_position=None, trace_controller_state=False, trace_policy_inputs=False, experiment=None):
    checkpoint = check_series_gate(checkpoint)
    if experiment is not None:
        if trace_path is not None or trace_controller_state or trace_policy_inputs:
            raise ValueError("Evaluation runs cannot write a second debug trace")
        if basket_position not in (None, experiment.row["basket_position"]):
            raise ValueError("Inconsistent evaluation zone and basket position")
        basket_position = experiment.row["basket_position"]
    spec, limits = load_operation(OPERATION)
    robot_config, task_config = _config(checkpoint, spec, limits)
    if vel_ratio is not None:
        limits = replace(limits, vel_ratio=vel_ratio)
        control = robot_config.robot_params[robot_config.robot_ids[0]]["control"]
        control["vel_scale"] = limits.vel_ratio
    disarm = Event()
    with ExitStack() as stack:
        trace = None
        if trace_path is not None or experiment is not None:
            stream = stack.enter_context(trace_path.open("x", encoding="utf-8")) if trace_path else None
            trace = _InferenceTrace(stream, {
                "checkpoint": str(checkpoint), "policy_duration_s": duration,
                "clock": "host monotonic seconds", "mode": "task_abs",
                "control_dt_s": CONTROL_DT, "vel_ratio": limits.vel_ratio, "acc_ratio": limits.acc_ratio,
            }, basket_position=basket_position, experiment=experiment)
            if experiment is not None:
                experiment.trace = trace
            else:
                stack.callback(trace.save)
                if trace.field is not None:
                    stack.callback(trace.record_field_result)
            if trace_policy_inputs:
                from scripts.act.infer_field_trace import PolicyInputCapture

                directory = trace_path.with_name(f"{trace_path.stem}-inputs")
                directory.mkdir(mode=0o700)
                trace.policy_inputs = PolicyInputCapture(directory, trace.field)
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            previous = signal.signal(sig, lambda *_: disarm.set())
            stack.callback(signal.signal, sig, previous)
        if policy_factory is not None:
            policy = policy_factory(robot_config, task_config, trace)
        elif trace is None:
            policy = NN_policy(robot_config, task_config)
        else:
            policy = _TracedPolicy(robot_config, task_config, trace)
        if trace is not None:
            config = policy.policy.config
            trace.metadata.update(chunk_size=config.chunk_size, n_action_steps=config.n_action_steps,
                                  temporal_ensemble_momentum=config.temporal_ensemble_momentum)
        if tuple(policy.policy.expected_image_keys) != tuple(f"observation.images.rgb.{name}" for name in CAMERAS):
            raise ValueError("Checkpoint camera inputs must match cam1 and cam2")
        capture = trace.policy_inputs if trace is not None else None
        bind_training_rgb_resize(policy, capture_rgb=capture.image if capture is not None else None)
        if experiment is not None:
            experiment.prepare(checkpoint, policy, limits, task_config.camera_config.cam_params)
        if disarm.is_set():
            return

        lock = stack.enter_context((ROOT / ".act_deploy/task_absolute.lock").open("a"))
        try:
            flock(lock, LOCK_EX | LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Task Absolute already owned by another local session") from exc
        arm = _TaskRobot(spec["devices"]["ip"], limits, disarm, trace=trace)
        stack.callback(arm.close)
        arm.command_clock = getattr(policy, "command_clock", None)
        arm.task_history = getattr(policy, "task_history", None)
        cameras = {name: TimedCamera(params["serial"]) for name, params in task_config.camera_config.cam_params.items()}
        if experiment is not None:
            experiment.cameras = cameras
        if capture is not None:
            capture.cameras = cameras
        for camera in cameras.values():
            stack.callback(camera.stop)
        controller = _Controller(robot_config, task_config, arm, cameras)
        controller.nn_policy = policy
        mark7 = Mark7Client.connect(spec["devices"]["mark7_port"])
        stack.callback(mark7.close)
        bind_local_mark7_policy(controller, mark7)

        deadline = monotonic() + 8
        while not disarm.is_set() and not all(camera.ready for camera in cameras.values()):
            if monotonic() >= deadline:
                raise TimeoutError("Timed out waiting for both RGB cameras")
            sleep(0.05)

        if disarm.is_set():
            return
        read_key = stack.enter_context(terminal_keys())
        print(f"Task Absolute at 30 Hz, SDK speed/acceleration ratios {limits.vel_ratio:g} / {limits.acc_ratio:g}",
              flush=True)
        print(f"DISARMED. At recorded Home with Mark7 open, press 2 to ARM and run for {duration:g} s.",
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
        with ExitStack() as diagnostics:
            if trace_controller_state:
                from scripts.act.infer_field_trace import sample_controller

                diagnostics.enter_context(sample_controller(arm, trace.field))
            try:
                controller.exec_nn_control(duration)
                while not controller.finished.wait(0.02):
                    if read_key() in ("0", "q"):
                        disarm.set()
            finally:
                disarm.set()
                controller.exec_nn_control_stop()
        if controller.error and experiment is None:
            raise RuntimeError(controller.error)
    # Only a completely unwound device stack can enable interactive scoring.
    if experiment is not None:
        experiment.released = True
        if controller.error:
            raise RuntimeError(controller.error)


def main(*, policy_factory=None, temporal=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path, help="Directory containing policy_last.ckpt, config.yaml and dataset_stats.pkl")
    parser.add_argument("--duration", required=True, type=float, help="Maximum policy-loop duration in seconds")
    parser.add_argument("--trace", type=Path, help="New JSON file for Action, TCP and timing data, written on exit")
    parser.add_argument("--experiment", action="store_true", help="Record a new lightweight S/F/N field evaluation")
    parser.add_argument("--zone", help=f"Evaluation zone {ZONE_HINT} (prompted before setup if omitted)")
    parser.add_argument("--basket-position", choices=tuple(AREAS.values()),
                        help="Label a debug trace or cross-check the zone in experiment mode")
    parser.add_argument("--trace-controller-state", action="store_true",
                        help="Sample official qdes and protection readbacks off the control loop; requires --basket-position")
    parser.add_argument("--trace-policy-inputs", action="store_true",
                        help="Save RGB policy inputs and camera timing after DISARM; requires --basket-position")
    parser.add_argument("--vel-ratio", type=float, choices=(0.05, 0.10),
                        help="MoveTeleL speed ratio for this run (default: 0.05)")
    args = parser.parse_args()
    if not isfinite(args.duration) or args.duration <= 0:
        parser.error("--duration must be finite and positive")
    if args.zone is not None and not args.experiment:
        parser.error("--zone requires --experiment")
    if args.experiment and (args.trace is not None or args.trace_controller_state or args.trace_policy_inputs):
        parser.error("Use --experiment separately from --trace and debug capture options")
    if args.basket_position and args.trace is None and not args.experiment:
        parser.error("--basket-position requires --trace")
    if args.trace_controller_state and not args.basket_position:
        parser.error("--trace-controller-state requires --basket-position")
    if args.trace_policy_inputs and not args.basket_position:
        parser.error("--trace-policy-inputs requires --basket-position")
    if not sys.stdin.isatty():
        parser.error("An interactive terminal is required for ARM and DISARM")
    try:
        checkpoint = check_series_gate(args.checkpoint, preflight=True)
        if policy_factory is None:
            # The factory runs inside _run, after the full bundle integrity check.
            # Both CLIs need the trained architecture before strict weight loading.
            from scripts.act.infer_guided import guided_policy

            policy_factory = partial(guided_policy, temporal=temporal, allow_plain=True)
        context = nullcontext()
        if args.experiment:
            from scripts.act.experiment_record import Experiment, choose_zone

            zone, args.basket_position = choose_zone(args.zone, args.basket_position)
            context = Experiment(ROOT, zone)
        with context as experiment:
            _run(checkpoint, args.duration, args.trace, experiment=experiment,
                 vel_ratio=args.vel_ratio, policy_factory=policy_factory, basket_position=args.basket_position,
                 trace_controller_state=args.trace_controller_state, trace_policy_inputs=args.trace_policy_inputs)
    except Exception as exc:
        parser.exit(1, f"ACT inference: {exc}\n")


if __name__ == "__main__":
    main()
