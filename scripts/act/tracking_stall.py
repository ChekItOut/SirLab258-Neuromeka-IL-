"""Pair an acknowledged Task Absolute command with the next Collector observation."""

from collections import deque
from dataclasses import asdict, dataclass

import numpy as np

from .xbox import rpy_matrix


def _angle_deg(first, second):
    # Frobenius chord distance on SO(3), also for a batch of rotation matrices.
    chord = np.linalg.norm(first - second, axis=(-2, -1))
    return np.rad2deg(2 * np.arcsin(np.minimum(1., chord / np.sqrt(8.))))


@dataclass(frozen=True)
class _Criteria:
    window_s: float = 1.5
    max_gap_periods: int = 3
    step_mm: float = .25
    step_deg: float = .1
    min_changes: int = 4
    min_change_span_s: float = .4
    max_tcp_span_mm: float = .3
    max_tcp_angle_deg: float = .1
    max_joint_span_deg: float = .05
    min_excursion_mm: float = 4.
    min_excursion_deg: float = 1.
    min_error_mm: float = 5.
    min_error_deg: float = 2.


_CRITERIA = _Criteria()


@dataclass(frozen=True)
class _Command:
    goal: np.ndarray
    rotation: np.ndarray
    observed_at: float
    sent_at: float
    ack_at: float
    active_change: bool
    measured_step_mm: float | None


@dataclass(frozen=True)
class _Sample:
    command: _Command
    observed_at: float
    pose: np.ndarray
    rotation: np.ndarray
    joints: np.ndarray


class TrackingStallDetector:
    """One recording episode. All times are from the same host monotonic clock."""

    def __init__(self, control_dt):
        self.max_gap_s = _CRITERIA.max_gap_periods * control_dt
        self.samples = deque(maxlen=int(np.ceil(_CRITERIA.window_s / control_dt)) + 3)
        self._observed_at = None
        self._previous_goal = None
        self._pending = None

    def acknowledge(self, goal, *, active, sent_at, ack_at, measured_step_mm=None):
        goal = np.array(goal, dtype=float)
        rotation = rpy_matrix(np.deg2rad(goal[3:]))
        changed = False
        if active and self._previous_goal is not None:
            prev_xyz, prev_rotation = self._previous_goal
            changed = (np.linalg.norm(goal[:3] - prev_xyz) >= _CRITERIA.step_mm
                       or _angle_deg(rotation, prev_rotation) >= _CRITERIA.step_deg)
        self._previous_goal = goal[:3], rotation
        if self._observed_at is not None:
            self._pending = _Command(goal, rotation, self._observed_at, sent_at, ack_at, changed,
                                     measured_step_mm)

    def observe(self, pose, joints, *, requested_at, observed_at, in_teleop):
        command, self._pending = self._pending, None
        pose, joints = np.asarray(pose, dtype=float), np.asarray(joints, dtype=float)
        if (not in_teleop or pose.shape != (6,) or joints.shape != (6,)
                or not np.isfinite(pose).all() or not np.isfinite(joints).all()):
            self.samples.clear()
            self._observed_at = self._previous_goal = None
            return None
        self._observed_at = observed_at
        if (command is None or not command.observed_at <= command.sent_at <= command.ack_at <= requested_at <= observed_at
                or not 0 < observed_at - command.observed_at <= self.max_gap_s):
            self.samples.clear()
            self._previous_goal = None
            return None
        sample = _Sample(command, observed_at, pose, rpy_matrix(np.deg2rad(pose[3:])), joints)
        self.samples.append(sample)
        # Keep the observation immediately at or before the left edge.
        cutoff = observed_at - _CRITERIA.window_s
        while len(self.samples) > 1 and self.samples[1].observed_at <= cutoff:
            self.samples.popleft()
        measured_demand = (command.measured_step_mm or 0.) > _CRITERIA.max_tcp_span_mm
        if (command.active_change or measured_demand) and self.samples[0].observed_at <= cutoff:
            return self._evaluate(requested_at)
        return None

    def _evaluate(self, requested_at):
        changes = [s.command.observed_at for s in self.samples if s.command.active_change]
        change_span = changes[-1] - changes[0] if changes else 0.
        changing = (self.samples[-1].command.active_change and len(changes) >= _CRITERIA.min_changes
                    and change_span >= _CRITERIA.min_change_span_s)
        # An anchored goal can stay constant against a stationary arm. Require
        # effective translation demand above the stationary band on EVERY ACK.
        min_step = None
        if self.samples[-1].command.measured_step_mm is not None:
            min_step = min(s.command.measured_step_mm for s in self.samples)
        sustained = min_step is not None and min_step > _CRITERIA.max_tcp_span_mm
        if not (changing or sustained):
            return None
        poses = np.array([s.pose[:3] for s in self.samples])
        rotations = np.array([s.rotation for s in self.samples])
        tcp_span = np.linalg.norm(np.ptp(poses, axis=0))
        joint_spans = np.ptp([s.joints for s in self.samples], axis=0)
        angle_span = _angle_deg(rotations[0], rotations).max()
        if (tcp_span > _CRITERIA.max_tcp_span_mm or joint_spans.max() > _CRITERIA.max_joint_span_deg
                or angle_span > _CRITERIA.max_tcp_angle_deg):
            return None
        goals = np.array([s.command.goal[:3] for s in self.samples])
        goal_rotations = np.array([s.command.rotation for s in self.samples])
        travel_mm = np.linalg.norm(goals - goals[0], axis=1).max()
        travel_deg = _angle_deg(goal_rotations[0], goal_rotations).max()
        error_mm = np.linalg.norm(goals - poses, axis=1).min()
        error_deg = _angle_deg(goal_rotations, rotations).min()
        if min_step is None:
            translation = changing and travel_mm >= _CRITERIA.min_excursion_mm and error_mm >= _CRITERIA.min_error_mm
        else:
            translation = sustained and error_mm > _CRITERIA.max_tcp_span_mm
        rotation = changing and travel_deg >= _CRITERIA.min_excursion_deg and error_deg >= _CRITERIA.min_error_deg
        if not (translation or rotation):
            return None
        last = self.samples[-1]
        return {
            "criteria": asdict(_CRITERIA),
            "translation": bool(translation), "rotation": bool(rotation),
            "window_start_s": self.samples[0].observed_at, "window_end_s": last.observed_at,
            "samples": len(self.samples), "active_changes": len(changes),
            "active_change_span_s": change_span, "allowed_gap_s": self.max_gap_s,
            **({"min_measured_translation_step_mm": min_step} if min_step is not None else {}),
            "target_excursion_mm": travel_mm, "target_excursion_deg": travel_deg,
            "min_tracking_error_mm": error_mm, "min_tracking_error_deg": error_deg,
            "measured_span_mm": tcp_span, "measured_angle_from_start_deg": angle_span,
            "joint_spans_deg": joint_spans.tolist(), "measured_joints_deg": last.joints.tolist(),
            "last_acked_target_mm_deg": last.command.goal.tolist(), "measured_tcp_mm_deg": last.pose.tolist(),
            "sent_at_s": last.command.sent_at, "ack_at_s": last.command.ack_at,
            "observation_requested_at_s": requested_at,
        }
