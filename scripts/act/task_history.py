"""Shared v7 input contract. No phase labels, episode clock or future commands."""
from collections import deque

import numpy as np


LAGS = (0, 1, 4, 12, 30, 60, 120, 210, 360)
DIM = 23
WIDTH = len(LAGS) * DIM


def _encode(rows, indices):
    ids = indices[:, None] - np.asarray(LAGS)
    r = rows[ids.clip(min=0)]
    xyz = r[..., 12:15]
    out = np.concatenate((
        r[..., :6] / np.pi, r[..., 6:12], xyz,
        (xyz - xyz[:, :1]) * 5, (r[..., 15:18] - xyz) * 50,
        r[..., 18:19], np.ones_like(r[..., 18:19]),
    ), axis=-1).astype(np.float32)
    np.clip(out, -4, 4, out=out)
    out[ids < 0] = 0
    if not np.isfinite(out).all():
        raise ValueError("nonfinite ACT history")
    return out


def episode_history(file, limit=None):
    """Observation at t, absolute command from t-1. Never cross episode boundaries."""
    xyz = file["observation.end_position"][:limit].reshape(-1, 3)
    prev = np.concatenate((xyz[:1], file["action.end_pos"][:len(xyz)-1].reshape(-1, 3)))
    rows = np.column_stack((file["observation.qpos"][:limit], file["observation.qvel"][:limit],
                            xyz, prev, file["observation.prev_gripper_command"][:limit]))
    return _encode(rows, np.arange(len(rows)))


class OnlineHistory:
    def __init__(self):
        self.reset()

    def reset(self):
        self._rows = deque(maxlen=max(LAGS)+1)
        self._last = None
        self._grip = 1.0

    def observe(self, q_deg, qdot_deg_s, xyz_mm):
        xyz = np.asarray(xyz_mm, dtype=float).reshape(3) * 0.001
        row = np.concatenate((np.deg2rad(np.asarray(q_deg).reshape(6)),
                              np.deg2rad(np.asarray(qdot_deg_s).reshape(6)), xyz,
                              xyz if self._last is None else self._last, [self._grip]))
        if not np.isfinite(row).all():
            raise ValueError("nonfinite ACT observation")
        self._rows.append(row.astype(np.float32))

    def command(self, xyz_mm):
        self._last = np.asarray(xyz_mm, dtype=float).reshape(3) * 0.001

    def gripper(self, binary):
        if binary not in (0, 1):
            raise ValueError("expected binary gripper command")
        self._grip = float(binary)

    def features(self):
        if not self._rows:
            return np.zeros((1, len(LAGS), DIM), np.float32)
        return _encode(np.asarray(self._rows), np.array([len(self._rows)-1]))
