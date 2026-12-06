"""Bounded, in-memory capture of Recorder commands and observations."""

from collections import deque
from dataclasses import asdict
from itertools import groupby
import json
from datetime import datetime, timezone
import os
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic

import numpy as np
from helper.math_utils import MathFunc


TARGET_CHANGE_MM = 1e-6
TARGET_CHANGE_DEG = 1e-5
MOTION_STEP_MM = 0.02
MOTION_STEP_DEG = 0.02


def trial_trace_path():
    work = Path(__file__).resolve().parents[2] / "tmp/act"
    work.mkdir(parents=True, exist_ok=True)
    return Path(mkdtemp(prefix="tracking-stall.", dir=work)) / "trace.json"


def host_clock_anchor():
    start = monotonic()
    utc = datetime.now(timezone.utc).isoformat()
    end = monotonic()
    try:
        boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        boot_id = None
    return {"utc": utc, "monotonic_before_s": start, "monotonic_after_s": end,
            "boot_id": boot_id, "pid": os.getpid()}


def _pose_delta(first, second):
    first, second = np.asarray(first, dtype=float), np.asarray(second, dtype=float)
    first_rot = MathFunc.euler_to_rotMat(*np.deg2rad(first[3:]))
    second_rot = MathFunc.euler_to_rotMat(*np.deg2rad(second[3:]))
    relative = first_rot.T @ second_rot
    # The skew norm and trace give 2*sin(angle) and 2*cos(angle).
    skew = (relative[2, 1] - relative[1, 2], relative[0, 2] - relative[2, 0],
            relative[1, 0] - relative[0, 1])
    angle = np.arctan2(np.linalg.norm(skew), np.trace(relative) - 1)
    return float(np.linalg.norm(second[:3] - first[:3])), float(np.rad2deg(angle))


class ReleaseTrace:
    def __init__(self, capacity=4096, *, profile=None):
        self._profile = profile
        self._clock_anchor = host_clock_anchor()
        self._frames = deque(maxlen=capacity)
        self._motion = deque(maxlen=capacity)
        self._teleop = deque(maxlen=256)
        self._teleop_count = 0
        self._home = deque(maxlen=capacity)
        self._attempts = deque(maxlen=64)
        self._frame_count = self._episode = 0
        self._observed_count = self._sent_count = self._acked_count = self._home_run = 0
        self._last_ack_at = None

    def begin_episode(self):
        self._episode += 1
        self._attempt_start = self._observed_count, self._sent_count, self._acked_count
        self._last_ack_at = None
        self._last_sample = None

    def finish_episode(self, *, frames, phase, error, stop_confirmed):
        observed, sent, acked = self._attempt_start
        self._attempts.append({
            "episode": self._episode, "observed_frames": self._observed_count - observed,
            "send_attempts": self._sent_count - sent, "accepted_moves": self._acked_count - acked,
            "buffered_frames_before_disposition": frames,
            "last_xbox_sample": None if self._last_sample is None else asdict(self._last_sample),
            "final_phase": phase, "error": error, "idle_stop_confirmed": stop_confirmed,
        })

    def observe_frame(self, started_at, observed_at, pose, joints, *, op_state=None, requested_at=None, qdes=None):
        self._observed_count += 1
        self._observation = started_at, requested_at, observed_at, pose, joints, op_state, qdes
        self._input = None, None, None, None

    def observe_input(self, sample, translation, rotation, *, motion_active=None):
        self._last_sample = sample
        self._input = sample, translation, rotation, motion_active

    def record_send(self, sent_at, received_at, target, reply, *, teleop=None,
                    requested_tcp=None, joint_target=None, solve_s=None, ik_hold_reason=None,
                    relative_target=None):
        self._frame_count += 1
        self._sent_count += 1
        if received_at is not None and str(reply.get("response", reply).get("code")) == "0":
            self._acked_count += 1
            self._last_ack_at = received_at
        joint = None
        if joint_target is not None:
            # In relative mode only the offset is rounded on the wire. The reconstructed
            # absolute joint angles used for FK retain the precision of the addition.
            joint = (None if requested_tcp is None else np.array(requested_tcp, copy=True),
                     np.array(joint_target, dtype=np.float32 if relative_target is None else float, copy=True),
                     None if solve_s is None else float(solve_s), ik_hold_reason,
                     None if relative_target is None else np.array(relative_target, dtype=np.float32, copy=True))
            target = np.array(target, copy=True)
        self._frames.append((self._episode, self._frame_count, self._observation, self._input,
                             sent_at, received_at, target, reply, teleop, joint, self._last_ack_at))

    def record_hold(self, target, *, joint_target=None, teleop=None):
        """A team control tick without an SDK call; target is None before the first ACK."""
        self._frame_count += 1
        joint = None if joint_target is None else (None, np.array(joint_target, copy=True), None, None, None)
        self._frames.append((self._episode, self._frame_count, self._observation, self._input,
                             None, None, None if target is None else np.array(target, copy=True),
                             None, teleop, joint, self._last_ack_at))

    def observe_motion(self, at, phase, status):
        self._motion.append({"observed_at_s": at, "phase": phase, **{
            key: status.get(key) for key in ("is_in_motion", "is_stopping", "motion_queue_size", "traj_state",
                                             "is_target_reached", "has_motion", "motion_id")
        }})

    def observe_teleop(self, at, phase, event, details):
        self._teleop_count += 1
        self._teleop.append({"at_s": at, "phase": phase, "event": event, **details})

    def begin_home(self, target, at, state):
        self._home_run += 1
        self._home_target = target
        self.observe_home(at, state)

    def observe_home(self, at, state):
        self._home.append((self._home_run, self._home_target, at, state.get("p"), state.get("op_state")))

    def _summarize_home(self):
        moves = []
        for run, samples in groupby(self._home, key=lambda sample: sample[0]):
            rows = []
            previous = None
            for _, target, at, pose, op_state in samples:
                tcp = np.asarray(pose, dtype=float)
                speed = None
                if tcp.shape == (6,) and np.isfinite(tcp).all():
                    xyz = tcp[:3]
                    if previous is not None and at > previous[0]:
                        speed = float(np.linalg.norm(xyz - previous[1]) / (at - previous[0]))
                    previous = at, xyz
                    tcp = tcp.tolist()
                else:
                    previous = None
                    tcp = None
                rows.append({"observed_at_s": at, "op_state": op_state, "tcp_mm_deg": tcp,
                             "tcp_sample_speed_mm_s": speed})
            moves.append({"move": run, "target": target, "samples": rows, "sampled_peak_tcp_mm_s": max(
                (row["tcp_sample_speed_mm_s"] for row in rows if row["tcp_sample_speed_mm_s"] is not None),
                default=None)})
        return moves

    def save(self, path):
        # Called after the guarded session and device have closed.
        frames = self._summarize_frames()
        report = {
            "clock": "host monotonic seconds; input timestamp is the evdev query start",
            "host_clock": self._clock_anchor,
            "end_host_clock": host_clock_anchor(),
            "scope": ("joint-relative recording ticks, including holds without a send; excludes Soft Stop"
                      if "joint_relative" in (self._profile or {}) or any("relative_target_joints_deg" in r for r in frames)
                      else "recording frames with a MoveTeleJ attempt; excludes Soft Stop"
                      if "joint_absolute" in (self._profile or {}) or any("target_joints_deg" in row for row in frames)
                      else "recording frames with a MoveTeleL attempt; excludes Soft Stop"),
            "profile": self._profile,
            "collection_attempts": list(self._attempts),
            "motion_reads": list(self._motion),
            "teleop_events": list(self._teleop),
            "dropped_teleop_events": self._teleop_count - len(self._teleop),
            "home_moves": self._summarize_home(),
            "raw_axis_order": ["LX", "LY", "LT", "RT", "RX", "hatX", "hatY"],
            "target_change_threshold_mm": TARGET_CHANGE_MM,
            "target_change_threshold_deg": TARGET_CHANGE_DEG,
            "motion_per_sample_threshold_mm": MOTION_STEP_MM,
            "motion_per_sample_threshold_deg": MOTION_STEP_DEG,
            "dropped_frames": self._frame_count - len(frames),
            "releases": _summarize_releases(frames),
            "frames": frames,
        }
        with path.open("x", encoding="utf-8") as output:
            json.dump(report, output, indent=2, allow_nan=False)
            output.write("\n")
        return report

    def _summarize_frames(self):
        frames = []
        for _, episode_frames in groupby(self._frames, key=lambda frame: frame[0]):
            previous = accepted = None
            last_change_at = fixed_at = last_reply_at = last_send_at = None
            for episode, number, observation, inputs, sent_at, received_at, target, reply, teleop, joint, last_ack in episode_frames:
                started_at, requested_at, observed_at, pose, joints, op_state, qdes = observation
                sample, translation, rotation, motion_active = inputs
                status = {} if reply is None else reply.get("response", reply)
                success = received_at is not None and str(status.get("code")) == "0"
                neutral = None if sample is None else bool(not (np.any(translation) or np.any(rotation)))
                if motion_active is not None:
                    # Team J6 jog can send a joint command with zero Cartesian input.
                    neutral = not motion_active
                changed = None
                step_mm = step_deg = None
                if previous is not None:
                    if previous["target_tcp_mm_deg"] is not None and target is not None:
                        goal_mm, goal_deg = _pose_delta(previous["target_tcp_mm_deg"], target)
                        changed = goal_mm > TARGET_CHANGE_MM or goal_deg > TARGET_CHANGE_DEG
                        if changed:
                            last_change_at = sent_at
                    step_mm, step_deg = _pose_delta(previous["measured_tcp_mm_deg"], pose)
                error_mm = error_deg = None
                if accepted is not None and accepted["response_at_s"] <= (
                        requested_at if requested_at is not None else observed_at):
                    error_mm, error_deg = _pose_delta(accepted["target_tcp_mm_deg"], pose)
                if success:
                    if accepted is None or any(delta > limit for delta, limit in zip(
                            _pose_delta(accepted["target_tcp_mm_deg"], target),
                            (TARGET_CHANGE_MM, TARGET_CHANGE_DEG))):
                        fixed_at = received_at
                row = {
                    "episode": episode, "frame": number,
                    "frame_at_s": started_at, "observation_requested_at_s": requested_at,
                    "observation_at_s": observed_at,
                    "xbox": None if sample is None else asdict(sample),
                    "translation_input": None if sample is None else translation.tolist(),
                    "rotation_input": None if sample is None else rotation.tolist(),
                    "neutral": neutral,
                    "target_tcp_mm_deg": None if target is None else target.tolist(), "measured_tcp_mm_deg": list(pose),
                    "measured_joints_deg": list(joints),
                    "op_state": op_state, "teleop_readback": teleop,
                    "sent_at_s": sent_at, "response_at_s": received_at,
                    "sdk_code": status.get("code"), "sdk_msg": status.get("msg"),
                    "frame_interval_s": None if previous is None else started_at - previous["frame_at_s"],
                    "send_interval_s": None if last_send_at is None or sent_at is None else sent_at - last_send_at,
                    "response_interval_s": (None if last_reply_at is None or received_at is None
                                            else received_at - last_reply_at),
                    "sdk_round_trip_s": None if received_at is None else received_at - sent_at,
                    "target_changed": changed, "last_target_change_at_s": last_change_at,
                    "accepted_target_fixed_at_s": fixed_at,
                    "position_error_mm": error_mm, "rotation_error_deg": error_deg,
                    "measured_step_mm": step_mm, "measured_step_deg": step_deg,
                }
                if joint is not None:
                    requested_tcp, joint_target, solve_s, hold_reason, relative_target = joint
                    row.update(requested_tcp_mm_deg=None if requested_tcp is None else requested_tcp.tolist(),
                               target_joints_deg=joint_target.tolist(),
                               controller_qdes_deg=list(qdes) if qdes is not None else None,
                               solve_s=solve_s, acked=success)
                    if relative_target is not None:
                        row["relative_target_joints_deg"] = relative_target.tolist()
                    if hold_reason is not None:
                        row["ik_hold_reason"] = hold_reason
                if sent_at is None:
                    row.update(acked=False, action_source_ack_at_s=last_ack)
                frames.append(row)
                previous = row
                if sent_at is not None:
                    last_send_at = sent_at
                if received_at is not None:
                    last_reply_at = received_at
                if success:
                    accepted = row
        return frames


def _summarize_releases(frames):
    releases = []
    previous_key, previous_frames = None, []
    for key, rows in groupby(frames, key=lambda frame: (frame["episode"], frame["neutral"])):
        episode, neutral = key
        rows = list(rows)
        if neutral and previous_key == (episode, False):
            first, last = rows[0], rows[-1]
            neutral_at = first["xbox"]["timestamp"]
            fixed_at = last["accepted_target_fixed_at_s"]
            fixed_duration, _ = _observed_motion(previous_frames + rows, fixed_at)
            neutral_duration, quiet_tail = _observed_motion(rows, neutral_at)
            releases.append({
                "episode": episode, "neutral_frame": first["frame"],
                "first_neutral_observed_at_s": neutral_at,
                "last_target_change_at_s": last["last_target_change_at_s"],
                "target_changed_after_neutral": any(row["target_changed"] for row in rows),
                "accepted_target_fixed_at_s": fixed_at,
                "position_error_at_release_mm": first["position_error_mm"],
                "rotation_error_at_release_deg": first["rotation_error_deg"],
                "observed_motion_after_target_fixed_s": fixed_duration,
                "observed_motion_after_neutral_s": neutral_duration,
                "quiet_tail_after_neutral_s": quiet_tail,
                "last_observation_at_s": last["observation_at_s"],
            })
        previous_key, previous_frames = key, rows
    return releases


def _observed_motion(frames, since):
    if since is None:
        return None, None
    sampled = [frame for frame in frames if frame["observation_at_s"] >= since
               and frame["measured_step_mm"] is not None]
    if not sampled:
        return None, None
    last_motion = max((frame["observation_at_s"] for frame in sampled
                       if frame["measured_step_mm"] > MOTION_STEP_MM
                       or frame["measured_step_deg"] > MOTION_STEP_DEG), default=since)
    return last_motion - since, sampled[-1]["observation_at_s"] - last_motion
