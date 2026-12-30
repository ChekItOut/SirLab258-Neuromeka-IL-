"""Training-only 2D supervision on cam2 features shared with ACT."""

import torch
from torch import nn
from torch.nn import functional as F


def _masked_loss(prediction, target, valid):
    """Average both coordinates per valid example, including an empty-mask case."""
    error = F.smooth_l1_loss(prediction, target, beta=0.05, reduction="none").mean(dim=-1)
    mask = valid.bool()
    return torch.where(mask, error, 0.0).sum() / mask.sum().clamp_min(1)


class HandleHeads(nn.Module):
    """Predict handle UV and, when needed, gripper UV by spatial soft-argmax.

    Labels contain normalized handle (u, v), handle minus gripper (du, dv),
    and independent handle and displacement validity flags. Relative-only
    supervision constrains the difference between the two predicted points.
    """

    def __init__(self, channels: int, mode: str):
        super().__init__()
        if mode not in ("handle", "relative", "both"):
            raise ValueError("Expected handle, relative or both")
        self.mode = mode
        self.projection = nn.Conv2d(channels, 1 if mode == "handle" else 2, 1, bias=False)

    def forward(self, features: torch.Tensor, labels: torch.Tensor) -> dict[str, torch.Tensor]:
        if features.ndim != 4 or labels.shape != (features.shape[0], 6):
            raise ValueError("Expected features [B,C,H,W] and labels [B,6]")
        logits = self.projection(features)
        weights = logits.flatten(2).softmax(dim=-1).reshape_as(logits)
        # Include the image edges even on the 7x7 ResNet feature grid.
        u = torch.linspace(0, 1, logits.shape[-1], device=logits.device, dtype=logits.dtype)
        v = torch.linspace(0, 1, logits.shape[-2], device=logits.device, dtype=logits.dtype)
        points = torch.stack(((weights.sum(dim=-2) * u).sum(dim=-1),
                              (weights.sum(dim=-1) * v).sum(dim=-1)), dim=-1)
        handle = points[:, 0]
        losses = {}
        if self.mode in ("handle", "both"):
            losses["handle_loss"] = _masked_loss(handle, labels[:, :2], labels[:, 4])
        if self.mode in ("relative", "both"):
            relative = handle - points[:, 1]
            losses["relative_loss"] = _masked_loss(relative, labels[:, 2:4], labels[:, 5])
        return losses
