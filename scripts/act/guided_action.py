"""Optional cam2 point conditioning for the pinned two-RGB ACT.

The only inputs to the point estimator are current image features. Labels,
FK projections, future actions and the CVAE code never enter that estimator.
"""

import torch
from torch import nn
from torch.nn import functional as F


CAMERAS = ["observation.images.rgb.cam1", "observation.images.rgb.cam2"]


class HandleGuidance(nn.Module):
    """Predict handle and fingertip midpoint, then condition the robot state token."""

    def __init__(self, channels):
        super().__init__()
        self.projection = nn.Conv2d(channels, 2, 1, bias=False)
        self.confidence = nn.Linear(channels, 2)
        self.to_state = nn.Linear(4, channels, bias=False)
        # Small, nonzero so the action gradient reaches both maps from step one.
        nn.init.uniform_(self.to_state.weight, -0.01, 0.01)
        self.register_buffer("grid", torch.linspace(0, 1, 7), persistent=False)
        self.last = None

    def forward(self, features):
        logits = self.projection(features)
        weights = logits.flatten(2).softmax(dim=-1).reshape_as(logits)
        points = torch.stack(((weights.sum(dim=-2) * self.grid).sum(dim=-1),
                              (weights.sum(dim=-1) * self.grid).sum(dim=-1)), dim=-1)
        handle = points[:, 0]
        pair = handle - points[:, 1]
        scores = self.confidence(features.mean(dim=(-2, -1)))
        return torch.cat((handle, pair, scores), dim=-1)

    def condition(self, estimate):
        # Soft gate for usefulness under the training mask, not a safety signal.
        handle, relative, scores = estimate.split(2, dim=-1)
        uv, pair = scores.sigmoid().split(1, dim=-1)
        return self.to_state(torch.cat(((handle - 0.5) * uv, relative * pair), dim=-1))

    def inject(self, _encoder, args):
        # Pinned ACT concatenates cameras along width before flattening (h w).
        tokens, = args
        if tokens.ndim != 3 or tokens.shape[0] != 100 or tokens.shape[-1] != self.projection.in_channels:
            raise ValueError("Expected latent, state and 7x14 RGB tokens")
        camera = tokens[2:].permute(1, 2, 0).reshape(tokens.size(1), tokens.size(2), 7, 14)[..., 7:]
        self.last = self(camera)
        state = tokens[1:2] + self.condition(self.last).unsqueeze(0)
        return (torch.cat((tokens[:1], state, tokens[2:]), dim=0),)


def install_guidance(policy):
    """Install once, after importing ordinary weights or before strict guided load."""
    model = policy.model
    if hasattr(model, "handle_guidance"):
        raise ValueError("Guidance already installed")
    if (list(policy.expected_image_keys) != CAMERAS or not model.use_input_state
            or not model.use_image or model.use_depth
            or any(list(model.config.input_shapes[key]) != [3, 224, 224] for key in CAMERAS)):
        raise ValueError("Guidance requires the pinned cam1/cam2 224x224 ACT with robot state")
    weight = model.encoder_img_feat_input_proj.weight
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(0)
        guide = HandleGuidance(weight.shape[0]).to(device=weight.device, dtype=weight.dtype)
    model.add_module("handle_guidance", guide.train(model.training))
    model.encoder.register_forward_pre_hook(guide.inject)
    return guide


def guidance_losses(estimate, labels):
    """Weight uncertain detections down even in a batch of only weak labels."""
    if estimate.ndim != 2 or estimate.shape[1] != 6 or labels.shape != estimate.shape:
        raise ValueError("Expected predictions and targets shaped [B,6]")
    weights = labels[:, 4:]
    err = F.smooth_l1_loss(estimate[:, :4], labels[:, :4], beta=0.05, reduction="none")
    err = err.reshape(-1, 2, 2).mean(dim=-1)
    uv, relative = ((err * weights).sum(0) / (weights > 0).sum(0).clamp_min(1)).unbind()
    reliability = F.binary_cross_entropy_with_logits(estimate[:, 4:], weights)
    return uv, relative, reliability
