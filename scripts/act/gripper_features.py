"""Optional, independent command-clock input (A) and transition loss (B).

Times are in host-monotonic seconds. -1 means that the initial open command
has never changed. A successful command write does not measure finger contact.
"""

import json
from pathlib import Path

import numpy as np
import torch
from torch import nn


def elapsed_seconds(observed, written, commands):
    """Return the age of the most recent change strictly BEFORE each observation."""
    observed = np.asarray(observed, dtype=np.float64)
    written = np.asarray(written, dtype=np.float64)
    commands = np.asarray(commands)
    if (commands.ndim != 1 or not len(commands) or observed.shape != commands.shape
            or written.shape != commands.shape or not np.isin(commands, (0, 1)).all()
            or not np.isfinite(observed).all() or np.any(np.diff(observed) <= 0)):
        raise ValueError("Invalid episode clock or gripper commands")
    changed = commands != np.r_[1, commands[:-1]]
    if (not np.isfinite(written[changed]).all() or (written[changed] < observed[changed]).any()
            or np.any(changed[:-1] & (written[:-1] >= observed[1:]))):
        raise ValueError("Gripper transition outside its observation interval")
    last = np.maximum.accumulate(np.where(changed, np.arange(len(commands)), -1))
    prior = np.r_[-1, last[:-1]]
    seen = prior >= 0
    elapsed = np.full(len(commands), -1., dtype=np.float32)
    # Subtract *before* the float32 conversion, otherwise precision is lost at long uptimes.
    elapsed[seen] = observed[seen] - written[prior[seen]]
    return elapsed


def episode_clock(snapshot, ep, commands):
    timing = Path(snapshot).parent / "raw" / "timing" / f"{ep}.json"
    record = json.loads(timing.read_bytes())
    if record["episode"] != ep or record["clock"] != "host monotonic seconds":
        raise ValueError(f"Unexpected recording clock in {timing}")
    rows = record["frames"]
    return elapsed_seconds([r["robot_observed_host_s"] for r in rows],
                           [r["gripper_done_host_s"] for r in rows], commands)


class GripperClock(nn.Module):
    """Residual on ACT's state token. No command override or elapsed-time trigger."""

    def __init__(self, channels):
        super().__init__()
        self.to_state = nn.Linear(3, channels, bias=False)
        nn.init.zeros_(self.to_state.weight)
        self.seconds = None

    def set_elapsed(self, seconds):
        self.seconds = seconds

    def inject(self, _encoder, args):
        tokens, = args
        if self.seconds is None or tokens.ndim != 3 or tokens.shape[0] != 100:
            raise ValueError("Missing elapsed input or unexpected guided ACT token layout")
        t = torch.as_tensor(self.seconds, device=tokens.device, dtype=tokens.dtype).reshape(-1, 1)
        if t.shape[0] != tokens.shape[1]:
            raise ValueError("Clock batch size mismatch")
        age = t.clamp_min(0.)
        # No offset at all before the first transition. Retain short and long time scales.
        features = torch.cat(((t >= 0).to(age), torch.log1p(age), age / (1. + age)), dim=1)
        state = tokens[1:2] + self.to_state(features).unsqueeze(0)
        return (torch.cat((tokens[:1], state, tokens[2:]), dim=0),)


def install_clock(policy):
    """Install after the v3 guidance hook, without advancing the shared RNG stream."""
    model = policy.model
    if not hasattr(model, "handle_guidance") or hasattr(model, "gripper_clock"):
        raise ValueError("Install one command clock after v3 guidance")
    weight = model.encoder_img_feat_input_proj.weight
    with torch.random.fork_rng(devices=[]):
        clock = GripperClock(weight.shape[0]).to(weight)
    model.add_module("gripper_clock", clock.train(model.training))
    model.encoder.register_forward_pre_hook(clock.inject)
    return clock


def transition_loss(prediction, batch):
    """Extra gripper-only L1, in units of the existing 13-component ACT reduction.

    Adjacent valid slots get half the edge weight to penalize both early and
    late switching. No reweighting of other joints or of repeated tail padding.
    """
    goal = batch["action.gripper_command"].squeeze(-1)
    prev = batch["observation.prev_gripper_command"]
    valid = ~batch["is_pad"]
    if goal.shape != valid.shape or prediction.shape != (*goal.shape, 13) or prev.shape != goal[:, :1].shape:
        raise ValueError("Unexpected 20-slot ACT gripper contract")
    edge = (goal != torch.cat((prev, goal[:, :-1]), dim=1)) & valid
    adjacent = torch.nn.functional.pad(edge, (1, 1))
    neighbors = adjacent[:, 2:] | adjacent[:, :-2]
    emphasis = edge.to(goal) + 0.5 * (neighbors & valid & ~edge).to(goal)
    error = (prediction[..., -1] - goal).abs()
    return (emphasis * error).mean() / prediction.shape[-1], edge.sum()
