"""Optional V9 grasp conditioning and supervised approach/hold objectives.

Encoder input is causal. A measured closing pose, command anchors and interval
masks are teachers only. Output stays normalized absolute TCP and gripper.
"""
from functools import partial

import torch
from torch import nn
from torch.nn import functional as F

from .task_history import WIDTH as HISTORY_WIDTH
from .task_labels import STAGES

FORMAT = "act-grasp-refinement-v9-1"
SETTINGS = dict(goal_unit_m=[.20, .20, .08], goal_weight=.002, goal_beta=.05,
                goal_rotation_weight=.001, hold_rotation_weight=.04, rotation_beta=.003,
                approach_weight=.14, stationary_delta_weight=.12, anchor_weight=.36,
                delta_beta_m=.0005, anchor_beta_m=.001, approach_lags=[1, 4])
METRICS = ("grasp_goal", "grasp_rotation_6d", "approach_delta_m", "hold_delta_m",
           "hold_anchor_m", "hold_rotation", "grasp_penalty")


class GraspRefinement(nn.Module):
    """Predict remaining XYZ and grasp rotation from shelf image, v3 points and history."""

    def __init__(self, channels):
        super().__init__()
        # Preserve the shelf image's 7x7 spatial layout, without a second visual backbone.
        self.shelf = nn.Sequential(nn.LayerNorm(channels), nn.Linear(channels, 8), nn.SiLU())
        self.goal = nn.Sequential(nn.Linear(49 * 8 + HISTORY_WIDTH + 6, 128),
                                  nn.LayerNorm(128), nn.SiLU(), nn.Linear(128, 9))
        self.to_state = nn.Linear(9, channels, bias=False)
        nn.init.uniform_(self.to_state.weight, -.01, .01)
        self.register_buffer("unit", torch.tensor(SETTINGS["goal_unit_m"]), persistent=False)
        self.pending = self.last = None

    def observe(self, context, _args):
        self.pending = context.pending

    def inject(self, guide, context, _encoder, args):
        tokens, = args
        history, self.pending = self.pending, None
        if (history is None or tokens.size(0) != 100 or len(history) != tokens.size(1)
                or context.last is None or guide.last is None):
            raise ValueError("V9 requires fresh guidance, history and stage predictions")
        # Do not read the posterior token or backpropagate auxiliary regression through v3/v7.
        image = tokens[2:].detach().transpose(0, 1).reshape(len(history), 7, 14, -1)[:, :, 7:]
        handle, delta, scores = guide.last.detach().split(2, dim=-1)
        u, v = scores.sigmoid().split(1, dim=-1)
        points = torch.cat(((handle-.5)*u, delta*v, u, v), dim=-1)
        goal = self.goal(torch.cat((self.shelf(image).flatten(1), history.detach(), points), dim=-1))
        self.last = torch.cat((goal[:, :3] * self.unit, goal[:, 3:]), dim=-1)
        logits, _, _, confidence = context.last
        phase = logits.detach().softmax(-1)
        active = phase[:, STAGES.index("align")] + phase[:, STAGES.index("reach")]
        gate = (active * confidence.detach()).unsqueeze(-1)
        state = tokens[1:2] + self.to_state(goal * gate).unsqueeze(0)
        return (torch.cat((tokens[:1], state, tokens[2:])),)


def install_grasp(policy):
    model = policy.model
    if (not hasattr(model, "path_reference") or hasattr(model, "pose_residual")
            or hasattr(model, "grasp_refinement")):
        raise ValueError("V9 requires the V8-a input path exactly once")
    weight = model.encoder_img_feat_input_proj.weight
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(0)
        module = GraspRefinement(weight.shape[0]).to(weight)
    model.add_module("grasp_refinement", module.train(model.training))
    model.task_context.register_forward_pre_hook(module.observe)
    model.encoder.register_forward_pre_hook(partial(module.inject, model.handle_guidance, model.task_context))
    return module


def _masked(error, valid, beta):
    # Mean over the entire batch so a single rare window cannot dominate one update.
    loss = F.smooth_l1_loss(error, torch.zeros_like(error), reduction="none", beta=beta)
    return (loss.mean(-1) * valid).mean()


def grasp_losses(module, prediction, labels, data, stats):
    """Compare decoded normalized xyz with unmodified HDF5 commands, in metres."""
    cfg = SETTINGS
    n = len(prediction)
    if (module.last is None or module.last.shape != (n, 9) or prediction.shape != (n, 20, 13)
            or labels.shape != (n, 52) or data["is_pad"].shape != (n, 20)):
        raise ValueError("Inconsistent grasp supervision, padding or action shape")
    goal = _masked((module.last[:, :3] - labels[:, :3]) / module.unit, labels[:, 3], cfg["goal_beta"])
    angle = _masked(module.last[:, 3:] - labels[:, -6:], labels[:, 3], cfg["goal_beta"])
    pos = prediction[..., :3] * (stats["std"] + 1e-8) + stats["mean"]
    target = data["action.end_pos"].reshape(n, 20, 3)
    valid = ~data["is_pad"].bool()
    approach = labels[:, 6:26] * valid
    hold = labels[:, 26:46] * valid
    xy = pos[..., :2]
    # A difference of position errors is the signed displacement error.
    error = xy - target[..., :2]
    braking = []
    for lag in cfg["approach_lags"]:
        pair = approach[:, lag:] * approach[:, :-lag]
        braking.append(_masked(error[:, lag:] - error[:, :-lag], pair, cfg["delta_beta_m"]))
    brake = torch.stack(braking).mean()
    # Hold labels require identical expert commands throughout the selected interval.
    drift = _masked(pos[:, 1:] - pos[:, :-1], hold[:, 1:] * hold[:, :-1], cfg["delta_beta_m"])
    fixed = torch.cat((xy - labels[:, None, 4:6], pos[..., 2:3] - target[..., 2:3]), dim=-1)
    anchor = _masked(fixed, hold, cfg["anchor_beta_m"])
    rot_error = prediction[..., 3:12] - data["action.end_ori"].reshape(n, 20, 9)
    orientation = _masked(rot_error, hold, cfg["rotation_beta"])
    total = (cfg["goal_weight"] * goal + cfg["goal_rotation_weight"] * angle
             + cfg["approach_weight"] * brake + cfg["stationary_delta_weight"] * drift
             + cfg["anchor_weight"] * anchor + cfg["hold_rotation_weight"] * orientation)
    return total, tuple(v.detach() for v in (goal, angle, brake, drift, anchor, orientation, total))
