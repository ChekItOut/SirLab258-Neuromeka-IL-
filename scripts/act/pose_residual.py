"""Opt-in v8-b: reconstruct normalized absolute TCP targets inside the ACT forward.

Only the 20-slot relative reference is used as a base, never the long waypoint
or the reference's absolute pose. The same forward hook runs before both the
original ACT objective and any cross-chunk temporal aggregation.
"""
from functools import partial
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from .path_reference import GRID, K, ROWS

FORMAT = "act-relative-pose-residual-v8b-1"
SHAPE = (ROWS, K, GRID, 20, 9)
POS_UNIT = .04  # metres per unit of the new raw head, not a limit
ROT_UNIT = .20  # unitless scale of offsets of the two basis columns
SETTINGS = dict(position_unit_m=POS_UNIT, rotation_column_unit=ROT_UNIT, shape=list(SHAPE))


def as_columns(matrix):
    return matrix[..., :2].transpose(-1, -2).flatten(-2)


def as_rotation(columns):
    """Match the vendor's column convention, also for weighted small local rotations."""
    x, y = columns.split(3, dim=-1)
    x = F.normalize(x, dim=-1, eps=1e-8)
    z = F.normalize(torch.linalg.cross(x, y), dim=-1, eps=1e-8)
    return torch.stack((x, torch.linalg.cross(z, x), z), dim=-1)


def compose(raw, pos, rot, mean, std, identity):
    """Convert pose residual to absolute ACT output, keeping the gripper bit independent."""
    p = (pos + POS_UNIT * raw[..., :3] - mean) / (std + 1e-8)
    # Left-multiplying both columns commutes with the vendor's orthogonalization.
    # Begin with unit x,y for the identity residual, not a degenerate zero 6D pose.
    offsets = identity + ROT_UNIT * raw[..., 3:9]
    abs_columns = (rot @ offsets.reshape(*offsets.shape[:-1], 2, 3).transpose(-1, -2))
    return torch.cat((p, as_columns(abs_columns), raw[..., 9:]), dim=-1)


class PoseResidual(nn.Module):
    def __init__(self):
        super().__init__()
        self.register_buffer("increments", torch.zeros(SHAPE))
        self.register_buffer("identity", as_columns(torch.eye(3)), persistent=False)
        self.rotation = None
        self.last_base = None

    def set_rotation(self, array):
        value = torch.as_tensor(array, device=self.increments.device, dtype=self.increments.dtype)
        if value.ndim != 3 or value.shape[1:] != (3, 3):
            raise ValueError("Expected current measured TCP rotation [B,3,3]")
        self.rotation = value

    @torch.no_grad()
    def base(self, lookup, phase, current_rot):
        xyz, row, left, alpha, weights = lookup
        lo = self.increments[row, phase, left]
        hi = self.increments[row, phase, left + 1]
        offsets = torch.lerp(lo, hi, alpha[..., None, None])
        # Missing/ambiguous phases contribute zero displacement and identity rotation.
        delta = (weights[..., None, None] * offsets).sum(dim=1)
        position = xyz[:, None, :] + delta[..., :3]
        rotation = current_rot[:, None] @ as_rotation(self.identity + delta[..., 3:9])
        return position, rotation

    def reconstruct(self, ref, stats, _layer, _args, raw):
        measured, self.rotation = self.rotation, None
        lookup, ref.residual_lookup = ref.residual_lookup, None
        if (lookup is None or measured is None or len(measured) != len(raw)
                or len(lookup[0]) != len(raw) or raw.shape[1:] != (20, 10)):
            raise ValueError("Expected a fresh observation and trajectory per ACT chunk")
        p, R = self.base(lookup, ref.phase, measured)
        self.last_base = (p, R)
        return compose(raw, p, R, stats["mean"], stats["std"], self.identity)


def install_residual(policy, folder=None):
    """No new optimizer parameters, no replacement of the vendor ACT or decoder."""
    model = policy.model
    if not hasattr(model, "path_reference") or hasattr(model, "pose_residual"):
        raise ValueError("Install v8-a exactly once before v8-b")
    ref = model.path_reference
    stats = policy.normalize_targets.buffer_action_end_pos
    if (model.action_head.out_features != 10 or stats["mean"].numel() != 3
            or stats["std"].numel() != 3):
        raise ValueError("Expected the single-arm TCP head with mean/std position")
    module = PoseResidual()
    if folder is not None:
        data = np.load(Path(folder) / "residual.npy", allow_pickle=False)
        if data.shape != SHAPE or data.dtype != np.float32 or not np.isfinite(data).all():
            raise ValueError("Invalid v8-b reference buffer")
        module.increments.copy_(torch.from_numpy(data))
    model.add_module("pose_residual", module.to(model.action_head.weight).train(model.training))
    ref.residual_enabled = True
    ref.residual_lookup = None
    model.action_head.register_forward_hook(partial(module.reconstruct, ref, stats))
    return module
