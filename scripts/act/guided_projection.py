"""Offline cam2 fingertip estimates for the d8972519492c pre-grasp audit only.

Replays the existing out-of-fold mode 2 fit. The estimated open-hand point is
a training cue, never a measured contact point or a robot control target.
"""
import hashlib
import json
from pathlib import Path

import numpy as np

from .joint_teleop import Indy7Kinematics


_ROOT = Path(__file__).resolve().parents[2]
_AUDIT = "tmp/act/label-camera-audit-20261224/geometry"
_FIT = f"{_AUDIT}/fit.json"
_MDH = "tmp/act/ga12-investigation-kinematics.json"
_HASHES = {
    _FIT: "f5255b77787f36bde536ca97aa3abff4804316e33c640b64094a21ea11f11693",
    _MDH: "561c9bfab73394f5f0ad2595845f9a913cccd136992661c32f3ce53aa8a81b4a",
    "scripts/act/joint_teleop.py": "5a7755275c613e3a70580c452b7257dfafa43ed894952dc6699b1ec4be910eb1",
}


def _verified_inputs():
    data = {}
    for path, expected in _HASHES.items():
        raw = (_ROOT / path).read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError(f"Projection input SHA-256 mismatch for {path}")
        if path.endswith(".json"):
            data[path] = json.loads(raw)
    return data[_FIT], data[_MDH]


def provenance():
    """Return the verified, fixed dependencies and the projection's limitations."""
    fit, _ = _verified_inputs()
    return {
        "dataset_id": "d8972519492c",
        "episode_range_inclusive": [0, 59],
        "mode": 2,
        "held_out_fold": "episode % 5",
        "intrinsics": fit["K"],
        "camera": "cam2",
        "pixel_size_wh": [640, 480],
        "lag_ms_by_fold": [x[9] for x in fit["modes"]["2"]["params"]],
        "sha256": dict(_HASHES),
        "limits": [
            "Original layout, open hand, through first close command inclusive only.",
            "Visibility and physical contact are unknown. Occluded points are extrapolated.",
            "No distortion correction or per-episode adjustment. Out-of-frame pixels are not clipped.",
        ],
    }


def project_episode(episode, q_deg, observation_s, received_s, intrinsics):
    """Return (N, 2) raw cam2 pixels for one prefix through first close.

    Supply measured q in degrees and aligned robot observation and cam2 receive
    timestamps in host monotonic seconds. Duplicate camera receipts are valid.
    The caller checks dataset identity and the close boundary.
    """
    import cv2

    if (not isinstance(episode, (int, np.integer)) or isinstance(episode, bool)
            or not 0 <= episode < 60):
        raise ValueError("Unknown projection episode, expected a d8972519492c ID in 0..59")
    fit, machine = _verified_inputs()
    K = np.asarray(intrinsics, dtype=np.float64)
    if not np.array_equal(K, fit["K"]):
        raise ValueError("Unrecognized cam2 intrinsics")
    q = np.asarray(q_deg, dtype=np.float64)
    obs = np.asarray(observation_s, dtype=np.float64)
    rec = np.asarray(received_s, dtype=np.float64)
    n = obs.size
    if n == 0 or obs.shape != (n,) or rec.shape != (n,) or q.shape != (n, 6):
        raise ValueError("Expected aligned, nonempty [N,6] joints and [N] host timestamps")
    if not all(np.isfinite(a).all() for a in (q, obs, rec)):
        raise ValueError("Nonfinite joint measurements or timestamps")
    if np.any(np.diff(obs) <= 0) or np.any(np.diff(rec) < 0):
        raise ValueError("Observation times must increase and receive times must not decrease")

    arm = Indy7Kinematics(machine["get_kinematics_params"]["mdh"], machine["get_safety_limits"])
    params = np.asarray(fit["modes"]["2"]["params"][int(episode) % 5])
    # The effective delay is fold-specific. Work in relative seconds for precision.
    query = (rec - obs[0]) - params[9] * .001
    obs = obs - obs[0]
    points = np.empty((n, 3))
    aligned = np.empty_like(points)
    for i, angles in enumerate(np.deg2rad(q)):
        p, rotation, _ = arm._fk(angles)
        points[i] = p * 1000 + rotation @ params[6:9]
        # Interpolate 3D points within this episode's observed prefix only.
        a = max(0, obs[:i + 1].searchsorted(query[i], side="right") - 1)
        b = min(a + 1, i)
        weight = np.clip((query[i] - obs[a]) / max(obs[b] - obs[a], 1e-9), 0, 1)
        aligned[i] = (1 - weight) * points[a] + weight * points[b]

    rotation = cv2.Rodrigues(params[:3])[0]
    homogeneous = (aligned @ rotation.T + params[3:6]) @ K.T
    if not np.isfinite(homogeneous).all() or np.any(homogeneous[:, 2] <= 0):
        raise ValueError("Cannot project a point outside the forward cam2 half-space")
    return homogeneous[:, :2] / homogeneous[:, 2:]
