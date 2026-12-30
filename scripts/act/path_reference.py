"""Opt-in v8-a. Read one train-only trajectory by predicted phase and progress.

The reference is an encoder input only. There is no path to the output except
through ACT itself. The selected path, like the history, never sees the query's
posterior latent, ground-truth phase, final pose or future trajectory.
"""
from functools import partial
from pathlib import Path

import numpy as np
import torch
from torch import nn

from .task_context import K


FORMAT = "act-reference-input-v8a-1"
ROWS, GRID, FIELDS, KEY_DIM = 135, 33, 28, 3
SHAPE = (ROWS, K, GRID, FIELDS)
TRAIN_MODES = {"full": 5, "relative_only": 2, "unmatched": 1}


def training_routes(indices, aligned):
    """Use the existing uniformly shuffled order; do not change ACT dropout RNG.

    The archived episodes all have usable full references. Rehearse both live
    fallbacks in each shuffled batch without oversampling or replacing targets.
    """
    slot = torch.arange(len(indices), device=indices.device) % 8
    return indices.masked_fill(slot == 7, -1), aligned.bool() & (slot < 5)


class PathReference(nn.Module):
    def __init__(self, channels):
        super().__init__()
        # These buffers travel with the checkpoint. No access to the training data in deployment.
        self.register_buffer("paths", torch.zeros(SHAPE))
        self.register_buffer("keys", torch.zeros((ROWS, KEY_DIM)))
        self.register_buffer("phase", torch.arange(K), persistent=False)
        self.register_buffer("center", torch.tensor([.55, .10, .60]), persistent=False)
        self.motion = nn.Linear(18, channels, bias=False)
        self.waypoint = nn.Linear(9, channels, bias=False)
        for layer in (self.motion, self.waypoint):
            nn.init.uniform_(layer.weight, -.005, .005)
        self.pending = self.xyz = self.last = None

    @torch.no_grad()
    def populate(self, folder):
        for name, target in (("paths", self.paths), ("keys", self.keys)):
            array = np.load(Path(folder) / f"{name}.npy", allow_pickle=False)
            if (array.dtype != np.float32 or array.shape != tuple(target.shape)
                    or not np.isfinite(array).all()):
                raise ValueError(f"invalid v8 reference {name}")
            target.copy_(torch.from_numpy(array))

    def set_route(self, indices, same_layout):
        row = torch.as_tensor(indices, device=self.paths.device, dtype=torch.long)
        aligned = torch.as_tensor(same_layout, device=self.paths.device, dtype=torch.bool)
        if row.ndim != 1 or row.shape != aligned.shape:
            raise ValueError("Expected one reference row and layout flag per sample")
        self.pending = row, aligned

    def observe(self, context, _args):
        # Current TCP XYZ in metres from the same v7 history used for state estimation.
        self.xyz = context.pending[:, 12:15] if context.pending is not None else None

    def forward(self, last):
        if self.pending is None or self.xyz is None or last is None:
            raise ValueError("Missing fresh route, observation or stage estimates")
        (rows, aligned), xyz = self.pending, self.xyz
        self.pending = self.xyz = None
        logits, progress, _, confidence = (x.detach() for x in last)
        if len(rows) != len(logits) or len(xyz) != len(rows):
            raise ValueError("Reference batch mismatch")
        # Interpolate inside each phase, then mix continuously over phase hypotheses.
        pos = progress * (GRID-1)
        left = pos.long().clamp(0, GRID-2)
        row = rows.clamp(0, ROWS-1)[:, None]
        lo = self.paths[row, self.phase, left]
        hi = self.paths[row, self.phase, left+1]
        cue = torch.lerp(lo, hi, (pos-left).unsqueeze(-1))
        # Near the reference the spatial term approaches one. Never force the arm
        # to return to the stored path, nor replace a missing phase with its neighbour.
        d2 = (cue[:, :, 1:4] - xyz[:, None, :]).square().sum(dim=-1)
        reliability = confidence * ((rows >= 0) & (rows < ROWS))
        w = logits.softmax(-1) * cue[:, :, 0] * reliability[:, None] / (1 + d2 / .10**2)
        if getattr(self, "residual_enabled", False):
            # One-shot, same sampled path, confidence and phase alignment as the encoder.
            self.residual_lookup = (xyz, row, left, pos-left, w)
        rel = torch.cat((cue[:, :, 4:13] * 10., cue[:, :, 13:19],
                         (cue[:, :, 19:22] - cue[:, :, 1:4]) * 4.), dim=-1)
        goal = torch.cat(((cue[:, :, 19:22] - self.center) * 2., cue[:, :, 22:28]), dim=-1)
        relative = self.motion((w.unsqueeze(-1) * rel).sum(1))
        absolute = self.waypoint((w.unsqueeze(-1) * goal).sum(1)) * aligned[:, None]
        self.last = (w.sum(-1), aligned)
        return relative + absolute

    def inject(self, context, _encoder, args):
        tokens, = args
        state = tokens[1:2] + self(context.last).unsqueeze(0)
        return (torch.cat((tokens[:1], state, tokens[2:]), dim=0),)


def install_reference(policy, folder=None):
    model = policy.model
    if not hasattr(model, "task_context") or hasattr(model, "path_reference"):
        raise ValueError("Requires exactly one v7 task predictor before v8 conditioning")
    weight = model.encoder_img_feat_input_proj.weight
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(0)
        ref = PathReference(weight.shape[0])
    if folder is not None:
        ref.populate(folder)
    model.add_module("path_reference", ref.to(weight).train(model.training))
    model.task_context.register_forward_pre_hook(ref.observe)
    model.encoder.register_forward_pre_hook(partial(ref.inject, model.task_context))
    return ref
