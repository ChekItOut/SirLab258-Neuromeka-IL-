"""Indy7 FK and continuous full-pose inverse kinematics for direct SDK joint commands."""

from itertools import combinations

import numpy as np


class NoContinuousIK(ValueError):
    """The requested TCP increment has no converged solution on this joint branch."""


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
        raise NoContinuousIK("Ambiguous local rotation")
    return skew if sine < 1e-10 else skew * (angle/sine)


def _rotate(v):
    x, y, z = v
    k = np.array([[0., -z, y], [z, 0., -x], [-y, x, 0.]])
    t = np.linalg.norm(v)
    return np.eye(3) + np.sinc(t/np.pi)*k + .5*np.sinc(t/(2*np.pi))**2*(k@k)


def _pose_values(pos, rot, reference_tcp=None):
    # At gimbal lock choose yaw=0; both Euler representations describe the same TCP rotation.
    h = np.hypot(rot[0, 0], rot[1, 0])
    if h < 1e-10:
        roll, yaw = np.arctan2(-rot[1, 2], rot[1, 1]), 0.
    else:
        roll, yaw = np.arctan2(rot[2, 1], rot[2, 2]), np.arctan2(rot[1, 0], rot[0, 0])
    angles = np.rad2deg([roll, np.arctan2(-rot[2, 0], h), yaw])
    if reference_tcp is not None:
        reference = _six(reference_tcp)[3:]
        if h < 1e-10:
            # At +90° roll-yaw is observable; at -90° roll+yaw is observable.
            sign = np.sign(angles[1])
            residual = (angles[0] - reference[0] + sign*reference[2] + 180.) % 360. - 180.
            angles[0] = reference[0] + residual / 2.
            angles[2] = reference[2] - sign * residual / 2.
        alternate = angles + [180., 180. - 2.*angles[1], 180.]
        choices = np.stack([angles, alternate])
        choices += 360. * np.round((reference - choices)/360.)
        angles = choices[np.argmin(np.linalg.norm(choices - reference, axis=1))]
    return np.r_[pos*1000, angles]


class Indy7Kinematics:
    """Active six-link controller MDH, metres/radians internally and SDK mm/degrees at the boundary."""

    def __init__(self, mdh, safety):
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

    def pose(self, joints_deg, reference_tcp=None):
        p, r, _ = self._fk(np.deg2rad(_six(joints_deg)))
        return _pose_values(p, r, reference_tcp)


class JointTeleop(Indy7Kinematics):
    """Follow absolute XYZ and SO(3) on the local inverse branch of an accepted joint pose."""

    def command(self, seed_q_deg, requested_tcp_mm_deg, *, step_error=None):
        """Return wire-precision joints and their TCP action on the current branch.

        A caller enforcing a TCP displacement budget supplies its existing step_error(pose)
        check. Prefer the nearest encoding and, if needed, try only float32 neighbours
        bracketing the same solved joint angles. No additional IK or SDK request is needed.
        """
        solution = self.solve(seed_q_deg, requested_tcp_mm_deg)
        wire = np.asarray(solution, dtype=np.float32)
        radians = np.deg2rad(wire.astype(float))
        # A decimal controller limit can lie between adjacent float32 joint angles.
        np.nextafter(wire, np.float32(np.inf), out=wire, where=radians < self.low)
        np.nextafter(wire, np.float32(-np.inf), out=wire, where=radians > self.high)
        q_wire = wire.astype(float)
        pose = self.pose(q_wire, reference_tcp=requested_tcp_mm_deg)
        error = step_error(pose) if step_error is not None else None
        if not error:
            return q_wire, pose
        next_dir = np.where(solution > q_wire, np.inf, -np.inf).astype(np.float32)
        adjacent = np.nextafter(wire, next_dir).astype(float)
        radians = np.deg2rad(adjacent)
        axes = np.flatnonzero((solution != q_wire) & (self.low <= radians) & (radians <= self.high))
        for size in range(1, len(axes) + 1):
            for axes_to_change in combinations(axes, size):
                candidate = q_wire.copy()
                indices = list(axes_to_change)
                candidate[indices] = adjacent[indices]
                pose = self.pose(candidate, reference_tcp=requested_tcp_mm_deg)
                if not step_error(pose):
                    return candidate, pose
        raise NoContinuousIK(f"No in-budget MoveTeleJ encoding. {error}")

    def _segment(self, q, position, rotation, branch):
        # A Newton correction solves one small Cartesian continuation segment.
        # Damping and step length apply to the numerical iteration, not the robot's speed.
        for _ in range(12):
            current, orient, jac = self._fk(q)
            error = np.r_[position - current, _rotvec(rotation @ orient.T)]
            if branch and np.linalg.slogdet(jac)[0] != branch:
                raise NoContinuousIK("Full TCP pose leaves the current local IK branch")
            if np.max(np.abs(error)) < 1e-9:
                return q
            u, singular, vh = np.linalg.svd(jac, full_matrices=False)
            inverse = singular / (singular**2 + 1e-8)
            delta = vh.T @ (inverse * (u.T @ error))
            scale = max(1., np.max(np.abs(delta)) / .035)
            # An intermediate Newton iterate can overshoot a reachable boundary
            # pose. Keep iterates in the box; return only if the full FK closes.
            q = np.clip(q + delta / scale, self.low, self.high)
        if np.any((q == self.low) | (q == self.high)):
            raise NoContinuousIK("Full TCP pose has no converged local IK solution inside controller joint limits")
        raise NoContinuousIK("Full TCP pose has no converged local IK solution")

    def solve(self, seed_q_deg, requested_tcp_mm_deg):
        """Return all six joints in SDK degrees, or fail without issuing a partial command.

        The caller seeds from the last ACK (first frame from measurement). There is
        no joint wrapping, seed search, preferred wrist angle or secondary pose.
        """
        seed = _six(seed_q_deg)
        target = _six(requested_tcp_mm_deg)
        q = np.deg2rad(seed)
        if np.any(q < self.low) or np.any(q > self.high):
            raise ValueError("Local IK seed outside controller joint limits")
        position, rotation, jac = self._fk(q)
        translation = target[:3] / 1000. - position
        turn = _rotvec(rpy_matrix(np.deg2rad(target[3:])) @ rotation.T)
        if max(np.max(np.abs(translation)), np.max(np.abs(turn))) < 1e-9:
            return seed.copy()
        steps = max(1, int(np.ceil(np.linalg.norm(translation) / .0025)),
                    int(np.ceil(np.linalg.norm(turn) / np.deg2rad(.5))))
        branch = np.linalg.slogdet(jac)[0] if np.linalg.matrix_rank(jac) == 6 else 0.
        for step in range(1, steps + 1):
            fraction = step / steps
            q = self._segment(q, position + fraction * translation,
                              _rotate(fraction * turn) @ rotation, branch)
            if not branch:
                # A singular initial pose has no branch sign. Use the first
                # regular point on the explicit requested path once one exists.
                _, _, jac = self._fk(q)
                if np.linalg.matrix_rank(jac) == 6:
                    branch = np.linalg.slogdet(jac)[0]
        return np.rad2deg(q)
