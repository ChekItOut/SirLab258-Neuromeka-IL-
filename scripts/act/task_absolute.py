"""Foreground ownership and stop boundary for the official Xbox Collector."""

from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from dataclasses import asdict, dataclass, replace
from fcntl import LOCK_EX, LOCK_NB, flock
from functools import partial
from importlib.metadata import version
import json
import logging
from numbers import Real
from pathlib import Path
import signal
from time import monotonic, sleep
from types import MappingProxyType

import grpc
import numpy as np
from data_collector.collector import DataCollectionScheduler, TeleopDataCollector
from helper.extra_utils import ROBOT_STATE
from helper.config_utils import EXTRA_CONFIG
from neuromeka import StopCategory, common_msgs, control_msgs

from .integration import create_xbox_scheduler
from .tracking_stall import TrackingStallDetector
from .xbox import OperatorRequest, TrackingLimit, rpy_matrix


_LOG = logging.getLogger(__name__)
_ARM_READBACK_S = 0.2  # Official Controller.set_teleop() waits this long after StartTeleOp.
_ARM_IDLE_MESSAGE = "ARM 진입 실패. Idle·정지 확인. Share로 다시 ARM할 수 있습니다."
_ENTRY_READBACK_S = 0.2
_GA12_CONTROL_VERSIONS = ("3.3.2-GA12", "3.3.2-GA12 [2026.09.15]")
_STOP_OR_RECOVERY = frozenset((common_msgs.OP_SYSTEM_OFF, common_msgs.OP_VIOLATE, common_msgs.OP_COLLISION,
                               common_msgs.OP_STOP_AND_OFF, common_msgs.OP_POWER_OFF, common_msgs.OP_RECOVER_HARD,
                               common_msgs.OP_RECOVER_SOFT, common_msgs.OP_MANUAL_RECOVER))
_P1_JOINTS_DEG = (-44.0722, 21.528700000000004, -137.1074, 114.03868843814436, -49.61294711838193, 55.97122738243202)
_MOVEJ_NAMES = {OperatorRequest.P1: "P1", OperatorRequest.WORK_START: "Work start"}


class _OperatorDisarmed(Exception):
    """Exit the official loop after an explicit DISARM."""


class _WorkStartRouteLocked(Exception):
    """An operator-requested MoveJ has no field-approved route from the measured pose."""


class _EpisodeFiles:
    """Give the pinned HDF5 and visualization routines ownership of a finished trajectory only."""

    save_data_buffer = TeleopDataCollector.save_data_buffer
    visualize_last_data = TeleopDataCollector.visualize_last_data

    def __init__(self, collector):
        self.DATA_DIR, self.DATA_VIZ_DIR = collector.DATA_DIR, collector.DATA_VIZ_DIR
        self.robot_ids, self.robot_config = collector.robot_ids, collector.robot_config
        self.data_collector_config = collector.data_collector_config
        self.traj_num = collector.traj_num
        self.traj, collector.traj = collector.traj, dict.fromkeys(collector.data_types)

    def init_data_buffer(self):
        """Keep the snapshot through registration. The live implementation also resets Xbox."""


def _vector(value, size):
    array = np.asarray(value, dtype=float)
    if array.shape != (size,) or not np.isfinite(array).all():
        raise ValueError(f"Expected {size} finite values")
    return array


@dataclass(frozen=True)
class Home:
    joints_deg: tuple
    vel_ratio: float
    acc_ratio: float
    tolerance_deg: float
    settle_s: float

    def __post_init__(self):
        object.__setattr__(self, "joints_deg", tuple(_vector(self.joints_deg, 6)))
        _positive(self.vel_ratio, self.acc_ratio, self.tolerance_deg, self.settle_s)
        if self.vel_ratio > 100 or self.acc_ratio > 1000:
            raise ValueError("Home ratios exceed the official Collector range")


def _positive(*values):
    if not all(isinstance(value, Real) and not isinstance(value, bool)
               and np.isfinite(value) and value > 0 for value in values):
        raise ValueError("Limits and deadlines must be finite and positive")


@dataclass(frozen=True)
class ArmStart:
    """Measured joint pose required for each explicit ARM in a work-pose trial."""
    joints_deg: tuple
    tolerance_deg: float
    movej_from_joints_deg: tuple = ()
    movej_exit_targets: tuple = ()

    def __post_init__(self):
        object.__setattr__(self, "joints_deg", tuple(_vector(self.joints_deg, 6)))
        _positive(self.tolerance_deg)
        if not isinstance(self.movej_from_joints_deg, (list, tuple)):
            raise ValueError("movej_from_joints_deg must be a list of six-joint poses")
        origins = []
        for q in self.movej_from_joints_deg:
            if (not isinstance(q, (tuple, list))
                    or not all(isinstance(v, Real) and not isinstance(v, bool) for v in q)):
                raise ValueError("Each work-start MoveJ origin must contain six numeric joint angles")
            origins.append(tuple(_vector(q, 6)))
        if (not isinstance(self.movej_exit_targets, (list, tuple))
                or any(name not in ("home", "p1") for name in self.movej_exit_targets)):
            raise ValueError("movej_exit_targets must be a list of 'home' or 'p1' destinations")
        object.__setattr__(self, "movej_from_joints_deg", tuple(origins))
        object.__setattr__(self, "movej_exit_targets", tuple(self.movej_exit_targets))


@dataclass(frozen=True)
class TaskLimits:
    tcp_min_mm: tuple | None
    tcp_max_mm: tuple | None
    linear_mm_s: float
    angular_deg_s: float
    vel_ratio: float
    acc_ratio: float
    rpc_s: float
    settle_s: float
    approved: bool = False
    home: Home | None = None
    enable_p1: bool = False
    enforce_tcp_bounds: bool = True
    tracking_limit: TrackingLimit | None = None
    detect_tracking_stall: bool = False
    arm_start: ArmStart | None = None

    def __post_init__(self):
        if type(self.detect_tracking_stall) is not bool:
            raise ValueError("detect_tracking_stall must be true or false")
        if type(self.enforce_tcp_bounds) is not bool:
            raise ValueError("enforce_tcp_bounds must be true or false")
        if self.enforce_tcp_bounds:
            if self.tcp_min_mm is None or self.tcp_max_mm is None:
                raise ValueError("tcp_min_mm and tcp_max_mm are required when enforce_tcp_bounds is true")
            low, high = _vector(self.tcp_min_mm, 3), _vector(self.tcp_max_mm, 3)
            if np.any(low >= high):
                raise ValueError("Each workspace minimum must be below its maximum")
            object.__setattr__(self, "tcp_min_mm", tuple(low))
            object.__setattr__(self, "tcp_max_mm", tuple(high))
        _positive(self.linear_mm_s, self.angular_deg_s, self.vel_ratio, self.acc_ratio,
                  self.rpc_s, self.settle_s)
        if self.vel_ratio > 1 or self.acc_ratio > 10:
            raise ValueError("Task Absolute ratios exceed the official Collector range")

    def pose(self, value):
        pose = _vector(value, 6)
        if self.enforce_tcp_bounds and (
                np.any(pose[:3] < self.tcp_min_mm) or np.any(pose[:3] > self.tcp_max_mm)):
            raise ValueError("TCP target outside the approved workspace")
        return pose


def load_operation(path):
    spec = json.loads(path.read_text())
    options = dict(spec["limits"])
    if spec.get("wired_usb_confirmed") is not True or options.get("approved") is not True:
        raise ValueError("Explicit operator approval and a wired USB Xbox are required")
    home = options.pop("home", None)
    tracking = options.pop("tracking_limit", None)
    arm_start = options.pop("arm_start", None)
    options.setdefault("enable_p1", options.pop("enable_candidate_a", False))
    options.setdefault("tcp_min_mm", None)
    options.setdefault("tcp_max_mm", None)
    return spec, TaskLimits(**options, home=Home(**home) if home else None,
                            arm_start=ArmStart(**arm_start) if arm_start is not None else None,
                            tracking_limit=TrackingLimit(**tracking) if tracking is not None else None)


class _DeadlineStub:
    """Supply a gRPC deadline to the SDK's existing unary RPC calls."""

    def __init__(self, stub, seconds):
        self.stub, self.seconds = stub, seconds

    def __getattr__(self, name):
        rpc = getattr(self.stub, name)

        def call(*args, **kwargs):
            try:
                return rpc(*args, timeout=self.seconds, **kwargs)
            except grpc.RpcError as exc:
                code = getattr(exc, "code", None)
                if code is not None and code() is grpc.StatusCode.DEADLINE_EXCEEDED:
                    raise RuntimeError(f"{name}: StatusCode.DEADLINE_EXCEEDED (deadline {self.seconds:g} s)") from exc
                raise

        return call


def _ack(response, command, *, read=False):
    if read and "response" not in response:
        return response  # SDK RTDE/GetTeleOpState can omit the optional envelope.
    status = response.get("response", response)
    if str(status.get("code")) != "0":
        raise RuntimeError(f"{command} rejected or unconfirmed: {status}")
    return response


@contextmanager
def guarded_xbox_scheduler(config, *, robot, xbox, mark7, limits, lock_path, camera=None, release_trace=None,
                           recording_timing=None, joint_controller=None, work_start_route=None, team_controller=None,
                           operational_team=False):
    """Own the foreground Collector and its devices for the duration of the context."""
    if limits.approved is not True:
        raise ValueError("Explicit approval of Task Absolute limits is required")
    if team_controller is not None:
        xbox.use_team_input(team_controller, operational=operational_team)
    (robot_id,) = config.robot_config.robot_ids
    if (xbox.max_pos_speed * 1000 > limits.linear_mm_s
            or np.rad2deg(xbox.max_rot_speed) > limits.angular_deg_s):
        raise ValueError("Xbox speed ceilings exceed the approved limits")
    if "p" not in config.data_to_collect.get("proprio", ()):
        raise ValueError("Official Collector requires TCP proprioception")
    if not {"tele_abs_control", "gripper_command"}.issubset(config.data_to_collect.get("control", ())):
        raise ValueError("Official Collector requires Task Absolute and binary gripper keys")
    params = config.robot_config.robot_params[robot_id]
    control = dict(params["control"], vel_scale=limits.vel_ratio, acc_scale=limits.acc_ratio)
    if limits.home:
        control.update(move_vel_scale=limits.home.vel_ratio, move_acc_scale=limits.home.acc_ratio)
    # The pinned ROBOT_CONFIG validator accepts lists but raises on None.
    home_pos = list(limits.home.joints_deg) if limits.home is not None else []
    robot_config = replace(config.robot_config, robot_params={robot_id: dict(
        params, control=MappingProxyType(control), home_pos=home_pos)})
    # The official default Home calls only MoveJ. No gripper or custom mode/recovery hooks.
    extra = EXTRA_CONFIG(control_post_process_fn=config.task_config.extra_config.control_post_process_fn)
    config = replace(config, robot_config=robot_config,
                     task_config=replace(config.task_config, extra_config=extra))
    with Path(lock_path).open("a") as lock:
        flock(lock, LOCK_EX | LOCK_NB)
        work_start_route = work_start_route or limits.arm_start
        xbox.enable_p1 = not operational_team and limits.enable_p1 is True and limits.home is not None
        xbox.enable_work_start = not operational_team and work_start_route is not None and limits.home is not None
        xbox.tracking_limit = limits.tracking_limit if team_controller is None else None
        xbox.max_target_step_mm = limits.linear_mm_s * xbox.control_dt
        scheduler = create_xbox_scheduler(
            config, robot=robot, xbox=xbox, mark7=mark7, camera=camera,
            scheduler_type=partial(_GuardedScheduler, xbox=xbox, limits=limits, release_trace=release_trace,
                                   recording_timing=recording_timing, joint_controller=joint_controller,
                                   work_start_route=work_start_route, team_controller=team_controller,
                                   operational_team=operational_team),
        )
        try:
            yield scheduler
        finally:
            scheduler.close()


class _GuardedScheduler(DataCollectionScheduler):
    """Reuse the Collector loop and writer, own its lifecycle and SDK send boundary."""

    def __init__(self, *, robot, xbox, limits, release_trace=None, recording_timing=None, joint_controller=None,
                 work_start_route=None, team_controller=None, operational_team=False, **kwargs):
        (arm,) = robot.values()
        self.xbox, self.limits = xbox, limits
        self._work_start_route = work_start_route
        self._joint_controller = joint_controller
        self._team = team_controller
        self.operational_team = operational_team
        self._auto_arm_pending = False
        self._manual_disarm = False
        self._last_joint_ack_at = None
        self._saved_teleop_params = None
        self._team_buffer = None
        self._team_gripper_frame_ready = False
        self._use_qp = False
        if joint_controller is not None:
            from .joint_teleop import IncrementalJointQP
            self._use_qp = isinstance(joint_controller, IncrementalJointQP)
        self._last_requested_tcp = None
        self._method = (control_msgs.TELE_TASK_ABSOLUTE if joint_controller is None
                        else control_msgs.TELE_JOINT_ABSOLUTE)
        self._mode_name = "Task Absolute" if joint_controller is None else "Joint Absolute"
        if self._team is not None:
            self._method = control_msgs.TELE_JOINT_RELATIVE
            self._mode_name = "Joint Relative"
        self._last_joint_target = None
        self._release_trace = release_trace
        self._stall_detector = None
        self._stall_evidence = None
        self._recording_timing = recording_timing
        self.dataset = None
        self.episode_result = ""
        self.saving_episode = False
        self._writer = self._save_future = self._saving_files = None
        self.latest_robot_state = None
        self.phase = "disarmed"
        self.error = None
        self.stop_confirmed = False
        self.pending_episode = False
        self.shutdown = False
        self._pending_signal = None
        self._owned_motion = None
        self._home_request = None
        self._leaving_work_start = False
        self._last_target = self._sent_at = None
        self._frame_state = None
        self._arm_request_at = None
        self._soft_stopping = False
        self._stopping = False
        self._connection_flag_optional = None
        self._sdk = arm.robot_client
        control, rtde = self._sdk.control, self._sdk.rtde
        self._sdk.control = _DeadlineStub(control, limits.rpc_s)
        self._sdk.rtde = _DeadlineStub(rtde, limits.rpc_s)
        arm.robot_client = self  # Expose only the SDK operations used by this Collector.
        xbox.set_motion_permitted(False)
        try:
            super().__init__(robot=robot, **kwargs)
            self._control = self.robot_config.robot_params[self.robot_ids[0]]["control"]
            self._official_gripper = self.robot_cluster.move_gripper
            self.robot_cluster.move_gripper = self._move_gripper
            if self._team is not None:
                # The official loop buffers before dispatch. Commit this same observation
                # only when an ACK (or a held, previously ACKed Action) is available.
                self._append_team_frame = self.data_collector.update_data_buffer
                self.data_collector.update_data_buffer = self._stage_team_frame
        except BaseException:
            arm.robot_client = self._sdk
            self._sdk.control, self._sdk.rtde = control, rtde
            raise

    def get_robot_data(self):
        if self._release_trace is not None or self._stall_detector is not None:
            self._state_request_at = monotonic()
        state = _ack(self._sdk.get_robot_data(), "GetControlData", read=True)
        if self._release_trace is not None or self._stall_detector is not None:
            self._state_reply_at = monotonic()
        if self._recording_timing is not None:
            self._recording_timing.observe_robot()
        if state.get("sim_mode") is not False:
            raise RuntimeError("Connected physical controller state required")
        connected = state.get("is_robot_connected")
        if self._connection_flag_optional is None:
            # Resolve at startup only. A dropped flag in a strict session stays a fault.
            self._connection_flag_optional = (
                connected is False and version("neuromeka") == "3.4.2.2" and self._is_approved_ga12()
            )
            if self._connection_flag_optional:
                _LOG.warning("Indy7 GA12 / SDK 3.4.2.2 compatibility: SDK is_robot_connected=%r", connected)
        if connected is not True and not (connected is False and self._connection_flag_optional):
            raise RuntimeError("Connected physical controller state required")
        self._frame_state = state
        self.latest_robot_state = state
        if (self.operational_team and self.phase != "fault" and state["op_state"] in _STOP_OR_RECOVERY
                and (self._stopping or self.phase in ("arming", "armed", "home"))):
            # A subsequent Idle cannot turn an observed protective stop into a normal completion.
            raise RuntimeError(f"Controller entered {common_msgs.OpState.Name(state['op_state'])}")
        return state

    def _stage_team_frame(self, **data):
        self._team_gripper_frame_ready = False
        self._team_buffer = data

    def _team_parameters(self, *, restore=False):
        sdk, original = self._sdk, self._sdk.config
        sdk.config = _DeadlineStub(original, self.limits.rpc_s)
        try:
            if restore:
                values = self._saved_teleop_params
            else:
                values = {key: self._team.parameters["teleop_" + key]
                          for key in ("smooth_factor", "cutoff_freq", "error_gain")}
                if self._saved_teleop_params is None:
                    previous = sdk.get_teleop_params()
                    self._saved_teleop_params = {key: previous[key] for key in values}
            _ack(sdk.set_teleop_params(**values), "SetTeleOpParams")
        finally:
            sdk.config = original

    def _is_approved_ga12(self):
        info = _ack(self._sdk.get_control_info(), "GetControlInfo")
        return (info.get("robot_model", "").strip() == "Indy7"
                and info.get("control_version", "").strip() in _GA12_CONTROL_VERSIONS)

    def _require_ready_drives(self, *, check_controller=False):
        if not self._connection_flag_optional:
            return
        if check_controller and not self._is_approved_ga12():
            raise RuntimeError("Controller identity no longer matches the approved Indy7 GA12")
        drives = _ack(self._sdk.get_servo_data(), "GetServoData", read=True)
        servos, brakes = drives.get("servo_actives", ()), drives.get("brake_actives", ())
        if (len(servos) != 6 or not all(value is True for value in servos)
                or len(brakes) != 6 or not all(value is False for value in brakes)):
            raise RuntimeError("Indy7 GA12 requires six active servos and six released brakes")

    def _motion_data(self):
        status = _ack(self._sdk.get_motion_data(), "GetMotionData", read=True)
        if self._release_trace is not None:
            self._release_trace.observe_motion(monotonic(), self.phase, status)
        return status

    def _is_idle(self, state=None, motion=None):
        if state is None:
            state = self.get_robot_data()
        if state["op_state"] != ROBOT_STATE.IDLE:
            return False
        if motion is None:
            motion = self._motion_data()
        return (motion["is_in_motion"] is False and motion["is_stopping"] is False
                and motion["motion_queue_size"] == 0)

    def _require_idle(self):
        state = self.get_robot_data()
        if not self._is_idle(state):
            raise RuntimeError("Idle with no motion, stopping or queued motion is required")
        return state

    def _is_teleop_mode(self, state=None, *, observation=None):
        if observation is not None:
            observation.update(dict.fromkeys(("op_state", "op_state_ok", "mode", "mode_ok",
                                              "method", "method_ok", "drives_ok"), "skipped"))
        if state is None:
            state = self.get_robot_data()
        op_state = state["op_state"]
        if observation is not None:
            observation.update(op_state=op_state, op_state_ok=op_state == ROBOT_STATE.TELE_OP)
        if op_state != ROBOT_STATE.TELE_OP:
            return False
        state = _ack(self._sdk.get_teleop_state(), "GetTeleOpState", read=True)
        if observation is not None:
            observation.update(mode=state.get("mode"), method=state.get("method"),
                               mode_ok=state.get("mode") == control_msgs.TELE_RAW,
                               method_ok=state.get("method") == self._method)
        if state["mode"] != control_msgs.TELE_RAW or state["method"] != self._method:
            return False
        if observation is not None and self._connection_flag_optional:
            observation["drives_ok"] = False
        self._require_ready_drives()
        if observation is not None and self._connection_flag_optional:
            observation["drives_ok"] = True
        return True

    def _wait(self, condition, seconds, message):
        end = monotonic() + seconds
        while monotonic() < end:
            self._check_interrupt()
            if condition():
                return
            sleep(min(0.02, max(0.0, end - monotonic())))
        raise TimeoutError(message)

    def _teleop_event(self, event, **details):
        if self._release_trace is not None:
            self._release_trace.observe_teleop(monotonic(), self.phase, event, details)

    def _stop_teleop(self, reason):
        self._teleop_event("stop_request", reason=reason)
        reply = self._sdk.stop_teleop()
        self._teleop_event("stop_reply", response=reply.get("response", reply))
        _ack(reply, "StopTeleOp")

    def set_idle(self, robot_id):
        # The official finish hook relinquishes our TeleOp. Startup and Home only verify Idle.
        if self.phase == "armed" and self._owned_motion == "teleop":
            self._end_motion()
        else:
            state = self._require_idle()
            if self.phase == "home":
                self._check_work_start_route(state)

    def set_teleop(self, robot_id, mode="task_abs"):
        # The official start hook must observe permission. It must never obtain it.
        self._check_interrupt()
        if (mode != "task_abs" or self.phase != "armed" or self._owned_motion != "teleop"
                or not self.xbox.motion_permitted or self.shutdown):
            raise RuntimeError("Collector requires a verified ARM "
                               f"(phase={self.phase}, owner={self._owned_motion}, "
                               f"Xbox permitted={self.xbox.motion_permitted}, requested mode={mode})")

        observation = {}
        last_observation = None

        def confirm_entry():
            nonlocal last_observation
            verified = self._is_teleop_mode(observation=observation)
            if observation != last_observation:
                last_observation = observation.copy()
                self._teleop_event("collector_entry", **observation)
            if verified:
                return True
            if observation["op_state"] != ROBOT_STATE.IDLE:
                raise RuntimeError(f"Collector entry mode mismatch: {observation}")
            return False

        if not confirm_entry():
            _LOG.warning("Collector entry read Idle after ARM, rechecking without StartTeleOp: %s", observation)

            def check_entry_again():
                request = self.xbox.poll_operator()
                if self.xbox.last_error is not None:
                    raise RuntimeError(self.xbox.last_error)
                if request is OperatorRequest.DISARM:
                    raise _OperatorDisarmed
                return confirm_entry()

            self._wait(check_entry_again, min(_ENTRY_READBACK_S, self.limits.settle_s),
                       f"{self._mode_name} mode lost before Collector entry: {observation}")
        if self.operational_team:
            print("ARM verified. Teleop is active. Menu starts a recording at Home; Share disarms.", flush=True)
        elif self._team is not None:
            print("ARM verified. Menu opens capture. The first accepted arm movement starts ACT recording. "
                  "Wait for the recording confirmation before a grasp or release needed for training.", flush=True)
        else:
            print("ARM verified. Menu starts/ends an episode; Share stops and discards it.")

    def _arm(self, *, automatic=False):
        if (self.phase != "disarmed" or self.shutdown
                or ((self.pending_episode or self.saving_episode) and (automatic or not self.operational_team))):
            return False

        def neutral():
            ready = self.xbox.check_neutral(interrupt_only=True) if automatic else self.xbox.check_neutral()
            request = self.xbox.take_operator_request()
            if automatic and request is OperatorRequest.DISARM:
                self._manual_disarm = True
                self._auto_arm_pending = False
            return ready and request is None

        if not neutral():
            if self.operational_team and self.xbox.last_error is not None:
                self._end_motion(self.xbox.last_error)
            return False
        last_observation = None
        retryable = True
        confirmed = False
        readback_at = None
        start = self.limits.arm_start

        def start_pose_mismatch(state, stage):
            joints = _vector(state["q"], 6)
            error = np.abs(joints - start.joints_deg)
            accepted = bool(error.max() <= start.tolerance_deg)
            self._teleop_event("arm_start_pose", stage=stage, accepted=accepted, measured_q_deg=joints.tolist(),
                               target_q_deg=list(start.joints_deg), tolerance_deg=start.tolerance_deg)
            if not accepted:
                axis = int(error.argmax())
                return (f"This profile requires the work start pose for every ARM. "
                        f"J{axis + 1} differs by {error[axis]:.2f}° (allowed ±{start.tolerance_deg:g}°). "
                        f"Measured q (deg) {joints.round(2).tolist()}. "
                        f"Work start q (deg) {np.round(start.joints_deg, 2).tolist()}.")

        def require_neutral():
            if not neutral():
                if automatic and self._manual_disarm and self.xbox.last_error is None:
                    raise _OperatorDisarmed
                raise RuntimeError(self.xbox.last_error or "Xbox no longer neutral or operator request during ARM")

        def observe_mode():
            nonlocal last_observation, retryable, confirmed
            require_neutral()
            readback_due = monotonic() >= readback_at
            if last_observation is not None and not readback_due:
                return False
            observation = {}
            try:
                verified = self._is_teleop_mode(observation=observation)
            finally:
                if observation != last_observation:
                    last_observation = observation
                    self._teleop_event("arm_readback", **observation)
                    _LOG.warning("ARM +%.1f ms state %s", (monotonic() - self._arm_request_at) * 1000,
                                 observation)
            idle = observation["op_state"] == ROBOT_STATE.IDLE
            # GA12 can report the requested Joint Relative method before RAW mode takes effect.
            entering = (self.operational_team and observation["method_ok"] is True
                        and observation["mode"] == control_msgs.TELE_INACTIVE)
            retryable = retryable and (verified or idle or entering)
            if not readback_due:
                return False
            confirmed = verified
            return confirmed or (retryable and idle)

        def ready_to_start():
            require_neutral()
            state = self.get_robot_data()
            if not self._is_idle(state):
                return False
            self.limits.pose(state["p"])
            if start is not None and (reason := start_pose_mismatch(state, "before_start")):
                raise RuntimeError(f"Work start pose changed during ARM. {reason}")
            return True

        try:
            state = self._require_idle()
            self.limits.pose(state["p"])
            if start is not None:
                if reason := start_pose_mismatch(state, "request"):
                    self.episode_result = f"DISARM. {reason}"
                    print(self.episode_result, flush=True)
                    return False
                self.episode_result = ""
            self._require_ready_drives(check_controller=True)
            if not neutral():
                return False
            self.phase = "arming"
            self.stop_confirmed = False
            for attempt in range(2):
                if attempt:
                    self._require_idle()
                    require_neutral()
                    _LOG.warning("ARM read Idle at the official confirmation point, retrying once")
                self._stop_teleop("arm_retry" if attempt else "arm_reset")
                self._wait(ready_to_start, self.limits.settle_s, "ARM reset Idle unconfirmed")
                self._require_ready_drives(check_controller=bool(attempt))
                require_neutral()
                last_observation, retryable = None, True
                self._owned_motion = "teleop"  # A timeout does not rule out controller acceptance.
                if self._team is not None:
                    self._team_parameters()
                    self.start_teleop(method=self._method)
                else:
                    mode = "task_abs" if self._joint_controller is None else "joint_abs"
                    self.robot[self.robot_ids[0]].start_teleop(mode=mode)
                readback_at = monotonic() + _ARM_READBACK_S
                self._wait(observe_mode, self.limits.settle_s, f"{self._mode_name} mode unconfirmed")
                if confirmed:
                    break
            if not confirmed:
                # Both acknowledged starts returned to Idle. Only this clean entry failure
                # can hand control back to the operator after the normal stop procedure.
                if self.operational_team and ready_to_start():
                    self._require_ready_drives(check_controller=True)
                    self._end_motion()
                    if self.phase == "disarmed" and self.stop_confirmed:
                        self._manual_disarm = True
                        self.episode_result = _ARM_IDLE_MESSAGE
                        self._teleop_event("arm_entry_idle", idle_stop_confirmed=True)
                        _LOG.warning("%s", self.episode_result)
                        return False
                    raise RuntimeError(self.error or "ARM stop unconfirmed")
                raise TimeoutError(f"{self._mode_name} mode unconfirmed")
            require_neutral()
            if self._team is not None:
                # The successful post-Start readback already supplied fresh joint state.
                self._team.reset(self.latest_robot_state["q"])
                self._teleop_event("joint_relative_origin", origin_joints_deg=self._team.origin_joint.tolist())
            self._teleop_event("arm_confirmed", **last_observation)
            self.xbox.set_motion_permitted(True)
            self.phase = "armed"
            self.stop_confirmed = False
            self._last_target = self._last_joint_target = self._sent_at = None
            self._last_joint_ack_at = None
            self._auto_arm_pending = self._manual_disarm = False
            if self.episode_result == _ARM_IDLE_MESSAGE:
                self.episode_result = ""
            if self.operational_team:
                self.xbox.set_recording_active(False)
            self._last_requested_tcp = None
            return True
        except _OperatorDisarmed:
            self._end_motion()
            return False
        except BaseException as exc:
            failed_at = monotonic() if self._arm_request_at is not None else None
            self._end_motion(exc)
            self._teleop_event("arm_failed", error=self.error, idle_stop_confirmed=self.stop_confirmed)
            if failed_at is not None:
                _LOG.warning("ARM +%.1f ms failed error=%s last_state=%s",
                             (failed_at - self._arm_request_at) * 1000, exc, last_observation)
                _LOG.warning("ARM +%.1f ms idle_stop_confirmed=%s",
                             (monotonic() - self._arm_request_at) * 1000, self.stop_confirmed)
            if not isinstance(exc, Exception):
                raise
            return False
        finally:
            self._arm_request_at = None

    def start_teleop(self, method):
        self._check_interrupt()
        if self.phase != "arming" or self.shutdown or method != self._method:
            raise RuntimeError("Unauthorized StartTeleOp")
        _LOG.warning("ARM StartTeleOp request mode=%d method=%d", control_msgs.TELE_RAW, method)
        self._arm_request_at = monotonic()
        self._teleop_event("start_request", mode=control_msgs.TELE_RAW, method=method)
        reply = self._sdk.start_teleop(method=method)
        status = reply.get("response", reply)
        self._teleop_event("start_reply", response=status)
        _LOG.warning("ARM +%.1f ms StartTeleOp response code=%r msg=%r",
                     (monotonic() - self._arm_request_at) * 1000, status.get("code"), status.get("msg"))
        _ack(reply, "StartTeleOp")

    def _step_error(self, target, previous):
        dt = self.robot_config.control_dt
        linear = np.linalg.norm(target[:3] - previous[:3])
        relative = rpy_matrix(np.deg2rad(previous[3:])).T @ rpy_matrix(np.deg2rad(target[3:]))
        skew = (relative[2, 1] - relative[1, 2], relative[0, 2] - relative[2, 0],
                relative[1, 0] - relative[0, 1])
        angular = np.rad2deg(np.arctan2(np.linalg.norm(skew), np.trace(relative) - 1))
        max_linear, max_angular = self.limits.linear_mm_s * dt, self.limits.angular_deg_s * dt
        if linear > max_linear + 1e-8 or angular > max_angular + 1e-6:
            elapsed = "first command" if self._sent_at is None else f"{monotonic() - self._sent_at:.6f} s"
            return ("TCP target exceeds the approved per-period displacement "
                    f"(linear {linear:.6f}/{max_linear:.6f} mm, angular {angular:.6f}/{max_angular:.6f} deg, "
                    f"control_dt={dt:g} s, since last send={elapsed})")

    def _joint_goal(self, requested_tcp, state, previous, request_origin):
        from .joint_teleop import NoContinuousIK, _rotvec

        controller = self._joint_controller
        seed = self._last_joint_target
        if seed is None:
            seed = state["q"]
            if not self.xbox.motion_input_active:
                # Menu starts on neutral. Hold the measured q exactly even where the
                # controller TCP read and the PC FK differ by coordinate quantization.
                requested_tcp = controller.pose(seed, reference_tcp=requested_tcp)
        def step_error(pose):
            return self._step_error(self.limits.pose(pose), previous)

        try:
            if self._use_qp:
                turn = np.zeros(3)
                if self.xbox.rotation_step_active:
                    # The incremental command uses the angular change the operator actually
                    # requested. Older absolute posture error belongs to the secondary task.
                    turn = _rotvec(rpy_matrix(np.deg2rad(requested_tcp[3:])) @
                                   rpy_matrix(np.deg2rad(request_origin[3:])).T)
                q_wire, applied_tcp = controller.command(
                    seed, requested_tcp, measured_q_deg=state["q"], measured_tcp_mm_deg=state["p"],
                    translation_active=self.xbox.translation_step_active, rotation_step_rad=turn,
                    posture=not self.xbox.rotation_requested, step_error=step_error)
            else:
                q_wire, applied_tcp = controller.command(seed, requested_tcp, step_error=step_error)
        except NoContinuousIK as exc:
            if self._last_joint_target is None:
                raise
            return self._last_joint_target, self._last_target, str(exc)
        return q_wire, applied_tcp, None

    def movetelel_abs(self, tpos, vel_ratio, acc_ratio):
        # The official Xbox/ACT source always supplies a TCP action in task_abs.
        if self._soft_stopping and self._joint_controller is not None:
            raise RuntimeError("Joint Absolute Soft Stop requires the last acknowledged joint target")
        self._send_tcp(tpos)

    def _team_frame(self, state, readback):
        """Use the captured Xbox frame once, then pair its ACK with the official RGB buffer."""
        frame, self._team_buffer = self._team_buffer, None
        if frame is None:
            raise RuntimeError("Joint Relative requires the current Collector observation")
        started = monotonic()
        sample = self.xbox.last_sample
        candidate = self._team.prepare(sample, self.xbox.team_step_mm)
        capture = not self.operational_team or self.xbox.recording_active
        if self._release_trace is not None:
            self._release_trace.observe_input(sample, self._team.translation, self._team.rotation,
                                              motion_active=candidate is not None)
        target = self._last_target
        if candidate is not None:
            wire = np.asarray(candidate, dtype=np.float32)
            absolute = self._team.origin_joint + wire.astype(float)
            ref = state["p"] if target is None else target
            target = self.limits.pose(self._joint_controller.pose(absolute, reference_tcp=ref))
        solve_s = monotonic() - started
        self._frame_state = None
        self._check_interrupt()
        if not self.xbox.sample_is_current() or self.shutdown:
            raise RuntimeError("Xbox sample expired before send or shutdown requested")
        if self._stall_evidence is not None:
            self._raise_tracking_stall(target, readback)

        if candidate is None:
            if self._release_trace is not None:
                self._release_trace.record_hold(target, joint_target=self._last_joint_target, teleop=readback)
            if target is None:
                self._team_gripper_frame_ready = True
                return
            if capture and self._recording_timing is not None:
                self._recording_timing.hold_action(accepted_at=self._last_joint_ack_at)
        else:
            self._sent_at = monotonic()
            reply = received_at = None
            try:
                reply = self._sdk.movetelej_rel(jpos=wire.tolist(), vel_ratio=self._control["vel_scale"],
                                                acc_ratio=self._control["acc_scale"])
                received_at = monotonic()
            finally:
                if self._release_trace is not None:
                    self._release_trace.record_send(self._sent_at, received_at, target, reply, teleop=readback,
                                                    joint_target=absolute, relative_target=wire, solve_s=solve_s)
            _ack(reply, "MoveTeleJ Joint Relative")
            self._team.accept(candidate)
            self._last_joint_target, self._last_target = absolute, target
            self._last_joint_ack_at = received_at
            if self._stall_detector is not None:
                self._stall_detector.acknowledge(target, active=True, sent_at=self._sent_at, ack_at=received_at)
            if capture and self._recording_timing is not None:
                self._recording_timing.arm_action(self._sent_at, accepted_at=received_at)

        if capture:
            frame[f"tele_abs_control_{self.robot_ids[0]}"] = target.copy()
            self._append_team_frame(**frame)
            if self.data_collector.traj_len == 1:
                print("ACT recording active. First frame uses an acknowledged Joint Relative target.", flush=True)
        self._team_gripper_frame_ready = True

    def _raise_tracking_stall(self, target, readback, *, stopping=False):
        self._teleop_event("tracking_stall", readback=readback, soft_stop=stopping,
                           withheld_target_mm_deg=target.tolist() if target is not None else None,
                           **self._stall_evidence)
        command = "MoveTeleJ" if self._joint_controller is not None else "MoveTeleL"
        raise RuntimeError(f"{self._mode_name} tracking stall after acknowledged {command} commands")

    def movetelej_abs(self, jpos, vel_ratio, acc_ratio):
        # Only the official joint_abs Soft Stop calls this raw joint entry.
        if (self._method != control_msgs.TELE_JOINT_ABSOLUTE or not self._soft_stopping
                or not np.array_equal(jpos, self._last_joint_target)):
            raise RuntimeError("Unauthorized Joint Absolute target")
        self._send_tcp(self._last_target)

    def _send_tcp(self, tpos):
        if (self.phase != "armed" or not self._collection_triggered or self.shutdown
                or not self.xbox.motion_permitted
                or not (self.operational_team or self.xbox.recording_active or self._soft_stopping)):
            raise RuntimeError(f"Unauthorized {self._mode_name} target")
        dt = self.robot_config.control_dt
        if self._team is None and self._sent_at is not None and not self._soft_stopping:
            sleep(max(0.0, dt - (monotonic() - self._sent_at)))
        requested = self.limits.pose(tpos)
        target = requested
        q_wire = self._last_joint_target
        solve_s = hold_reason = None
        trace_state = {} if (self._release_trace is not None and not self._soft_stopping
                             or self._stall_evidence is not None) else None
        if self._soft_stopping:
            if not np.array_equal(target, self._last_target) or not self._is_teleop_mode(observation=trace_state):
                raise RuntimeError(f"Official Soft Stop requires the last acknowledged target in {self._mode_name} mode")
            request = self.xbox.poll_operator()
            if self.xbox.last_error is not None:
                raise RuntimeError(self.xbox.last_error)
            if request is OperatorRequest.DISARM:
                raise _OperatorDisarmed
        else:
            state = self._frame_state
            if state is None or not self._is_teleop_mode(state, observation=trace_state):
                raise RuntimeError(f"{self._mode_name} mode was not confirmed for this frame")
            if self._team is not None:
                return self._team_frame(state, trace_state)
            previous = self._last_target
            if previous is None:
                previous = self.limits.pose(self.get_robot_data()["p"])
            request_origin = previous
            if self._use_qp and self._last_requested_tcp is not None:
                # The operator's absolute orientation and latched XYZ can have a
                # persistent residual. Check their INPUT increment here. Changing
                # measured-TCP XYZ is already rebased on the previous accepted XYZ.
                request_origin = previous.copy()
                if not self.xbox.rotation_rebased:
                    request_origin[3:] = self._last_requested_tcp[3:]
                if np.array_equal(requested[:3], self._last_requested_tcp[:3]):
                    request_origin[:3] = self._last_requested_tcp[:3]
            if error := self._step_error(requested, request_origin):
                raise ValueError(error)
            if self._joint_controller is not None:
                started = monotonic()
                q_wire, target, hold_reason = self._joint_goal(requested, state, previous, request_origin)
                solve_s = monotonic() - started
        self._frame_state = None
        self._check_interrupt()
        if not self.xbox.sample_is_current() or self.shutdown:
            raise RuntimeError("Xbox sample expired before send or shutdown requested")
        command = "MoveTeleJ" if self._joint_controller is not None else "MoveTeleL"
        if self._stall_evidence is not None:
            self._raise_tracking_stall(target, trace_state, stopping=self._soft_stopping)
        reply = None
        vel, acc = self._control["vel_scale"], self._control["acc_scale"]
        self._sent_at = monotonic()
        try:
            if self._joint_controller is None:
                reply = self._sdk.movetelel_abs(tpos=target.tolist(), vel_ratio=vel, acc_ratio=acc)
            else:
                reply = self._sdk.movetelej_abs(jpos=q_wire.tolist(), vel_ratio=vel, acc_ratio=acc)
        finally:
            if not self._soft_stopping and (self._release_trace is not None or self._stall_detector is not None):
                received_at = monotonic() if reply is not None else None
            if self._release_trace is not None and not self._soft_stopping:
                joint_trace = {} if q_wire is None else dict(requested_tcp=requested, joint_target=q_wire,
                                                             solve_s=solve_s, ik_hold_reason=hold_reason)
                self._release_trace.record_send(self._sent_at, received_at, target, reply,
                                                teleop=trace_state, **joint_trace)
        _ack(reply, command)
        self._last_target = target.copy()
        if self._joint_controller is not None and not self._soft_stopping:
            first_neutral = self._last_joint_target is None and not self.xbox.motion_input_active
            self._last_joint_target = q_wire.copy()
            # The official Collector buffered the original request just before tele_move.
            self.data_collector.traj[f"tele_abs_control_{self.robot_ids[0]}"][-1] = self._last_target.copy()
            if first_neutral or hold_reason is not None:
                reference = None
                if self._use_qp and self._last_requested_tcp is not None:
                    reference = self._last_requested_tcp[3:]
                self.xbox.reject_motion(self._last_target, rotation_reference=reference)
            if self._use_qp:
                self.xbox.last_acked_rpy = self._last_target[3:]
                if hold_reason is None:
                    self._last_requested_tcp = (self._last_target if first_neutral else requested).copy()
        if self.xbox.translation_reference == "measured_tcp":
            self.xbox.last_acked_xyz = self._last_target[:3]
        if self._stall_detector is not None and not self._soft_stopping:
            self._stall_detector.acknowledge(target, active=self.xbox.motion_input_active and hold_reason is None,
                                             measured_step_mm=self.xbox.measured_translation_step_mm,
                                             sent_at=self._sent_at, ack_at=received_at)
        if self._recording_timing is not None and not self._soft_stopping:
            self._recording_timing.arm_action(self._sent_at)

    def _move_gripper(self, mode, value):
        self._check_interrupt()
        if self._team is None:
            permitted = self._last_target is not None
        else:
            # The official loop calls Mark7 after this tick's mode, input and
            # arm dispatch have succeeded, including a skipped neutral tick.
            permitted = self._team_gripper_frame_ready and (self.operational_team or self.xbox.recording_active)
            self._team_gripper_frame_ready = False
        if (self.phase != "armed" or not permitted or self.shutdown
                or not self.xbox.motion_permitted or not self.xbox.sample_is_current()):
            raise RuntimeError("Gripper command requires current authorized Collector input")
        before_first_ack = self._team is not None and self._last_target is None
        if before_first_ack:
            if not self.xbox.gripper_input_edge:
                return
            mark7 = self.robot[self.robot_ids[0]].gripper_client
            previous = mark7.last_written_command
        if not self.operational_team or self.xbox.gripper_input_edge:
            self._official_gripper(mode, value)
        if before_first_ack and previous != mark7.last_written_command:
            command = mark7.last_written_command
            self._teleop_event("gripper_before_first_joint_ack", gripper_command=command)
            if not self.operational_team or self.xbox.recording_active:
                print(f"Mark7 {'open' if command else 'grasp'} command sent before ACT recording. "
                      "Training includes gripper actions from the first accepted arm movement.", flush=True)
        if self._recording_timing is not None and not self._soft_stopping:
            self._recording_timing.gripper_done()

    def exec_soft_stop(self, last_action, control_period, mode="task_abs"):
        if (self._team is not None and self.xbox.recording_finished
                and self.xbox.motion_permitted and not self.shutdown):
            # The official finish hook immediately calls set_idle -> _end_motion.
            # Replaying the absolute-mode Soft Stop here changes relative semantics.
            if self._stall_evidence is not None:
                self._raise_tracking_stall(None, {"op_state": self._frame_state["op_state"]}, stopping=True)
            return
        if (self.xbox.recording_finished and self.xbox.motion_permitted
                and not self.shutdown and self._last_target is not None):
            self._soft_stopping = True
            try:
                if self._joint_controller is not None:
                    last_action = {self.robot_ids[0]: self._last_joint_target.tolist()}
                    mode = "joint_abs"
                super().exec_soft_stop(last_action, control_period, mode)
            finally:
                self._soft_stopping = False
        elif self.xbox.last_error is None and self.xbox.take_operator_request() is OperatorRequest.DISARM:
            raise _OperatorDisarmed
        else:
            raise RuntimeError(self.xbox.last_error or "Collector input ended without operator confirmation")

    def _end_motion(self, error=None):
        self._stopping = True
        self._auto_arm_pending = False
        self._team_gripper_frame_ready = False
        self._team_buffer = None
        self.xbox.set_motion_permitted(False)
        self.xbox.take_operator_request()
        self._collection_triggered = False
        if self.phase == "fault" and self._owned_motion is None:
            self._stopping = False
            return
        self.phase = "fault" if error is not None else "disarmed"
        self.error = None if error is None else str(error) or type(error).__name__
        motion, self._owned_motion = self._owned_motion, None
        if motion is None:
            self._stopping = False
            return
        self.stop_confirmed = False
        try:
            if motion == "teleop":
                try:
                    self._stop_teleop("fault" if error is not None else "disarm")
                    self._wait(self._is_idle, self.limits.settle_s, "StopTeleOp Idle unconfirmed")
                    self.stop_confirmed = True
                    return
                except Exception as exc:
                    self.phase = "fault"
                    self.error = f"{self.error + '; ' if self.error else ''}{exc}"
            _ack(self._sdk.stop_motion(stop_category=StopCategory.CAT2), "StopMotion CAT2")
            self._wait(self._is_idle, self.limits.settle_s, "CAT2 Idle unconfirmed")
            self.stop_confirmed = True
        except Exception as exc:
            self.phase = "fault"
            self.error = f"{self.error + '; ' if self.error else ''}{exc}"
        finally:
            self._stopping = False

    def collect_buffer(self, *, include_images=True):
        self._check_interrupt()
        self._frame_state = None
        if include_images and self._recording_timing is not None:
            self._recording_timing.begin_frame()
        if include_images and self._release_trace is None and self._stall_detector is None:
            return super().collect_buffer()
        started_at = monotonic()
        robot_id = self.robot_ids[0]
        if include_images:
            observation = super().collect_buffer()
        else:
            # Free teleop uses the current robot sample without copying either RGB image.
            observation = {f"p_{robot_id}": self.get_robot_data()["p"]}
        state = self._frame_state
        if self._release_trace is not None:
            self._release_trace.observe_frame(started_at, self._state_reply_at, observation[f"p_{robot_id}"],
                                              state.get("q", []), op_state=state["op_state"],
                                              requested_at=self._state_request_at, qdes=state.get("qdes"))
        if self._stall_detector is not None:
            self._stall_evidence = self._stall_detector.observe(
                state["p"], state.get("q"), requested_at=self._state_request_at, observed_at=self._state_reply_at,
                in_teleop=state["op_state"] == ROBOT_STATE.TELE_OP)
        return observation

    def _operational_tick(self):
        """Dispatch one Xbox frame. Menu changes capture without resetting relative control."""
        device = self.xbox.get_input(robot_pose=self.latest_robot_state["p"])
        request = self.xbox.take_operator_request()
        if self.xbox.last_error is not None:
            raise RuntimeError(self.xbox.last_error)
        if request is OperatorRequest.DISARM:
            self._manual_disarm = True
            raise _OperatorDisarmed
        if not device["valid"]:
            raise RuntimeError("Xbox input unavailable during team teleop")
        toggle = device["button"] and not (self.pending_episode or self.saving_episode)
        recording = self.xbox.recording_active
        returning_home = request is OperatorRequest.HOME
        if recording and toggle and not returning_home:
            self.xbox.begin_auto_arm_wait()
        frame = self.collect_buffer(include_images=not returning_home and (recording != toggle))
        if returning_home or (recording and toggle):
            state = self._frame_state
            if state["op_state"] != ROBOT_STATE.TELE_OP:
                raise RuntimeError(f"Joint Relative lost before stop, controller state {state['op_state']}")
            if self._stall_evidence is not None:
                self._raise_tracking_stall(None, {"op_state": state["op_state"]}, stopping=True)
            if returning_home:
                self.home(request)
                return request
        if toggle:
            if recording:
                self.xbox.set_recording_active(False)
                self.exec_soft_stop(None, self.robot_config.control_dt)
                self.exec_finish_movement()
                return
            home = self.limits.home
            joints = _vector(self._frame_state["q"], 6)
            if np.max(np.abs(joints - home.joints_deg)) <= home.tolerance_deg:
                self.episode_result = ""
                self.xbox.set_recording_active(True)
                print("Recording requested at Home.", flush=True)
            else:
                self.episode_result = "Home Position으로 이동한 후 녹화를 시작하세요. (View+Y)"
                print(self.episode_result, flush=True)
        robot_id = self.robot_ids[0]
        frame[f"gripper_command_{robot_id}"] = self.xbox.gripper
        self._stage_team_frame(**frame)
        self._send_tcp(self._frame_state["p"])
        self._move_gripper("thread", {robot_id: self.xbox.gripper})

    def exec_collection(self, mode="current", *, read_decision=None):
        if mode == "start":
            return self.home()  # Home then require a new Share edge. No automatic ARM.
        if (mode != "current" or self.phase != "armed" or (self.pending_episode and not self.operational_team)
                or self._collection_triggered or self.shutdown):
            return False
        self._collection_triggered = True
        try:
            if self.limits.detect_tracking_stall:
                self._stall_detector = TrackingStallDetector(self.robot_config.control_dt)
            if self._release_trace is not None:
                self._release_trace.begin_episode()
            if self._recording_timing is not None and not (self.pending_episode or self.saving_episode):
                self._recording_timing.reset()
            if self.operational_team:
                self.exec_start_movement()
                while self._collection_triggered:
                    started = monotonic()
                    if self.pending_episode and read_decision is not None:
                        read_decision()
                    if self._operational_tick() is OperatorRequest.HOME and read_decision is not None:
                        read_decision(drain=True)
                    if self.saving_episode:
                        self._finish_save()
                    if self._collection_triggered:
                        sleep(max(0., self.robot_config.control_dt - (monotonic() - started)))
            else:
                self._collection_fn()  # Official loop in the foreground so exceptions propagate.
            if (self.phase == "disarmed" and self.stop_confirmed and not self.shutdown
                    and self.xbox.recording_finished and self.data_collector.traj_len > 0
                    and not self.saving_episode):
                self.pending_episode = True
                if self.operational_team:
                    self._auto_arm_pending = not self._manual_disarm
                    if self._recording_timing is not None:
                        self._recording_timing.frame = None
        except _OperatorDisarmed:
            if self.operational_team:
                self._manual_disarm = True
            self._end_motion()
        except BaseException as exc:
            self._end_motion(exc)
            if not isinstance(exc, Exception):
                raise
        finally:
            self._stall_detector = None
            self._stall_evidence = None
            if self._owned_motion is not None:
                self._end_motion("Collector exited without stop")
            if self._release_trace is not None:
                buffered = self.data_collector.traj_len
                if self.operational_team and (self.saving_episode or
                                              (self.pending_episode and not self.xbox.recording_finished)):
                    buffered = 0  # Free teleop after recording belongs to a different Trace attempt.
                self._release_trace.finish_episode(frames=buffered, phase=self.phase,
                                                   error=self.error, stop_confirmed=self.stop_confirmed)
            if not (self.pending_episode or self.saving_episode):
                if self.data_collector.traj_len:
                    self.episode_result = "Episode discarded before save."
                elif self._team is not None and self.phase == "disarmed" and self.xbox.recording_finished:
                    self.episode_result = "첫 관절 ACK 전에 종료했습니다. 기록된 Episode가 없습니다."
                    print(self.episode_result, flush=True)
                    if self.operational_team and self.stop_confirmed and not self._manual_disarm and not self.shutdown:
                        self._auto_arm_pending = True
                self.data_collector.init_data_buffer()
                if self._recording_timing is not None:
                    self._recording_timing.reset()
        return self.pending_episode

    def exec_home_movement(self, wait=False):
        return self.home()

    def _check_work_start_route(self, state):
        start = self._work_start_route
        if start is None:
            return
        joints = _vector(state["q"], 6)
        if self._home_request is OperatorRequest.WORK_START:
            if any(np.max(np.abs(joints - origin)) <= start.tolerance_deg for origin in start.movej_from_joints_deg):
                return
            target = "work_start"
        else:
            target = "p1" if self._home_request is OperatorRequest.P1 else "home"
            at_start = np.max(np.abs(joints - start.joints_deg)) <= start.tolerance_deg
            if at_start and target in start.movej_exit_targets:
                self._leaving_work_start = True
                return
            # An approved exit must still originate at work start on the final Idle read.
            if not at_start and not self._leaving_work_start:
                return
        self._teleop_event("work_start_movej_locked", target=target, measured_q_deg=joints.tolist())
        if self.operational_team:
            raise _WorkStartRouteLocked("이전 작업 시작 자세에서 Home으로 직접 복귀하는 경로는 현장 미승인입니다.")
        if target == "work_start" and start.movej_from_joints_deg == (self.limits.home.joints_deg,):
            raise _WorkStartRouteLocked(f"View+A requires Home (±{start.tolerance_deg:g}° per joint). "
                                        f"Measured J1–J6: {joints.round(2).tolist()}°.")
        raise _WorkStartRouteLocked(f"MoveJ to {target} is locked from measured J1–J6 "
                                    f"{joints.round(2).tolist()}°. Check the field-approved route in the trial profile.")

    def home(self, request=None):
        if not self.operational_team:
            return self._move_to_preset(request)
        if request is not OperatorRequest.HOME or self.xbox.recording_active:
            return False
        if self.pending_episode or self.saving_episode:
            # A requested return must reach Home before disposition can resume teleop.
            self._auto_arm_pending = False
        try:
            with self.xbox.watch_home_stop():
                if self.phase == "armed":
                    self._end_motion()
                    if self.phase != "disarmed" or not self.stop_confirmed:
                        return False
                return self._move_to_preset(request)
        except OSError as exc:
            self._end_motion(exc)
            return False

    def _home_input_ready(self, request):
        ready = self.xbox.check_neutral(home_request=request)
        if not ready and not self.operational_team:
            return False
        pending = self.xbox.take_operator_request()
        if self.operational_team and self.xbox.last_error is not None:
            raise RuntimeError(self.xbox.last_error)
        if self.operational_team and pending is OperatorRequest.DISARM:
            self._manual_disarm = True
            raise _OperatorDisarmed
        return ready and pending is None

    def _move_to_preset(self, request):
        home = self.limits.home
        p1 = request is OperatorRequest.P1
        work_start = request is OperatorRequest.WORK_START
        if p1 and self.limits.enable_p1 is not True:
            return False
        if work_start and self._work_start_route is None:
            return False
        if (home is None or self.phase != "disarmed" or self.shutdown
                or (self.pending_episode and not (self.operational_team and request is OperatorRequest.HOME))
                or (self.saving_episode and not self.operational_team) or self._collection_triggered):
            return False
        target = _P1_JOINTS_DEG if p1 else home.joints_deg
        name = _MOVEJ_NAMES.get(request, "Home")
        tolerance = home.tolerance_deg
        if work_start:
            target = self._work_start_route.joints_deg
            tolerance = min(tolerance, self._work_start_route.tolerance_deg)
        try:
            if not self._home_input_ready(request):
                return False
            self.phase = "home"
            self._home_request = request
            self.stop_confirmed = False
            params = self.robot_config.robot_params[self.robot_ids[0]]
            original = params["home_pos"]
            try:
                params["home_pos"] = list(target)
                super().exec_home_movement(wait=False)
            finally:
                params["home_pos"] = original

            def arrived():
                if self.operational_team:
                    interrupt = self.xbox.poll_interruption()
                    if self.xbox.last_error is not None:
                        raise RuntimeError(self.xbox.last_error)
                    if interrupt is OperatorRequest.DISARM:
                        self._manual_disarm = True
                        raise _OperatorDisarmed
                else:
                    if not self.xbox.check_neutral(home_request=request):
                        raise RuntimeError(f"Xbox during {name}: {self.xbox.last_error or 'input not neutral'}")
                    pending = self.xbox.take_operator_request()
                    if pending is not None:
                        raise RuntimeError(f"Xbox {pending.name} requested during {name}")
                state = self.get_robot_data()
                if self._release_trace is not None:
                    self._release_trace.observe_home(monotonic(), state)
                motion = self._motion_data()
                if motion["traj_state"] in (common_msgs.TRAJ_ERROR, common_msgs.TRAJ_CANCELLING):
                    raise RuntimeError(f"{name} trajectory failed or was cancelled")
                joints = _vector(state["q"], 6)
                return self._is_idle(state, motion) and np.max(np.abs(joints - target)) <= tolerance

            self._wait(arrived, home.settle_s, f"{name} target and Idle unconfirmed")
            self.phase, self._owned_motion = "disarmed", None
            self.stop_confirmed = True
            if work_start or self._leaving_work_start:
                self._teleop_event("work_start_movej_reached", target=name, measured_q_deg=list(self.latest_robot_state["q"]),
                                   target_q_deg=list(target))
            if self.operational_team:
                self._poll_paused_input()
                if self.phase == "fault":
                    return False
                self._auto_arm_pending = not self._manual_disarm
                self.episode_result = "Home 도착."
            elif self._work_start_route is not None:
                self.episode_result = f"{name} reached. DISARM."
            return True
        except _OperatorDisarmed:
            self._end_motion()
            return False
        except _WorkStartRouteLocked as exc:
            # The existing Idle read confirmed a stationary arm; no SDK move was sent.
            self.phase, self.stop_confirmed = "disarmed", True
            self.episode_result = f"DISARM. {exc}"
            print(self.episode_result, flush=True)
            return False
        except BaseException as exc:
            self._end_motion(exc)
            if self._release_trace is not None and (work_start or self._leaving_work_start):
                sample = self.xbox.last_sample
                self._teleop_event("work_start_movej_failed", target=name, error=self.error,
                                   last_valid_xbox_sample=asdict(sample) if sample is not None else None,
                                   idle_stop_confirmed=self.stop_confirmed)
            if not isinstance(exc, Exception):
                raise
            return False
        finally:
            self._home_request = None
            self._leaving_work_start = False

    def movej(self, jtarget, vel_ratio, acc_ratio, blending_type):
        home = self.limits.home
        target = self.robot_config.robot_params[self.robot_ids[0]]["home_pos"]
        if (self.phase != "home" or self.shutdown or home is None or self._owned_motion is not None
                or tuple(jtarget) != tuple(target) or (vel_ratio, acc_ratio) != (home.vel_ratio, home.acc_ratio)):
            raise RuntimeError("Unauthorized MoveJ")
        state = self._require_idle()
        observed_at = monotonic() if self._release_trace is not None else None
        name = _MOVEJ_NAMES.get(self._home_request, "Home")
        self._check_work_start_route(state)
        self._require_ready_drives(check_controller=True)
        if not self._home_input_ready(self._home_request):
            raise RuntimeError(f"Xbox not neutral or new request before {name} send")
        self._check_interrupt()
        self._owned_motion = "home"
        if self._release_trace is not None:
            if self._home_request is OperatorRequest.WORK_START or self._leaving_work_start:
                self._teleop_event("work_start_movej_send", target=name, measured_q_deg=list(state["q"]),
                                   target_q_deg=list(jtarget))
            self._release_trace.begin_home(name, observed_at, state)
        _ack(self._sdk.movej(jtarget=jtarget, vel_ratio=vel_ratio, acc_ratio=acc_ratio,
                             blending_type=blending_type), f"MoveJ {name}")

    def poll_operator(self):
        if self._auto_arm_pending and self.phase == "disarmed" and not (self.pending_episode or self.saving_episode):
            self._arm(automatic=True)
            return
        request = self.xbox.poll_operator()
        if self.xbox.last_error is not None:
            self._end_motion(self.xbox.last_error)
        elif request is OperatorRequest.ARM:
            self._auto_arm_pending = False
            self._arm()
        elif request is OperatorRequest.DISARM:
            if self.operational_team:
                self._manual_disarm = True
            self._end_motion()
        elif request in (OperatorRequest.HOME, OperatorRequest.P1, OperatorRequest.WORK_START):
            self.home(request)
            return request

    def _poll_paused_input(self):
        if self.phase == "fault":
            return
        request = self.xbox.poll_interruption()
        if self.xbox.last_error is not None:
            self._end_motion(self.xbox.last_error)
        elif request is OperatorRequest.DISARM:
            self._manual_disarm = True
            self._auto_arm_pending = False

    def select_dataset(self, dataset):
        if (self.phase != "disarmed" or self.pending_episode or self._collection_triggered
                or self.saving_episode or self.shutdown or self._recording_timing is None):
            return False
        collector = self.data_collector
        collector.DATA_DIR = str(dataset.path / "data" / collector.task_name)
        collector.DATA_VIZ_DIR = str(dataset.path / "viz" / collector.task_name)
        collector.traj_num = dataset.next_episode
        self._recording_timing.directory = dataset.path / "timing"
        self.dataset = dataset
        self.episode_result = ""
        return True

    def _episode_references(self):
        home = self.limits.home
        references = [] if home is None else [("home", home.joints_deg, home.tolerance_deg)]
        if home is not None and self.xbox.enable_p1:
            references.append(("p1", _P1_JOINTS_DEG, home.tolerance_deg))
        if self._work_start_route is not None and self.xbox.enable_work_start:
            start = self._work_start_route
            references.append(("work_start", start.joints_deg, start.tolerance_deg))
        return references

    @staticmethod
    def _save_episode(collector, timing, dataset, frames, references):
        episode_id = collector.traj_num
        if dataset is not None:
            dataset.check_save(episode_id)
            if not frames or len(timing.rows) != frames:
                raise ValueError("Timing does not match the pending Episode")
        collector.save_data_buffer()
        if timing is not None:
            timing.save(episode_id, frames)
        try:
            collector.visualize_last_data()
        finally:
            if dataset is not None:
                dataset.register(episode_id, frames, timing.rows, references)
        if isinstance(collector, _EpisodeFiles):
            collector.traj.clear()

    def _clear_episode(self):
        if self.operational_team:
            # Free teleop may already be running. init_data_buffer() also resets Xbox.
            self.data_collector.traj = dict.fromkeys(self.data_collector.data_types)
            self.data_collector.traj_len = 0
        else:
            self.data_collector.init_data_buffer()
        if self._recording_timing is not None:
            self._recording_timing.reset()

    def _finish_save(self, *, wait=False):
        future = self._save_future
        if future is None or not (wait or future.done()):
            return
        files = self._saving_files
        episode_id = self.data_collector.traj_num
        try:
            future.result()
            self.episode_result = f"Episode {episode_id + 1} saved."
        except Exception as exc:
            self.episode_result = f"Episode {episode_id + 1}: {exc}"
            print(f"Episode {episode_id}: {exc}", flush=True)
            if files.traj_num == episode_id or (self.dataset is not None and self.dataset.next_episode == episode_id):
                # Keep the decision open; the existing collision check protects partial files.
                self.data_collector.traj = files.traj
                self.pending_episode = True
                return
        finally:
            self._save_future = self._saving_files = None
            self.saving_episode = False
        self.data_collector.traj_num = files.traj_num
        self._clear_episode()

    def key(self, char):
        if self.shutdown or (self.phase == "fault" and not (self.operational_team and self.pending_episode)):
            return False
        if not self.operational_team and char in ("1", "2"):
            return self.home()
        if not self.operational_team and char == "3":
            return self.exec_collection()
        if (not self.pending_episode or self.phase in ("home", "arming") or self._stopping
                or char not in ("s", "e")):
            return False
        collector = self.data_collector
        episode_id = collector.traj_num
        if char == "s":
            frames = collector.traj_len
            references = self._episode_references()
            if self.operational_team:
                files = _EpisodeFiles(collector)
                try:
                    if self._writer is None:
                        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="act-save")
                    self._save_future = self._writer.submit(self._save_episode, files, copy(self._recording_timing),
                                                            self.dataset, frames, references)
                except RuntimeError as exc:
                    if self._writer is not None:
                        self._writer.shutdown(cancel_futures=True)
                        self._writer = None
                    collector.traj = files.traj
                    self.episode_result = f"Episode {episode_id + 1}: {exc}"
                    print(f"Episode {episode_id}: {exc}", flush=True)
                    return False
                self._saving_files = files
                self.saving_episode = True
                self.pending_episode = False
                return True
            try:
                self.saving_episode = True
                self._save_episode(collector, self._recording_timing, self.dataset, frames, references)
            except Exception as exc:
                if self.dataset is None:
                    raise
                self.episode_result = f"Episode {episode_id + 1}: {exc}"
                print(f"Episode {episode_id}: {exc}", flush=True)
                return False
            finally:
                self.saving_episode = False
            self.episode_result = f"Episode {episode_id + 1} saved."
        else:
            self.episode_result = f"Episode {episode_id + 1} discarded."
            print("Not saved", flush=True)
        self.pending_episode = False
        self._clear_episode()
        return True

    def _signal(self, signum, frame):
        if not self.shutdown:
            self.shutdown = True
            if not self._stopping:
                raise KeyboardInterrupt(signal.Signals(signum).name)

    def _check_interrupt(self):
        if self._pending_signal is not None:
            signum = self._pending_signal()
            if signum is not None:
                self._signal(signum, None)

    def run(self, read_key, *, allow_save=True, read_gui_key=None, pending_signal=None):
        """Dispatch operator decisions on the same foreground thread as robot control."""
        readers = (read_key,) if read_gui_key is None else (read_key, read_gui_key)

        def read_decision(*, drain=False):
            for reader in readers:
                char = reader()
                if drain:
                    while char:
                        char = reader()
                elif allow_save or char != "s":
                    self.key(char)

        self._pending_signal = pending_signal
        handlers = ({sig: signal.signal(sig, self._signal) for sig in (signal.SIGINT, signal.SIGTERM)}
                    if pending_signal is None else {})
        try:
            if self.phase == "disarmed" and not (self.pending_episode or self.saving_episode):
                self._auto_arm_pending = self.operational_team and not self._manual_disarm
            while not self.shutdown and (self.phase != "fault" or (self.operational_team and self.pending_episode)):
                self._check_interrupt()
                read_decision()
                if self.phase == "disarmed" and self.poll_operator() is OperatorRequest.HOME:
                    # Discard decisions entered during the synchronous MoveJ.
                    read_decision(drain=True)
                    if self.phase == "fault":
                        print(f"Home fault: {self.error}.", flush=True)
                if self.phase == "armed":
                    self.exec_collection(read_decision=read_decision)
                    while read_key():
                        pass  # Keys entered during TeleOp cannot trigger a later Home/save.
                    if self.stop_confirmed:
                        print("DISARM. Controller reported Idle with stopped motion and an empty queue.")
                    if self.pending_episode:
                        print("Press s to save or e to discard." if allow_save else "Press e to discard.")
                if self.saving_episode:
                    self._finish_save()
                sleep(self.robot_config.control_dt)
            return self.phase != "fault"
        except KeyboardInterrupt as exc:
            if self._owned_motion is not None:
                self._end_motion(exc)
            return self.phase != "fault"
        finally:
            self.shutdown = True
            try:
                if self._owned_motion is not None:
                    self._end_motion("Foreground exited before confirmed stop")
                self._finish_save(wait=True)
            finally:
                self._pending_signal = None
                for sig, handler in handlers.items():
                    signal.signal(sig, handler)

    def close(self):
        self.shutdown = True
        try:
            if self._owned_motion is not None:
                self._end_motion("Session closed before confirmed stop")
            if self._saved_teleop_params is not None and self.stop_confirmed:
                self._team_parameters(restore=True)
        finally:
            try:
                if self._writer is not None:
                    self._writer.shutdown(wait=True)
                    self._finish_save(wait=True)
            finally:
                try:
                    self.xbox.exit()
                finally:
                    # Drop the official camera handlers after stopping arm commands.
                    self.camera = {}
                    gripper = self.robot[self.robot_ids[0]].gripper_client
                    if gripper is not None:
                        gripper.close()
