"""Offline metrics for one ACT experiment. See docs/act/experiment-metrics.md."""

import math

import numpy as np


def _rms(values):
    return float(np.sqrt(np.mean(np.square(values)))) if values.size else None


def _duration_ms(out, key, start, end):
    good = np.isfinite(start) & np.isfinite(end) & (end >= start)
    values = (end[good] - start[good]) * 1000
    out[f"{key}_n"] = len(values)
    out[f"{key}_mean_ms"] = float(values.mean()) if values.size else None
    quantiles = np.percentile(values, [50, 95, 99, 100]) if values.size else [None] * 4
    for suffix, value in zip(("p50", "p95", "p99", "max"), quantiles):
        out[f"{key}_{suffix}_ms"] = float(value) if value is not None else None
    return values


def _rotations(rpy_deg):
    """Rz(yaw) @ Ry(pitch) @ Rx(roll), following the deployment adapter."""
    x, y, z = np.deg2rad(rpy_deg).T
    cx, cy, cz = np.cos([x, y, z])
    sx, sy, sz = np.sin([x, y, z])
    return np.stack([
        cy*cz, cz*sy*sx - sz*cx, cz*sy*cx + sz*sx,
        cy*sz, sz*sy*sx + cz*cx, sz*sy*cx - cz*sx,
        -sy, cy*sx, cy*cx,
    ], axis=1).reshape(-1, 3, 3)


def _angle_deg(a, b):
    chord = np.linalg.norm(a - b, axis=(-2, -1))
    return np.rad2deg(2 * np.arcsin(np.minimum(1., chord / np.sqrt(8.))))


def _segments(links):
    """Half-open row ranges containing at least one contiguous valid edge."""
    edges = np.diff(np.r_[False, links, False].astype(np.int8))
    for start, end in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)):
        yield slice(start, end + 1)


def _derivatives(out, times, velocity, links):
    # Filter timestamps with the same kernel so linear ramps survive sample jitter.
    def smooth(a):
        return (a[:-2] + 2 * a[1:-1] + a[2:]) / 4

    acceleration, jerk = [], []
    finite = np.isfinite(velocity).all(axis=1)
    for part in _segments(links & finite[:-1] & finite[1:]):
        t = times[part] - times[part.start]
        if len(t) < 4:
            continue
        delta = np.diff(smooth(t))
        acc = np.diff(smooth(velocity[part]), axis=0) / delta[:, None]
        acceleration.extend(np.linalg.norm(acc, axis=1))
        if len(delta) > 1:
            mid_delta = (delta[:-1] + delta[1:]) / 2
            jerk.extend(np.linalg.norm(np.diff(acc, axis=0) / mid_delta[:, None], axis=1))
    out["accel_n"] = len(acceleration)
    out["accel_rms_mm_s2"] = _rms(np.asarray(acceleration))
    out["accel_max_mm_s2"] = float(max(acceleration)) if acceleration else None
    out["jerk_n"] = len(jerk)
    out["jerk_rms_mm_s3"] = _rms(np.asarray(jerk))


def _motion_proxies(out, times, xyz, rotation, links):
    # Axis reversals match the non-overlapping five-tick steps in the ACT audit.
    reversals = np.zeros(3, dtype=int)
    reversal_steps = 0
    stationary = evaluated = 0.
    for part in _segments(links):
        points = xyz[part]
        steps = np.diff(points[::5], axis=0)
        if len(steps) >= 2:
            reversal_steps += len(steps)
            for axis, offsets in enumerate(steps.T):
                directions = np.sign(offsets[np.abs(offsets) > 1.])
                reversals[axis] += np.count_nonzero(np.diff(directions))

        # Non-overlapping windows share one endpoint, never an interval.
        t, rot = times[part], rotation[part]
        start = 0
        while start < len(t):
            end = int(np.searchsorted(t, t[start] + 1.5))
            if end >= len(t):
                break
            duration = t[end] - t[start]
            evaluated += duration
            window = slice(start, end + 1)
            if (np.linalg.norm(np.ptp(points[window], axis=0)) <= 5.
                    and _angle_deg(rot[start], rot[window]).max() <= 2.):
                stationary += duration
            start = end
    out["reversal_steps"] = reversal_steps
    for axis, count in zip("xyz", reversals):
        out[f"{axis}_reversals"] = int(count) if reversal_steps else None
    out["stationary_evaluable_s"] = float(evaluated)
    out["stationary_s"] = float(stationary) if evaluated else None


def _gripper(out, start, commands, sent):
    valid = np.isfinite(sent) & np.isin(commands, (0, 1))
    writes = commands[valid]
    out["gripper_sends"] = len(writes)
    out["gripper_transitions"] = int(np.count_nonzero(np.diff(writes))) if writes.size else None
    close = opened = np.nan
    for command, stamp in zip(writes, sent[valid]):
        if command == 0 and np.isnan(close):
            close = stamp
        if command == 1 and not np.isnan(close):
            opened = stamp
            break
    out["first_grasp_s"] = float(close - start) if close >= start else None
    out["first_release_s"] = float(opened - start) if opened >= close >= start else None
    out["hold_s"] = float(opened - close) if opened >= close else None


def compute_metrics(arrays: dict[str, np.ndarray], dt: float) -> dict[str, float | int | None]:
    """Summarize policy rows only. No controller imports, file I/O or hardware access."""
    if not math.isfinite(dt) or dt <= 0:
        raise ValueError("Expected a positive finite nominal control period in seconds")
    phase = np.asarray(arrays["phase"])
    if phase.ndim != 1:
        raise ValueError("Expected a one-dimensional phase array")
    rows = np.flatnonzero(phase == 0)
    adjacent = np.diff(rows) == 1
    n = len(rows)

    def read(name, width=None):
        tail = () if width is None else (width,)
        if name not in arrays:
            return np.full((n,) + tail, np.nan)
        a = np.asarray(arrays[name])
        if a.shape != (len(phase),) + tail:
            raise ValueError(f"Inconsistent array shape for {name}")
        values = a[rows].astype(np.float64, copy=False)
        values[~np.isfinite(values)] = np.nan
        return values

    out = {"policy_rows": n, "task_s": None}
    request, t = read("observation_requested_host_s"), read("observation_host_s")
    end = read("processing_end_s")
    start = request[0] if n else np.nan
    completed = end[np.isfinite(end)]
    out["control_s"] = float(completed[-1] - start) if completed.size and completed[-1] >= start else None
    _gripper(out, start, read("gripper_command"), read("gripper_sent_s"))

    begin, finish = read("policy_started_host_s"), read("policy_finished_host_s")
    _duration_ms(out, "policy", begin, finish)
    out["policy_first_ms"] = float((finish[0] - begin[0]) * 1000) if n and finish[0] >= begin[0] else None
    compute = _duration_ms(out, "processing", request, end)
    # Allow sub-ns rounding of monotonic timestamp subtraction at the deadline.
    late = int(np.count_nonzero(compute > dt * 1000 + 1e-6))
    out["overruns"] = late
    out["overrun_rate"] = late / len(compute) if compute.size else None
    sent, reply = read("sdk_sent_host_s"), read("sdk_reply_host_s")
    _duration_ms(out, "sdk", sent, reply)
    for key, stamps, freq in (("send_interval", sent, "hz"), ("observation_interval", t, "observed_hz")):
        valid = adjacent & (np.diff(stamps) > 0)
        intervals = _duration_ms(out, key, stamps[:-1][valid], stamps[1:][valid])
        out[freq] = float(1000 / intervals.mean()) if intervals.size else None

    received, numbers = read("camera_received_s", 2), read("camera_frame_number", 2)
    for i, camera in enumerate(("cam1", "cam2")):
        _duration_ms(out, camera + "_age", received[:, i], begin)
        seq = numbers[:, i]
        valid = adjacent & (seq[:-1] >= 0) & (seq[1:] >= 0)
        out[camera + "_repeat_n"] = int(valid.sum())
        out[camera + "_repeat_rate"] = float((np.diff(seq)[valid] == 0).mean()) if valid.any() else None

    delta = np.diff(t)
    steps = adjacent & np.isfinite(delta) & (delta > 0)
    short = steps & (delta <= 3 * dt + 1e-9)
    pose = read("observed_tcp_mm_deg", 6)
    xyz, rot = pose[:, :3], _rotations(pose[:, 3:])
    known = np.isfinite(pose).all(axis=1)
    pairs = steps & known[:-1] & known[1:]
    angles = _angle_deg(rot[:-1], rot[1:])
    out["path_steps"] = int(pairs.sum())
    out["distance_mm"] = float(np.linalg.norm(np.diff(xyz, axis=0)[pairs], axis=1).sum()) if pairs.any() else None
    out["rotation_deg"] = float(angles[pairs].sum()) if pairs.any() else None
    moving = pairs & short
    out["angular_speed_rms_deg_s"] = _rms(angles[moving] / delta[moving])
    _motion_proxies(out, t, xyz, rot, moving)

    velocity = read("observed_tcp_velocity_mm_deg_s", 6)[:, :3]
    speed = np.linalg.norm(velocity[np.isfinite(velocity).all(axis=1)], axis=1)
    out["speed_n"] = len(speed)
    out["speed_rms_mm_s"] = _rms(speed)
    out["speed_max_mm_s"] = float(speed.max()) if speed.size else None
    _derivatives(out, t, velocity, short)
    q, qdot = read("observed_q_deg", 6), read("observed_qdot_deg_s", 6)
    valid = np.isfinite(q).all(axis=1)
    joint_steps = steps & valid[:-1] & valid[1:]
    travel = np.abs(np.diff(q, axis=0)[joint_steps]).sum(axis=0)
    out["joint_steps"] = int(joint_steps.sum())
    out["joint_travel_deg"] = float(travel.sum()) if joint_steps.any() else None
    for i, value in enumerate(travel, 1):
        out[f"j{i}_travel_deg"] = float(value) if joint_steps.any() else None
    out["joint_speed_rms_deg_s"] = _rms(np.linalg.norm(qdot[np.isfinite(qdot).all(axis=1)], axis=1))

    # Pair each ACK with the *next* observation, never its own pre-command state.
    target = read("sdk_target_tcp_mm_deg", 6)[:-1]
    ack = read("sdk_acknowledged")[:-1] == 1
    valid = (short & ack & known[1:] & np.isfinite(target).all(axis=1)
             & (t[:-1] <= sent[:-1]) & (sent[:-1] <= reply[:-1])
             & (reply[:-1] <= request[1:]) & (request[1:] <= t[1:]))
    out["tracking_n"] = int(valid.sum())
    out["tracking_rmse_mm"] = _rms(np.linalg.norm(target[valid, :3] - xyz[1:][valid], axis=1))
    out["tracking_rmse_deg"] = _rms(_angle_deg(_rotations(target[valid, 3:]), rot[1:][valid]))
    return out
