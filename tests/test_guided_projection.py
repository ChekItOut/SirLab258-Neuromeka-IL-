"""Offline mode 2 regression. Private audit fixtures are optional in CI."""
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from scripts.act import guided_projection as projection


_ROOT = Path(__file__).resolve().parents[1] / "tmp/act"
_DATA = _ROOT / "datasets/d8972519492c"
_REFERENCE = _ROOT / "label-camera-audit-20261224/geometry/projected.npz"


def _episode(episode):
    import h5py

    with h5py.File(_DATA / f"data/capstone_act_rgb/{episode}.h5", "r") as f:
        n = int(np.flatnonzero(f["gripper_command_0"][:, 0] == 0)[0]) + 1
        q = f["q_0"][:n]
        K = f["images.intrinsics.cam2"][:]
    frames = json.loads((_DATA / f"timing/{episode}.json").read_bytes())["frames"][:n]
    observed = np.array([f["robot_observed_host_s"] for f in frames])
    received = np.array([f["camera"]["cam2"]["received_host_s"] for f in frames])
    return q, observed, received, K


@unittest.skipUnless(_REFERENCE.exists() and _DATA.exists(), "Archived 60-episode audit unavailable")
class TestGuidedProjection(unittest.TestCase):
    def test_frozen_projection(self):
        self.assertEqual(hashlib.sha256(_REFERENCE.read_bytes()).hexdigest(),
                         "9e613306380563430afe0d24b6076cae7576bd51cbc23d9616f5d8e802e9a31b")
        with np.load(_REFERENCE, allow_pickle=False) as data:
            expected = data["m2"]
        self.assertEqual(expected.shape, (20905, 2))
        projected = [projection.project_episode(ep, *_episode(ep)) for ep in range(60)]
        np.testing.assert_allclose(np.vstack(projected), expected, atol=1e-8, rtol=0)

    def test_prefix_invariance(self):
        q, obs, rec, K = _episode(4)
        # Include an artificial post-observation receipt to exercise the upper clamp.
        for receipts in (rec, obs + .1):
            cut = 42
            prefix = projection.project_episode(4, q[:cut], obs[:cut], receipts[:cut], K)
            changed = q.copy()
            changed[cut:, 0] += 30
            extended = projection.project_episode(4, changed, obs, receipts, K)
            np.testing.assert_allclose(extended[:cut], prefix, atol=1e-10, rtol=0)

    def test_invalid_domain(self):
        q, obs, rec, K = _episode(0)
        for values in ((60, q, obs, rec, K), (0, q, obs, rec, K + .001),
                       (0, q[:-1], obs, rec, K), (0, q, obs[::-1], rec, K),
                       (0, q, obs, rec[::-1], K), (0, np.full_like(q, np.nan), obs, rec, K)):
            with self.assertRaises(ValueError):
                projection.project_episode(*values)

    def test_verified_inputs(self):
        json.dumps(projection.provenance(), allow_nan=False)
        with patch.dict(projection._HASHES, {projection._FIT: "0" * 64}):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                projection.provenance()
