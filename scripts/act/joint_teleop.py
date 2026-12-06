"""Indy7 FK and local Cartesian controllers for direct SDK joint commands."""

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

    def _wire_joints(self, solution):
        wire = np.asarray(solution, dtype=np.float32)
        radians = np.deg2rad(wire.astype(float))
        # A decimal controller limit can lie between adjacent float32 joint angles.
        np.nextafter(wire, np.float32(np.inf), out=wire, where=radians < self.low)
        np.nextafter(wire, np.float32(-np.inf), out=wire, where=radians > self.high)
        return wire

    def _seed_radians(self, seed_deg):
        q = np.deg2rad(seed_deg)
        if np.any(q < self.low) or np.any(q > self.high):
            raise ValueError("Local IK seed outside controller joint limits")
        return q


class JointTeleop(Indy7Kinematics):
    """Follow absolute XYZ and SO(3) on the local inverse branch of an accepted joint pose."""

    def command(self, seed_q_deg, requested_tcp_mm_deg, *, step_error=None):
        """Return wire-precision joints and their TCP action on the current branch.

        A caller enforcing a TCP displacement budget supplies its existing step_error(pose)
        check. Prefer the nearest encoding and, if needed, try only float32 neighbours
        bracketing the same solved joint angles. No additional IK or SDK request is needed.
        """
        solution = self.solve(seed_q_deg, requested_tcp_mm_deg)
        wire = self._wire_joints(solution)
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
        q = self._seed_radians(seed)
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


def _box_quadratic(hessian, rhs, lower, upper):
    """Minimise 0.5*x'H*x - rhs'x in a box for the six-joint positive-definite QP."""
    x = np.linalg.solve(hessian, rhs)
    if np.all((lower <= x) & (x <= upper)):
        return x
    x = np.clip(x, lower, upper)
    active = (x == upper).astype(int) - (x == lower).astype(int)
    tolerance = 64 * np.finfo(float).eps * (1 + np.linalg.norm(rhs))
    # Feasible active-set Newton method. A bound is released if its multiplier
    # has the wrong sign. There are at most 3**6 distinct free/lower/upper sets.
    for _ in range(3 ** len(x)):
        free = active == 0
        trial = x.copy()
        if np.any(free):
            trial[free] += np.linalg.solve(hessian[np.ix_(free, free)], (rhs - hessian @ x)[free])
        crossing = np.flatnonzero(free & ((trial < lower) | (trial > upper)))
        if crossing.size:
            step = trial - x
            boundary = np.where(step[crossing] > 0, upper[crossing], lower[crossing])
            fractions = (boundary - x[crossing]) / step[crossing]
            hit = np.argmin(fractions)
            index = crossing[hit]
            x = np.clip(x + fractions[hit] * step, lower, upper)
            x[index] = boundary[hit]
            active[index] = 1 if step[index] > 0 else -1
            continue
        x = trial
        violation = active * (hessian @ x - rhs)
        index = np.argmax(violation)
        if violation[index] <= tolerance:
            return x
        active[index] = 0
    raise NoContinuousIK("Joint increment QP did not converge")


class IncrementalJointQP(Indy7Kinematics):
    """One measured-state joint step towards an absolute Cartesian action."""

    # Rotation and joint-motion weights in metres/radian. A rotation about
    # base Z preserves inclination; base X/Y error is weighted more strongly.
    # All three compare with the user's requested attitude, including any tilt.
    tilt_weight = .36
    yaw_weight = .25
    joint_weight = .008
    range_weight = 16.

    def __init__(self, mdh, safety, *, max_translation_mm, max_rotation_deg):
        super().__init__(mdh, safety)
        self.max_translation = max_translation_mm / 1000.
        self.max_rotation = np.deg2rad(max_rotation_deg)
        self.midpoint = (self.high + self.low) / 2
        self.half_range = (self.high - self.low) / 2

    def command(self, seed_q_deg, requested_tcp_mm_deg, *, measured_q_deg,
                measured_tcp_mm_deg, step_error=None):
        """Return float32-wire joint positions and FK. The seed is the last ACK.

        The feedback error uses the controller's observed TCP and the Jacobian
        uses its measured joints. The optimum is a displacement from that sample:
        a frozen observation and unchanged request cannot integrate joint motion.
        """
        seed = _six(seed_q_deg)
        target = _six(requested_tcp_mm_deg)
        observed = _six(measured_tcp_mm_deg)
        q = np.deg2rad(_six(measured_q_deg))
        goal_rotation = rpy_matrix(np.deg2rad(target[3:]))
        ack_position, ack_rotation, ack_jac = self._fk(self._seed_radians(seed))
        position = target[:3] / 1000.
        # A held ACK is already the servo setpoint. This also preserves the
        # initial neutral hold across SDK/MDH coordinate rounding differences.
        if (np.max(np.abs(position - ack_position)) < 1e-9
                and np.max(np.abs(ack_rotation - goal_rotation)) < 1e-9):
            candidate = seed
        else:
            jac = ack_jac if np.array_equal(seed, measured_q_deg) else self._fk(q)[2]
            error = np.r_[position - observed[:3] / 1000.,
                          _rotvec(goal_rotation @ rpy_matrix(np.deg2rad(observed[3:])).T)]
            # Advance only one existing TCP-rate period towards the absolute
            # reference. A single scale retains the balance of translation and
            # orientation when a persistent orientation error needs restoring.
            error /= max(1., np.linalg.norm(error[:3]) / self.max_translation,
                         np.linalg.norm(error[3:]) / self.max_rotation)
            weights = np.array([1., 1., 1., self.tilt_weight, self.tilt_weight, self.yaw_weight])
            weighted_jac = weights[:, None] * jac
            # Working near either end costs more motion for the same task.
            # This finite, symmetric cost applies to every axis. It exerts no
            # centering torque at rest and introduces no extra joint boundary.
            relative = (q - self.midpoint) / self.half_range
            joint_cost = self.joint_weight * (1. + self.range_weight * relative**4)
            hessian = weighted_jac.T @ weighted_jac + np.diag(joint_cost**2)
            rhs = weighted_jac.T @ (weights * error)
            delta = _box_quadratic(hessian, rhs, self.low - q, self.high - q)
            candidate = np.rad2deg(q + delta)

        def encode(joints):
            wire = self._wire_joints(joints).astype(float)
            return wire, self.pose(wire, reference_tcp=target)

        wire, pose = encode(candidate)
        error_reason = step_error(pose) if step_error is not None else None
        if not error_reason:
            return wire, pose
        # Nonlinear FK, wire rounding or servo lag can put the new target beyond
        # the last ACK's TCP budget. Find a feasible point on the same joint step.
        best = encode(seed)
        if hold_error := step_error(best[1]):
            raise NoContinuousIK(hold_error)
        lo, hi = 0., 1.
        for _ in range(10):
            fraction = (lo + hi) / 2
            trial = encode(seed + fraction * (candidate - seed))
            if step_error(trial[1]):
                hi = fraction
            else:
                best, lo = trial, fraction
        if lo == 0.:
            raise NoContinuousIK(error_reason)
        return best
