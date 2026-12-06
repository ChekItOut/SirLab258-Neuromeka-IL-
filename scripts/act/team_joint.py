"""Recorder entry to sirlab258's QPTeleop.control_loop and its original NumPy kernels."""

import math
from pathlib import Path

import numpy as np
import yaml

from .team_qp.input_profile import MotionProfile
from .team_qp.qp_core import JOINT_MAX_DEG, JOINT_MIN_DEG, qp_step


PARAMETERS = Path(__file__).with_name("team_qp") / "indy7.yaml"
FIELD_APPROVAL_PENDING = "Team Joint Relative hardware deployment awaits the operator's TCP-limit, stop and first-ACK decisions"


def _joy_axis(fraction):
    """Linux evdev fraction → SDL signed 16-bit axis → ROS joy 3.3.0 float32."""
    # SDL's Linux backend uses float32 while rounding to its signed ADC range.
    scaled = np.float32(fraction) * np.float32(65535.) - np.float32(32768.)
    raw = max(-32767, math.floor(scaled + np.float32(.5)))
    deadzone = 0.05 * 32767.0  # joy_node default in the team's parameterless joy launch
    scale = float(np.float32(-1.0 / 0.95 / 32767.0))
    value = math.copysign(max(abs(raw) - deadzone, 0.0), raw) * scale
    return float(np.float32(value))


class TeamJointTeleop:
    def __init__(self):
        self.parameters = p = yaml.safe_load(PARAMETERS.read_text())["qp_teleop"]["ros__parameters"]
        self.motion_profile = MotionProfile(
            p["control_hz"], p["max_linear_step_mm"], p["angular_speed_rad_s"],
            p["stick_deadzone"], p["stick_exponent"], p["trigger_deadzone"], p["trigger_exponent"],
            p["cartesian_accel_mm_s2"], p["yaw_accel_rad_s2"],
        )
        self.joint6_wait_release = False
        self.hat = [0., 0.]
        self.origin_joint = None
        self.relative_joint = np.zeros(6)
        self.translation = np.zeros(3)
        self.rotation = np.zeros(3)

    def reset(self, origin_q):
        """The first fresh joint observation after a successful Joint Relative ARM."""
        self.origin_joint = np.asarray(origin_q, dtype=float).copy()
        self.relative_joint.fill(0.)
        self.motion_profile.reset()
        self.translation.fill(0.)
        self.rotation.fill(0.)

    def observe_buttons(self, sample, armed):
        # Same held-chord interlock as the team's joy_callback, including across ARM.
        if not (sample.x or sample.y):
            self.joint6_wait_release = False
        elif sample.view or sample.share or not armed:
            self.joint6_wait_release = True

        # ROS joy_node 3.3.0 updates asserted hat directions and clears both axes
        # on a centered event. Left/up are positive in its Joy message.
        dx, dy = sample.axes[5:7]
        if not (dx or dy):
            self.hat[:] = (0., 0.)
        else:
            if dx:
                self.hat[0] = -dx
            if dy:
                self.hat[1] = -dy

    def joy_axes(self, sample):
        lx, ly, lt, rt, rx, _, _ = sample.axes
        # The right stick vertical axis is unused by MotionProfile.update.
        return (_joy_axis((lx + 1.) / 2.), _joy_axis((ly + 1.) / 2.), _joy_axis(lt),
                _joy_axis((rx + 1.) / 2.), 0., _joy_axis(rt), *self.hat)

    def prepare(self, sample, step_mm):
        """Compute the original cumulative relative command, or None for a skipped tick."""
        p = self.parameters
        self.translation, self.rotation = self.motion_profile.update(self.joy_axes(sample), step_mm)
        joint6_jog_deg = None
        x, y = sample.x, sample.y
        if (x or y) and not self.joint6_wait_release:
            self.motion_profile.reset()
            if x == y:
                return None
            angular_step = self.motion_profile.angular_step_rad(step_mm)
            joint6_jog_deg = math.degrees(angular_step) * (1 if y else -1)
        elif np.linalg.norm(self.translation) < 1e-6 and np.linalg.norm(self.rotation) < 1e-6:
            return None

        step = qp_step(
            self.origin_joint + self.relative_joint, self.translation, rotation_rad=self.rotation,
            control_hz=p["control_hz"], soft_margin_deg=p["soft_margin_deg"],
            max_joint_speed_deg_s=p["joint_speed_deg_s"], orientation_weight=p["orientation_weight"],
            centering_weight=p["centering_weight"], damping=p["damping"], joint6_jog_deg=joint6_jog_deg,
        )
        candidate_relative = self.relative_joint + step
        candidate_joint = self.origin_joint + candidate_relative
        # The team's existing final joint and step checks precede its SDK call.
        if not np.isfinite(candidate_joint).all():
            raise ValueError("nonfinite joint target")
        if np.any(candidate_joint < JOINT_MIN_DEG):
            raise ValueError("joint minimum guard")
        if np.any(candidate_joint > JOINT_MAX_DEG):
            raise ValueError("joint maximum guard")
        if np.max(np.abs(step)) > p["joint_speed_deg_s"] / p["control_hz"] + 1e-6:
            raise ValueError("joint step guard")
        if joint6_jog_deg is not None and step[5] == 0.0:
            return None
        return candidate_relative

    def accept(self, candidate_relative):
        self.relative_joint = candidate_relative
