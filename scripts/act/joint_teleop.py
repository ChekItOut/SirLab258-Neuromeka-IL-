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
    """Incremental operator motion with lower-priority orientation assistance."""

    # Metres/radian. During translation this is a local zero-spin preference.
    # Direct operator rotation uses the ratio of the configured TCP rate scales.
    zero_spin_weight = .025
    joint_weight = .008
    range_weight = 16.
    tilt_weight = .36
    yaw_weight = .10

    def __init__(self, mdh, safety, *, max_translation_mm, max_rotation_deg):
        super().__init__(mdh, safety)
        self.max_translation = max_translation_mm / 1000.
        self.max_rotation = np.deg2rad(max_rotation_deg)
        self.midpoint = (self.high + self.low) / 2
        self.half_range = (self.high - self.low) / 2

    def _joint_cost(self, q):
        relative = (q - self.midpoint) / self.half_range
        return self.joint_weight * (1. + self.range_weight * relative**4)

    def _on_position(self, q, position, lower, upper):
        """Retract a local joint step onto the specified finite FK position."""
        for _ in range(8):
            p, _, jac = self._fk(q)
            residual = position - p
            if np.linalg.norm(residual) < 1e-10:
                return q
            free = np.ones(6, dtype=bool)
            cost = self._joint_cost(q)
            for _ in range(6):
                if not np.any(free):
                    return None
                j = jac[:3, free] / cost[free]
                dq = np.zeros(6)
                dq[free] = np.linalg.lstsq(j, residual, rcond=None)[0] / cost[free]
                blocked = ((q <= lower) & (dq < 0)) | ((q >= upper) & (dq > 0))
                if not np.any(blocked):
                    break
                free[blocked] = False
            # Local Newton-iteration scale already used by the full-pose solver.
            dq /= max(1., np.max(np.abs(dq)) / .035)
            q = np.clip(q + dq, lower, upper)
        return None

    def _posture_step(self, q, rotation_error, jac, lower, upper):
        """Minimise attitude residual and joint travel in the XYZ null space."""
        free = np.ones(6, dtype=bool)
        cost = self._joint_cost(q)
        weights = np.array([self.tilt_weight, self.tilt_weight, self.yaw_weight])
        for _ in range(6):
            if not np.any(free):
                break
            _, singular, vt = np.linalg.svd(jac[:3, free], full_matrices=True)
            rank = np.count_nonzero(singular > np.finfo(float).eps * 6 * singular[0])
            null = vt[rank:].T
            if not null.shape[1]:
                break
            angular = (weights[:, None] * jac[3:, free]) @ null
            system = np.vstack((angular, cost[free, None] * null))
            rhs = np.r_[weights * rotation_error, np.zeros(null.shape[0])]
            dq = np.zeros(6)
            dq[free] = null @ np.linalg.lstsq(system, rhs, rcond=None)[0]
            blocked = ((q <= lower) & (dq < 0)) | ((q >= upper) & (dq > 0))
            if np.any(blocked):
                free[blocked] = False
                continue
            moving = dq != 0
            if np.any(moving):
                bound = np.where(dq[moving] > 0, upper[moving], lower[moving])
                return dq * min(1., np.min((bound - q[moving]) / dq[moving]))
            break
        return np.zeros(6)

    def command(self, seed_q_deg, requested_tcp_mm_deg, *, measured_q_deg, measured_tcp_mm_deg,
                translation_active, rotation_step_rad, posture=True, step_error=None):
        """Return wire-precision joint positions and FK for this operator increment.

        rotation_step_rad is the current base-frame increment, independent of
        any orientation error accumulated on earlier samples.
        """
        seed = self._seed_radians(_six(seed_q_deg))
        target = _six(requested_tcp_mm_deg)
        step = np.asarray(rotation_step_rad, dtype=float)
        turning = bool(np.any(step))

        def encode(q):
            wire = self._wire_joints(np.rad2deg(q)).astype(float)
            return wire, self.pose(wire, reference_tcp=target)

        if not translation_active and not turning:
            held = encode(seed)
            if step_error is not None and (reason := step_error(held[1])):
                raise NoContinuousIK(reason)
            return held

        measured = np.deg2rad(_six(measured_q_deg))
        observed = _six(measured_tcp_mm_deg)
        _, _, jac = self._fk(measured)
        xyz_step = (target[:3] - observed[:3]) / 1000. if translation_active else np.zeros(3)
        angular_weight = self.max_translation / self.max_rotation if turning else self.zero_spin_weight
        task = np.vstack((jac[:3], angular_weight * jac[3:]))
        residual = np.r_[xyz_step, angular_weight * step]
        cost = self._joint_cost(measured)
        hessian = task.T @ task + np.diag(cost**2)
        delta = _box_quadratic(hessian, task.T @ residual, self.low - measured, self.high - measured)
        primary = measured + delta
        if not translation_active:
            # Keep the accepted TCP point under a pure turn. Nonlinear FK also
            # matters when the measured arm lags the preceding command.
            ack_position = self._fk(seed)[0]
            primary = self._on_position(primary, ack_position, self.low, self.high)
            if primary is None:
                raise NoContinuousIK("No local turn at the accepted TCP position")

        base = encode(primary)
        if step_error is not None and (reason := step_error(base[1])):
            best = encode(seed)
            if hold_error := step_error(best[1]):
                raise NoContinuousIK(hold_error)
            lo, hi = 0., 1.
            for _ in range(10):
                fraction = (lo + hi) / 2.
                trial_q = seed + fraction * (primary - seed)
                if not translation_active:
                    trial_q = self._on_position(trial_q, ack_position, self.low, self.high)
                trial = encode(trial_q) if trial_q is not None else None
                if trial is None or step_error(trial[1]):
                    hi = fraction
                else:
                    best, lo = trial, fraction
            if lo == 0.:
                raise NoContinuousIK(reason)
            base = best

        if turning or not posture:
            return base
        q = np.deg2rad(base[0])
        position, rotation, jac = self._fk(q)
        desired = rpy_matrix(np.deg2rad(target[3:]))
        try:
            error = _rotvec(desired @ rotation.T)
        except NoContinuousIK:
            return base
        amplitude = np.linalg.norm(error)
        if amplitude < 1e-9:
            return base
        error *= min(1., self.max_rotation / amplitude)
        # The secondary task may spend spare joint travel without reducing the
        # primary solution's minimum *normalised* distance to a joint limit.
        # The surveyed joint bounds for operator motion are unchanged.
        relative = (q - self.midpoint) / self.half_range
        radius = np.max(np.abs(relative))
        lower = np.where(relative == -radius, q, self.midpoint - radius * self.half_range)
        upper = np.where(relative == radius, q, self.midpoint + radius * self.half_range)
        correction = self._posture_step(q, error, jac, lower, upper)
        if not np.any(correction):
            return base
        # The third row is world vertical expressed in tool coordinates. Its
        # chord distance measures inclination relative to the *requested* pose,
        # independent of any unknown physical Mark7 axis or a world yaw.
        inclination_error = np.linalg.norm(rotation[2] - desired[2])
        for fraction in (1., .5, .25, .125):
            proposal = self._on_position(np.clip(q + fraction * correction, lower, upper), position, lower, upper)
            if proposal is None:
                continue
            result = encode(proposal)
            achieved = rpy_matrix(np.deg2rad(result[1][3:]))
            if np.linalg.norm(achieved[2] - desired[2]) > inclination_error:
                continue
            # A rejected optional candidate must never replace or fault the
            # already validated primary. Workspace validation can raise at a
            # boundary after the joint command is rounded to float32.
            if step_error is not None:
                try:
                    if step_error(result[1]):
                        continue
                except ValueError:
                    continue
            return result
        return base
