"""Measured-seed local IK for the Indy7 Task Absolute trial (no SDK calls)."""

from dataclasses import dataclass
from time import monotonic

import numpy as np


_OBSERVED_J4_STALL_DEG = 165.9056


@dataclass(frozen=True)
class IKTrial:
    slowdown_start_deg: float
    j4_upper_deg: float
    budget_ms: float

    def __post_init__(self):
        values = (self.slowdown_start_deg, self.j4_upper_deg, self.budget_ms)
        if (not all(type(v) in (int, float) and np.isfinite(v) for v in values)
                or not 0 < self.slowdown_start_deg < self.j4_upper_deg < _OBSERVED_J4_STALL_DEG
                or not 0 < self.budget_ms < 50):
            raise ValueError("Invalid J4 trial interval or IK deadline")


def _six(value):
    v = np.asarray(value, dtype=float)
    if v.shape != (6,) or not np.isfinite(v).all():
        raise ValueError("Expected six finite joint or pose components")
    return v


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


def _rotvec(r):
    skew = np.array([r[2, 1]-r[1, 2], r[0, 2]-r[2, 0], r[1, 0]-r[0, 1]]) / 2
    sine = np.linalg.norm(skew)
    angle = np.arctan2(sine, (np.trace(r)-1)/2)
    if angle > np.pi - 1e-5:
        raise ValueError("Ambiguous local rotation")
    return skew if sine < 1e-10 else skew * (angle/sine)


def _rotate(v):
    x, y, z = v
    k = np.array([[0., -z, y], [z, 0., -x], [-y, x, 0.]])
    t = np.linalg.norm(v)
    return np.eye(3) + np.sinc(t/np.pi)*k + .5*np.sinc(t/(2*np.pi))**2*(k@k)


def _pose_values(pos, rot):
    # At gimbal lock choose yaw=0; both Euler representations describe the same TCP rotation.
    h = np.hypot(rot[0, 0], rot[1, 0])
    if h < 1e-10:
        roll, yaw = np.arctan2(-rot[1, 2], rot[1, 1]), 0.
    else:
        roll, yaw = np.arctan2(rot[2, 1], rot[2, 2]), np.arctan2(rot[1, 0], rot[0, 0])
    return np.r_[pos*1000, np.rad2deg([roll, np.arctan2(-rot[2, 0], h), yaw])]


def _check_deadline(deadline):
    if monotonic() >= deadline:
        raise TimeoutError("IK precheck deadline exceeded")


class LocalIK:
    def __init__(self, mdh, safety, trial):
        if len(mdh) != 6 or any((v["index"], v["parent"], v["type"]) != (i, i-1, 0)
                                for i, v in enumerate(mdh)):
            raise ValueError("Expected six serial revolute MDH links")
        alpha, theta, a, d = (_six([v[k] for v in mdh]) for k in ("alpha", "theta0", "a", "d0"))
        self.theta = np.deg2rad(theta)
        self.rx = np.array([rpy_matrix((t, 0., 0.)) for t in np.deg2rad(alpha)])
        self.offset = np.array([r @ [x, 0., z] for r, x, z in zip(self.rx, a/1000, d/1000)])
        self.low = np.deg2rad(_six(safety["joint_lower_limits"]))
        self.high = np.deg2rad(_six(safety["joint_upper_limits"]))
        if np.any(self.low >= self.high):
            raise ValueError("Invalid controller joint limits")
        self.trial = trial

    def _fk(self, q):
        r, p = np.eye(3), np.zeros(3)
        axes, origins = [], []
        angles = self.theta + q
        for rx, offset, c, s in zip(self.rx, self.offset, np.cos(angles), np.sin(angles)):
            p = p + r @ offset
            r = r @ rx
            origins.append(p)
            axes.append(r[:, 2])
            r = r @ [[c, -s, 0.], [s, c, 0.], [0., 0., 1.]]
        jac = np.column_stack((np.cross(axes, p - origins), axes)).T
        return p, r, jac

    def _solve(self, q, p, r, sign, deadline):
        seed = q
        for _ in range(12):
            _check_deadline(deadline)
            current, orient, j = self._fk(q)
            if np.linalg.svd(j, compute_uv=False)[-1] < .002 or np.linalg.slogdet(j)[0] != sign:
                raise ValueError("Local IK near singularity or branch change")
            err = np.r_[p - current, _rotvec(r @ orient.T)]
            if max(abs(err)) < 1e-8:
                if max(abs(q - seed)) > np.deg2rad(10):
                    raise ValueError("Discontinuous local IK")
                return q
            dq = np.linalg.solve(j, err)
            if not np.isfinite(dq).all():
                raise ValueError("Nonfinite local IK step")
            q = q + dq / max(1., max(abs(dq))/.035)
        raise ValueError("Local IK failed to converge")

    def _walk(self, q, p, r, end, turn, sign, deadline):
        # Small Cartesian subdivisions on the caller's local joint branch.
        dp = end-p
        steps = max(1, int(np.ceil(np.linalg.norm(dp)/.0025)),
                    int(np.ceil(np.linalg.norm(turn)/np.deg2rad(.5))))
        if steps > 48:
            raise ValueError("Target outside local IK continuation range")
        for i in range(1, steps+1):
            f = i/steps
            q = self._solve(q, p + f*dp, _rotate(f*turn) @ r, sign, deadline)
            yield q

    def adjust(self, measured_q, measured_tcp, previous, requested, period):
        """Scale just this absolute-pose increment from the last ACK; failures withhold the send."""
        start = monotonic()
        deadline = start + self.trial.budget_ms / 1000

        if not np.isfinite(period) or not 0 < period <= .05:
            raise ValueError("Unexpected IK trial control period")
        measured_joints = np.deg2rad(_six(measured_q))
        if np.any(measured_joints < self.low) or np.any(measured_joints > self.high):
            raise ValueError("Measured joint outside controller limits")
        measured, base, requested_pose = map(_six, (measured_tcp, previous, requested))
        measured_pos, model_rotation, jac = self._fk(measured_joints)
        measured_r = rpy_matrix(np.deg2rad(measured[3:]))
        if (np.linalg.norm(measured_pos-measured[:3]/1000) > .00025
                or np.linalg.norm(_rotvec(measured_r @ model_rotation.T)) > np.deg2rad(.2)):
            raise ValueError("Measured TCP incompatible with controller MDH")
        sign = np.linalg.slogdet(jac)[0]

        def within(q, j4_ceiling):
            return (np.all(q >= self.low) and np.all(q <= self.high) and q[3] <= j4_ceiling+1e-10)

        # Anchor Cartesian differences to this readback. A neutral command must solve
        # back to measured q even with sub-millimetre FK/readback rounding at the cap.
        correction = measured_r.T @ model_rotation
        previous_pos = measured_pos + (base[:3] - measured[:3])/1000
        previous_rotation = rpy_matrix(np.deg2rad(base[3:])) @ correction
        requested_rotation = rpy_matrix(np.deg2rad(requested_pose[3:])) @ correction
        cap = np.deg2rad(self.trial.j4_upper_deg)
        measured_cap = max(cap, measured_joints[3])
        previous_turn = _rotvec(previous_rotation @ model_rotation.T)
        baseline_allowed = True
        for previous_joints in self._walk(measured_joints, measured_pos, model_rotation, previous_pos, previous_turn,
                                          sign, deadline):
            if not within(previous_joints, self.high[3]):
                raise ValueError("Previous ACK no longer has a valid local path")
            baseline_allowed &= within(previous_joints, measured_cap)
        onset = np.deg2rad(self.trial.slowdown_start_deg)
        # Limit only an increase in the predicted J4 of the ACK-to-command segment.
        gain = np.clip((cap - max(measured_joints[3], previous_joints[3]))/(cap-onset), 0., 1.)
        j4_ceiling = max(previous_joints[3], min(cap, max(previous_joints[3], onset) + np.deg2rad(45)*period*gain))
        dp, turn = (requested_pose[:3]-base[:3])/1000, _rotvec(requested_rotation @ previous_rotation.T)
        original_q = None
        limit_reason = None

        def candidate(f):
            nonlocal original_q, limit_reason
            for q in self._walk(previous_joints, previous_pos, previous_rotation, previous_pos + f*dp, f*turn, sign, deadline):
                if f == 1.:
                    original_q = q
                if not within(q, j4_ceiling):
                    if f == 1.:
                        hard = np.flatnonzero((q < self.low) | (q > self.high))
                        limit_reason = f"joint_{hard[0]+1}_limit" if hard.size else "j4_slowdown"
                    return None
            return q

        q = candidate(1.)
        fraction = 1.
        if q is None:
            lo, hi, q = 0., 1., previous_joints
            for _ in range(8):
                mid = (lo+hi)/2
                trial_q = candidate(mid)
                if trial_q is None:
                    hi = mid
                else:
                    lo, q = mid, trial_q
            fraction = lo
        if fraction == 1.:
            target = requested_pose
        elif fraction == 0.:
            target = base
        else:
            target = _pose_values(base[:3] / 1000 + fraction * dp,
                                  _rotate(fraction * turn) @ previous_rotation @ correction.T)
            if np.linalg.norm(turn) < 1e-12:
                target[3:] = base[3:]
        # The controller starts from the measured pose, which can lag the previous ACK.
        lag = np.linalg.norm(previous_pos - measured_pos) > 1e-7 or np.linalg.norm(previous_turn) > 1e-6
        if not baseline_allowed or (fraction > 0 and lag):
            end_r = rpy_matrix(np.deg2rad(target[3:])) @ correction
            end_p = measured_pos + (target[:3]-measured[:3])/1000
            for actual in self._walk(measured_joints, measured_pos, model_rotation, end_p,
                                     _rotvec(end_r @ model_rotation.T), sign, deadline):
                if not within(actual, measured_cap):
                    raise ValueError("Measured-to-target path violates joint limits")
            if max(abs(actual-q)) > 1e-5:
                raise ValueError("Inconsistent measured-seed IK branch")
        _check_deadline(deadline)
        return target.copy(), {"fraction": fraction, "limit": limit_reason, "requested_tcp_mm_deg": requested_pose.tolist(),
                               "checked_request_j4_deg": np.rad2deg(original_q[3]),
                               "predicted_joints_deg": np.rad2deg(q).tolist(),
                               "compute_ms": (monotonic()-start)*1000}
