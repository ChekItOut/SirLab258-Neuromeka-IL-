"""Xbox input for the official Neuromeka IL Task Absolute collector."""

from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum, auto
from numbers import Real
from select import POLLERR, POLLHUP, POLLNVAL, poll
from time import monotonic

import numpy as np

from data_collector.device.base import BaseDevice
from helper.math_utils import TaskControlTransformation


@dataclass(frozen=True)
class XboxSample:
    timestamp: float
    # LX, LY, LT, RT, RX, hat X, hat Y in Linux evdev axis order/signs.
    axes: tuple[float, ...]
    record: bool = False
    grasp: bool = False
    open: bool = False
    share: bool = False
    view: bool = False
    y: bool = False
    lb: bool = False
    rb: bool = False
    raw_axes: tuple[int, ...] | None = None
    x: bool = False


class OperatorRequest(Enum):
    ARM = auto()
    DISARM = auto()
    HOME = auto()
    P1 = auto()
    WORK_START = auto()


@dataclass(frozen=True)
class TrackingLimit:
    position_start_mm: float
    position_full_mm: float
    rotation_start_deg: float
    rotation_full_deg: float

    def __post_init__(self):
        values = (self.position_start_mm, self.position_full_mm,
                  self.rotation_start_deg, self.rotation_full_deg)
        if (not all(isinstance(value, Real) and not isinstance(value, bool) and np.isfinite(value)
                    for value in values)
                or not 0 < self.position_start_mm < self.position_full_mm
                or not 0 < self.rotation_start_deg < self.rotation_full_deg <= 180):
            raise ValueError("Tracking limit requires positive, ordered mm and degree thresholds")


class EvdevXbox:
    def __init__(self, device, codes, *, share_code=None, clock=monotonic):
        self.device = device
        self.clock = clock
        self._poll = None
        self.capture_raw_axes = False
        self._x_code = codes.BTN_X
        self._key_event, self._sync_event, self._sync_dropped = codes.EV_KEY, codes.EV_SYN, codes.SYN_DROPPED
        self._keys = None
        self._watch_stop = self._share_press = False
        self.axes = (codes.ABS_X, codes.ABS_Y, codes.ABS_Z, codes.ABS_RZ,
                     codes.ABS_RX, codes.ABS_HAT0X, codes.ABS_HAT0Y)
        self.buttons = {
            "record": codes.BTN_START, "grasp": codes.BTN_SOUTH, "open": codes.BTN_EAST,
            "share": codes.KEY_RECORD if share_code is None else share_code,
            "view": codes.BTN_SELECT, "y": codes.BTN_Y, "lb": codes.BTN_TL, "rb": codes.BTN_TR,
        }

    @classmethod
    def connect(cls, path, *, share_code=None):
        from evdev import InputDevice, ecodes

        device = InputDevice(path)
        try:
            source = cls(device, ecodes, share_code=share_code)
            capabilities = device.capabilities(absinfo=False)
            if (not set(source.axes).issubset(capabilities.get(ecodes.EV_ABS, ()))
                    or not set(source.buttons.values()).issubset(capabilities.get(ecodes.EV_KEY, ()))):
                raise ValueError("Expected the Xbox evdev axis and button profile")
            source._poll = poll()
            source._poll.register(device.fd, POLLERR | POLLHUP | POLLNVAL)
        except Exception:
            device.close()
            raise
        return source

    def read(self, *, interrupt_only=False):
        # Query current kernel state even when no input events have arrived.
        timestamp = self.clock()
        if self._poll is not None and self._poll.poll(0):
            raise OSError("Xbox evdev descriptor removed or unavailable")
        axes = []
        raw_axes = [] if self.capture_raw_axes else None
        for index, code in enumerate(self.axes):
            axis = self.device.absinfo(code)
            if axis is None or axis.max <= axis.min or not axis.min <= axis.value <= axis.max:
                raise ValueError(f"Invalid Xbox axis {code}")
            value = (axis.value - axis.min) / (axis.max - axis.min)
            axes.append(value if index in (2, 3) else 2 * value - 1)
            if raw_axes is not None:
                raw_axes.append(axis.value)
        if interrupt_only:
            self.begin_stop_watch()
        if self._watch_stop:
            # EVIOCGKEY (active_keys) flushes queued key events. Track current
            # keys from the same fd instead, retaining a short Share down/up.
            self._read_key_events()
            self._watch_stop = interrupt_only
        else:
            self._keys = set(self.device.active_keys())
        keys = self._keys
        return XboxSample(timestamp, tuple(axes), raw_axes=None if raw_axes is None else tuple(raw_axes),
                          x=self._x_code in keys,
                          **{name: code in keys for name, code in self.buttons.items()})

    def close(self):
        self.device.close()

    def _read_key_events(self, *, baseline=False):
        while (event := self.device.read_one()) is not None:
            if event.type == self._sync_event and event.code == self._sync_dropped and not baseline:
                raise OSError("Xbox evdev dropped events during stop monitoring")
            if event.type == self._key_event:
                if event.value == 1:
                    self._keys.add(event.code)
                    if event.code == self.buttons["share"]:
                        self._share_press = True
                elif event.value == 0:
                    self._keys.discard(event.code)

    def begin_stop_watch(self):
        if not self._watch_stop:
            if self._keys is None:
                # Establish device state at startup, discarding earlier button history.
                self._keys = set(self.device.active_keys())
            # The previous active_keys snapshot already consumed older EV_KEY events.
            # Clear stale synchronization reports while preserving later key changes.
            self._read_key_events(baseline=True)
            self._watch_stop = True

    def take_share_press(self):
        pressed, self._share_press = self._share_press, False
        return pressed


def _shape(value, deadzone):
    return (max(0.0, value - deadzone) / (1 - deadzone)) ** 2


def _cap(vector, limit=1.0):
    return vector / max(1.0, float(np.linalg.norm(vector)) / limit)


def rpy_matrix(rpy):
    """The official Rz @ Ry @ Rx convention, evaluated in float64."""
    roll, pitch, yaw = np.asarray(rpy, dtype=np.float64)
    sr, sp, sy = np.sin((roll, pitch, yaw))
    cr, cp, cy = np.cos((roll, pitch, yaw))
    return np.array([
        [cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
        [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
        [-sp, cp * sr, cp * cr],
    ])


def _bounded_rpy_step(step, current_pitch, budget):
    roll, pitch, yaw = step
    # In ZYX the roll/yaw axes overlap by -sin(pitch). Use the largest
    # angular speed along this Euler step, including any interior extremum.
    coupling = -2 * roll * yaw
    if coupling == 0:
        return step
    next_pitch = current_pitch + pitch
    low, high = sorted((current_pitch, next_pitch))
    peak_pitch = np.copysign(np.pi / 2, coupling)
    if (peak_pitch - low) % (2 * np.pi) <= high - low:
        overlap = abs(coupling)
    else:
        overlap = max(coupling * np.sin(current_pitch), coupling * np.sin(next_pitch))
    length_bound_sq = step @ step + overlap
    if length_bound_sq > budget * budget:
        return step * (budget / np.sqrt(length_bound_sq))
    return step


def _limit_tracking_step(step, error_at, start, full):
    current, proposed = error_at(0.0), error_at(1.0)
    onset = max(current, start)
    if proposed <= onset:
        return step
    progress = min(1.0, (onset - start) / (full - start))
    gain = (1.0 - progress) ** 2 * (1.0 + 2.0 * progress)
    allowed = max(current, min(full, onset + gain * (proposed - onset)))
    if proposed <= allowed:
        return step

    # Stay on the requested path, including any initial error-reducing part.
    low, high = 0.0, 1.0
    for _ in range(16):
        fraction = (low + high) / 2.0
        if error_at(fraction) <= allowed:
            low = fraction
        else:
            high = fraction
    return step * low


class XboxDevice(BaseDevice):
    CONTROL_MODE = 0  # Neuromeka SDK TELE_TASK_ABSOLUTE
    SPEED_LEVELS = 10

    def __init__(self, source, *, control_dt, max_pos_speed, max_rot_speed,
                 max_age=0.25, initial_gripper=1, speed_level=1, clock=monotonic,
                 translation_reference="previous_target"):
        limits = (control_dt, max_pos_speed, max_rot_speed, max_age)
        if not all(np.isfinite(value) and value > 0 for value in limits):
            raise ValueError("Xbox timing and speed limits must be finite and positive")
        if initial_gripper not in (0, 1):
            raise ValueError("Expected binary initial gripper command")
        if type(speed_level) is not int or not 1 <= speed_level <= self.SPEED_LEVELS:
            raise ValueError(f"Xbox speed level must be an integer from 1 to {self.SPEED_LEVELS}")
        if translation_reference not in ("previous_target", "measured_tcp"):
            raise ValueError("translation_reference must be previous_target or measured_tcp")
        self.translation_reference = translation_reference
        self.source = source
        self.control_dt = control_dt
        self.max_age = max_age
        self.clock = clock
        self.max_pos_speed = max_pos_speed
        self.max_target_step_mm = max_pos_speed * control_dt * 1000.
        self.max_rot_speed = max_rot_speed
        self.speed_level = speed_level
        self.gripper = initial_gripper
        self.transform = TaskControlTransformation([0.0, 0.0, 0.0])
        self._closed = False
        self._start_pose = None
        self._replay_start = False
        self._motion_permitted = False
        self.last_sample = None
        self._request = None
        self._gripper_edges = (False, False)
        self.last_sample_time = None
        self.input_observer = None
        self.team_controller = None
        self.operational_team = False
        self._watching_home_stop = False
        self.recorder_action = None
        self.enable_p1 = False
        self.enable_work_start = False
        self.tracking_limit = None
        self.reset()

    def use_team_input(self, controller, *, operational=False):
        self.team_controller = controller
        self.operational_team = operational
        p = controller.parameters
        self.SPEED_LEVELS = round(p["max_linear_step_mm"] / p["linear_step_delta_mm"])
        if operational:
            # 100 mm/s is between the old 97.5 and 105 mm/s settings. Keep
            # the fractional starting point and the original +/- one-step buttons.
            self.speed_level = (100. / p["control_hz"]) / p["linear_step_delta_mm"]
        else:
            self.speed_level = round(p["linear_step_mm"] / p["linear_step_delta_mm"])
        self.max_pos_speed = p["max_linear_step_mm"] * p["control_hz"] / 1000.
        self.max_rot_speed = p["angular_speed_rad_s"]

    @property
    def team_step_mm(self):
        return self.speed_level * self.team_controller.parameters["linear_step_delta_mm"]

    def reset(self):
        # The official scheduler resets and reads again on the start edge.
        if self._replay_start:
            self._start_pose = None
        self._replay_start = self._start_pose is not None
        self._active = False
        self.motion_input_active = False
        self.translation_step_active = False
        self.rotation_requested = self.rotation_rebased = False
        self._translation_was_active = False
        self.last_acked_xyz = None
        self.last_acked_rpy = None
        self.measured_translation_step_mm = 0. if self.translation_reference == "measured_tcp" else None
        self._record_down = None
        self._offset = np.zeros(6)
        self._rotation_step = None
        self.last_error = None
        self.recording_finished = False
        self.transform.reset()

    def exit(self):
        if not self._closed:
            self.set_motion_permitted(False)
            self._request = None
            self._closed = True
            self.source.close()

    @property
    def motion_permitted(self):
        return self._motion_permitted

    @property
    def recording_active(self):
        return self._active

    def set_recording_active(self, active):
        self.recording_finished = self._active and not active
        self._active = active

    @property
    def gripper_input_edge(self):
        return any(self._gripper_edges)

    @property
    def rotation_step_active(self):
        return self._rotation_step is not None and np.any(self._rotation_step)

    @property
    def translation_speed(self):
        return self.max_pos_speed * self.speed_level / self.SPEED_LEVELS

    @property
    def rotation_speed(self):
        return self.max_rot_speed * self.speed_level / self.SPEED_LEVELS

    def set_motion_permitted(self, permitted):
        """Accept explicit permission from an external owner after mode verification."""
        if type(permitted) is not bool:
            raise ValueError("Expected an explicit boolean motion permission")
        if permitted and (self._closed or self.last_error is not None):
            raise RuntimeError("Cannot permit motion after Xbox shutdown or a latched input error")
        if permitted != self._motion_permitted:
            self._record_down = (bool(self.last_sample.record)
                                 if self.operational_team and self.last_sample is not None else None)
        self._motion_permitted = permitted
        if not permitted:
            self._active = False
            self._start_pose = None
            self._replay_start = False

    def take_operator_request(self):
        request, self._request = self._request, None
        return request

    def sample_is_current(self):
        return (not self._closed and self.last_error is None and self.last_sample_time is not None
                and 0 <= self.clock() - self.last_sample_time <= self.max_age)

    def check_neutral(self, *, home_request=None, interrupt_only=False):
        """Require a current sample, including each trigger independently."""
        if self._closed or self.last_error is not None:
            return False
        previous = self.last_sample
        try:
            sample, axes = self._read(interrupt_only=interrupt_only)
        except (OSError, TypeError, ValueError) as exc:
            self._fail(exc)
            return False
        translation, rotation = self._motion(axes)
        if self.operational_team:
            # The actual ROS-style trigger scaling can produce a small nonzero
            # step near the evdev deadzone. Check the original team's neutral
            # definition as well when enabling motion. Chords are checked below.
            if not self.team_controller.motion_profile.neutral(
                    self.team_controller.joy_axes(sample), (False,) * 12):
                return False
        # An already accepted pose chord may be held or released in either order.
        # Fresh presses still go through the normal request and interlock checks.
        held_view = home_request is not None and previous is not None and previous.view
        held_y = home_request is OperatorRequest.HOME and previous is not None and previous.y
        held_x = home_request is OperatorRequest.P1 and previous is not None and previous.x
        held_a = home_request is OperatorRequest.WORK_START and previous is not None and previous.grasp
        return not (np.any(translation) or np.any(rotation) or np.any(axes[2:4] > 0.08)
                    or sample.record or sample.grasp and not held_a or sample.open or sample.lb or sample.rb
                    or sample.view and not held_view or sample.y and not held_y
                    or (home_request is not None or self.operational_team) and sample.x and not held_x
                    or interrupt_only and sample.share)

    def poll_operator(self, *, interrupt_only=False):
        """Read requests while idle, outside the Collector's input loop."""
        if not self._closed and self.last_error is None:
            try:
                sample, _ = self._read(interrupt_only=interrupt_only)
                self._record_down = bool(sample.record)
            except (OSError, TypeError, ValueError) as exc:
                self._fail(exc)
        return self.take_operator_request()

    def poll_interruption(self, *, allow_home=False):
        """Consume paused inputs, with a fresh Home chord available at the Episode decision."""
        previous = self.last_sample
        request = self.poll_operator(interrupt_only=True)
        if request is OperatorRequest.DISARM:
            return request
        sample = self.last_sample
        if (allow_home and self.last_error is None and previous is not None and sample.view and sample.y
                and not sample.share and not (previous.view and previous.y)):
            return OperatorRequest.HOME
        return None

    @contextmanager
    def watch_home_stop(self):
        self.begin_auto_arm_wait()
        self._watching_home_stop = True
        try:
            yield
        finally:
            self._watching_home_stop = False

    def begin_auto_arm_wait(self):
        """Retain later Share presses across a synchronous stop, Home or save."""
        if isinstance(self.source, EvdevXbox):
            self.source.begin_stop_watch()

    def _fail(self, exc):
        if self.motion_permitted:
            self._request = OperatorRequest.DISARM
        elif self._request is not OperatorRequest.DISARM:
            self._request = None
        self.set_motion_permitted(False)
        self.last_error = str(exc) or type(exc).__name__

    def _read(self, *, interrupt_only=False):
        interrupt_only = interrupt_only or self._watching_home_stop
        evdev = self.operational_team and isinstance(self.source, EvdevXbox)
        sample = self.source.read(interrupt_only=interrupt_only) if evdev else self.source.read()
        if not isinstance(sample, XboxSample):
            raise TypeError("Expected an XboxSample")
        if not 0 <= self.clock() - sample.timestamp <= self.max_age:
            raise ValueError("Stale or invalid Xbox sample timestamp")
        axes = np.asarray(sample.axes, dtype=float)
        if (axes.shape != (7,) or not np.isfinite(axes).all() or np.any(np.abs(axes) > 1)
                or np.any(axes[2:4] < 0)):
            raise ValueError("Invalid Xbox axis values")
        buttons = (sample.record, sample.grasp, sample.open, sample.share,
                   sample.view, sample.y, sample.lb, sample.rb, sample.x)
        if not all(isinstance(button, (bool, np.bool_)) for button in buttons):
            raise ValueError("Invalid Xbox button values")
        self._handle_buttons(sample, interrupt_only=interrupt_only)
        if evdev and self.source.take_share_press():
            self._request = OperatorRequest.DISARM
            self.set_motion_permitted(False)
        self.last_sample_time = sample.timestamp
        return sample, axes

    def _handle_buttons(self, sample, *, interrupt_only=False):
        previous, self.last_sample = self.last_sample, sample
        if self.team_controller is not None:
            self.team_controller.observe_buttons(sample, self.motion_permitted and not interrupt_only)
        self._gripper_edges = (False, False)
        if interrupt_only:
            if sample.share and (previous is None or not previous.share):
                self._request = OperatorRequest.DISARM
                self.set_motion_permitted(False)
            return
        if previous is None:
            return
        if sample.share and not previous.share:
            if self.motion_permitted:
                self._request = OperatorRequest.DISARM
                self.set_motion_permitted(False)
            elif self._request is not OperatorRequest.DISARM:
                self._request = OperatorRequest.ARM
            return
        if sample.view:
            if (self.operational_team or not self.motion_permitted) and self._request is None:
                if self.enable_work_start and sample.grasp:
                    if not (previous.grasp or sample.x or sample.y or sample.open or sample.share
                            or sample.record or sample.lb or sample.rb):
                        self._request = OperatorRequest.WORK_START
                elif sample.y and not self.recording_active and not (previous.view and previous.y):
                    if self.operational_team:
                        self.begin_auto_arm_wait()
                    self._request = OperatorRequest.HOME
                elif (self.enable_p1 and sample.x and not sample.y
                      and not (previous.view and previous.x)):
                    self._request = OperatorRequest.P1
            if self.team_controller is not None:
                # QPTeleop.joy_callback processes bumper rising edges in this order.
                if sample.lb and not previous.lb:
                    self.speed_level = max(1, self.speed_level - 1)
                if sample.rb and not previous.rb:
                    self.speed_level = min(self.SPEED_LEVELS, self.speed_level + 1)
            elif sample.lb != sample.rb:
                lower = sample.lb and not (previous.view and previous.lb)
                higher = sample.rb and not (previous.view and previous.rb)
                self.speed_level = max(1, min(self.SPEED_LEVELS, self.speed_level + int(higher) - int(lower)))
        elif sample.grasp != sample.open:
            self._gripper_edges = (sample.grasp and not previous.grasp, sample.open and not previous.open)

    @staticmethod
    def _motion(axes):
        lx, ly, lt, rt, rx, dx, dy = axes
        xy = np.array([-ly, -lx])
        norm = float(np.linalg.norm(xy))
        if norm:
            xy *= _shape(min(norm, 1.0), 0.18) / norm
        translation = np.array([*xy, _shape(lt, 0.08) - _shape(rt, 0.08)])
        rotation = np.array([dx, dy, -np.sign(rx) * _shape(abs(rx), 0.18)])
        return translation, rotation

    def _output(self, control, *, button=False):
        return {"control": control, "button": button, "trigger": float(1 - self.gripper), "valid": True}

    def get_input(self, *, robot_pose):
        if not self._closed and self.last_error is None:
            try:
                return self._get_input(robot_pose)
            except (OSError, TypeError, ValueError, AssertionError) as exc:
                self._fail(exc)
        return self._invalid()

    @staticmethod
    def _invalid():
        return {"control": None, "button": False, "trigger": None, "valid": False}

    def _limit_tracking(self, pose, translation_step, rotation_step):
        limits = self.tracking_limit
        transform = self.transform
        frame = transform.R_RV
        if np.any(translation_step):
            error_mm = (transform.init_robot_end.pos - pose[:3]
                        + frame @ (self._offset[:3] * 1000 - transform.init_device.pos))
            step_mm = frame @ (translation_step * 1000)
            translation_step = _limit_tracking_step(
                translation_step, lambda fraction: np.linalg.norm(error_mm + fraction * step_mm),
                limits.position_start_mm, limits.position_full_mm)
        if np.any(rotation_step):
            # Express the measured orientation in the accumulated offset frame.
            measured = (frame.T @ rpy_matrix(np.deg2rad(pose[3:])) @ transform.init_robot_end.rot.T
                        @ frame @ transform.init_device.rot)

            def rotation_error(fraction):
                relative = measured.T @ rpy_matrix(self._offset[3:] + fraction * rotation_step)
                skew = (relative[2, 1] - relative[1, 2], relative[0, 2] - relative[2, 0],
                        relative[1, 0] - relative[0, 1])
                return np.rad2deg(np.arctan2(np.linalg.norm(skew), np.trace(relative) - 1.0))

            rotation_step = _limit_tracking_step(rotation_step, rotation_error,
                                                 limits.rotation_start_deg, limits.rotation_full_deg)
        return translation_step, rotation_step

    def _anchor_rotation(self, rpy_deg):
        # Keep the joystick's accumulated Euler chart when changing its robot reference.
        frame = self.transform.R_RV
        relative = frame @ self.transform.current_device.rot @ self.transform.init_device.rot.T @ frame.T
        self.transform.init_robot_end.rot = relative.T @ rpy_matrix(np.deg2rad(rpy_deg))

    def reject_motion(self, acked_pose, *, rotation_reference=None):
        """Discard an unsent increment and restore the preceding request or ACK."""
        pose = np.asarray(acked_pose, dtype=float)
        transform = self.transform
        self.last_acked_xyz = pose[:3].copy()
        self._translation_was_active = False
        self.translation_step_active = False
        if self.translation_reference == "measured_tcp":
            self.measured_translation_step_mm = 0.
        self._offset[:3] = transform.init_device.pos / 1000.
        transform.current_device.pos = transform.init_device.pos.copy()
        transform.init_robot_end.pos = self.last_acked_xyz.copy()

        # Keep the accumulated Euler chart and therefore the joystick axes after
        # undoing this one delta, including offsets beyond ±90°.
        if self._rotation_step is not None:
            self._offset[3:] -= self._rotation_step
            self._rotation_step = None
        transform.current_device.rot = rpy_matrix(self._offset[3:])
        self._anchor_rotation(pose[3:] if rotation_reference is None else rotation_reference)
        if self.rotation_rebased:
            self.rotation_requested = False

    def _get_input(self, robot_pose):
        if self._replay_start:
            # Reuse the validated start sample. Upstream does not check validity
            # again after reset, so there is no second device I/O on this tick.
            pose = self._start_pose
            self._start_pose = None
            self._replay_start = False
            self._active = True
            self._record_down = True
            self.transform.init_robot_end.pos = pose[:3]
            self.transform.init_robot_end.rot = rpy_matrix(np.deg2rad(pose[3:]))
            if self.team_controller is not None:
                print("ACT capture ready, waiting for the first Joint Relative MoveTeleJ ACK.", flush=True)
            return self._output(pose.tolist(), button=True)

        self._start_pose = None
        sample, axes = self._read()
        if not self.motion_permitted:
            if not sample.record:
                self._record_down = False
            else:
                self._record_down = True
            return self._invalid()
        pose = np.asarray(robot_pose, dtype=float)
        if pose.shape != (6,) or not np.isfinite(pose).all():
            raise ValueError("Expected a finite six-component robot TCP pose")
        action = self.recorder_action() if self.recorder_action is not None else None
        edge = ((sample.record and self._record_down is False)
                or action == ("stop" if self._active else "record"))
        edge = edge and not (sample.share or sample.view)
        self._record_down = bool(sample.record)
        if self.operational_team:
            # A recording-stop tick dispatches no motion or Mark7 command.
            # Keep the last applied binary command for the next episode.
            if self.gripper_input_edge and not (edge and self._active):
                self.gripper = int(self._gripper_edges[1])
            # The scheduler admits Menu against this frame's measured joints.
            # Xbox and the motion profile stay live regardless of recording.
            return self._output(pose.tolist(), button=edge)
        if self.team_controller is None or not self._active:
            translation, rotation = self._motion(axes)
            translating = bool(np.any(translation))
            turning = bool(np.any(rotation))
            self.motion_input_active = translating or turning
            if self.input_observer is not None:
                self.input_observer(sample, translation, rotation)
        if not self._active:
            wrist = self.team_controller is not None and (sample.x or sample.y)
            start = edge and not (np.any(translation) or np.any(rotation) or sample.grasp or sample.open or wrist)
            if start:
                self._start_pose = pose.copy()
            return self._output(pose.tolist(), button=start)
        if edge:
            self._active = False
            self.recording_finished = True
            return self._output(self.transform.apply(), button=True)

        if self.gripper_input_edge:
            self.gripper = int(self._gripper_edges[1])
        if self.team_controller is not None:
            # The Collector asks for a TCP-shaped buffer slot. The dispatcher
            # fills its Action from the actual relative wire command after ACK.
            return self._output(pose.tolist())
        self.rotation_rebased = turning and not self.rotation_requested and self.last_acked_rpy is not None
        self.rotation_requested = turning
        if self.rotation_rebased:
            # A new manual turn starts from the wrist attitude the QP actually sent.
            # Subsequent increments on the same gesture keep the tracking-error limit.
            self._anchor_rotation(self.last_acked_rpy)
        # Use SpaceMouse's gain curve with vector speed caps for combined axes.
        translation_step = _cap(translation * (1 + np.abs(translation))) * self.translation_speed * self.control_dt
        budget = self.rotation_speed * self.control_dt
        rotation_step = _bounded_rpy_step(_cap(rotation * (1 + np.abs(rotation))) * budget,
                                          self._offset[4], budget)
        measured = self.translation_reference == "measured_tcp"
        rebase = measured and (translating or self._translation_was_active)
        if rebase:
            self.transform.init_robot_end.pos = pose[:3]
        if self.tracking_limit is not None:
            translation_step, rotation_step = self._limit_tracking(pose, translation_step, rotation_step)
        if measured:
            step_mm = self.transform.R_RV @ (translation_step * 1000.)
            self.measured_translation_step_mm = float(np.linalg.norm(step_mm))
            self.translation_step_active = self.measured_translation_step_mm > 0.
            if rebase:
                xyz = pose[:3] + step_mm
                if self.last_acked_xyz is not None:
                    delta = xyz - self.last_acked_xyz
                    if np.linalg.norm(delta) > self.max_target_step_mm:
                        xyz = self.last_acked_xyz + _cap(delta, self.max_target_step_mm)
                        # A slew-limited rebase is not evidence of untracked stick input.
                        self.measured_translation_step_mm = 0.
                # On release latch the bounded position; discard the remainder.
                self.transform.init_robot_end.pos = xyz
            self._translation_was_active = translating
        else:
            self._offset[:3] += translation_step
        self._rotation_step = rotation_step
        self._offset[3:] += rotation_step
        self.transform.current_device.pos = self._offset[:3] * 1000
        self.transform.current_device.rot = rpy_matrix(self._offset[3:])
        return self._output(self.transform.apply())
