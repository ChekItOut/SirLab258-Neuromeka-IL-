"""Training-only adaptations for the pinned Neuromeka ACT RGB policy.

Keep the official policy, optimizer, sampler and train_bc loop. No compiled
module is registered on the policy, so its state_dict stays deployable.
"""

from collections import deque
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
from unittest.mock import patch

import torch
from torch.nn import functional as F
from torchvision.ops import FrozenBatchNorm2d

from nrmk_il.helper.utils import (
    TorchRotMatFunc, cat_batch_action, cat_batch_state, decode_6d_action_head,
)
from nrmk_il.policies import ACTPolicy
from nrmk_il.policies.selection import ControlMode, RobotMode

from .startup_loss import EPISODE_TICK
from .train_mmap import mapped_loader


def _compiler_environment():
    # Separate caches prevent reuse of kernels built with FP contraction enabled.
    cache = Path(__file__).resolve().parents[2] / "tmp/act/cache/act-nchw-no-fusion"
    return {
        "TRITON_DEFAULT_FP_FUSION": "0",
        "TORCHINDUCTOR_CACHE_DIR": str(cache / "inductor"),
        "TRITON_CACHE_DIR": str(cache / "triton"),
        "TORCHINDUCTOR_COMPILE_THREADS": "4",
    }


def _normalizer(module):
    # Validate the frozen statistics once, after pretrained/resume state loading.
    entries = []
    for key, mode in module.modes.items():
        if mode != "mean_std":
            raise ValueError("Optimized ACT expects mean_std. Use --training-mode original.")
        buffer = getattr(module, "buffer_" + key.replace(".", "_"))
        mean, std = buffer["mean"], buffer["std"]
        if mean.requires_grad or std.requires_grad or not (torch.isfinite(mean).all() and torch.isfinite(std).all()):
            raise ValueError(f"Expected finite, frozen normalization statistics for {key}")
        entries.append((key, mean, std))

    @torch.no_grad()
    def normalize(batch):
        for key, mean, std in entries:
            batch[key] = (batch[key] - mean) / (std + 1e-8)
        return batch

    return normalize


def _frozen_affine(block):
    # Same FP32 operations as torchvision FrozenBatchNorm2d, outside Inductor.
    w, b, rv, rm = (v.reshape(1, -1, 1, 1) for v in
                    (block.weight, block.bias, block.running_var, block.running_mean))
    if any(v.requires_grad or v.dtype != torch.float32 for v in (w, b, rv, rm)):
        raise ValueError("Optimized ACT requires frozen FP32 batch normalization")
    scale = w * (rv + block.eps).rsqrt()
    offset = b - rm * scale
    return lambda x: x * scale + offset


def _compile_backbone(stack, model):
    backbone = model.img_backbone
    frozen = [block for block in backbone.modules() if isinstance(block, FrozenBatchNorm2d)]
    if len(frozen) != 20:
        raise ValueError("Unexpected ResNet-18 normalization. Use --training-mode original.")
    for block in frozen:
        stack.enter_context(patch.object(block, "forward", _frozen_affine(block)))
    compiled = torch.compile(backbone, fullgraph=True, dynamic=False,
                             options={"layout_optimization": False})
    stack.enter_context(patch.object(model, "call_img_backbone", lambda x: compiled(x)["feature_map"]))


def _training_forward(policy, batch):
    """RGB / absolute TCP / single gripper branch of ACTPolicy.forward (6d3e1bb9).

    Match the existing full L1 reduction, rotation decoding and VAE posterior.
    Keep the two detached log scalars on CUDA until the metrics are collected.
    """
    batch = policy.normalize_inputs(batch)
    batch["observation.images.rgb"] = torch.stack([batch[k] for k in policy.expected_image_keys], dim=-4)
    batch = policy.normalize_targets(batch)
    cat_batch_state(batch)
    cat_batch_action(batch)
    output, (mu, log_var) = policy.model(batch)
    actions = output["actions"]
    pose = decode_6d_action_head(actions[:, :, :9], num_robots=1)
    prediction = torch.cat((pose, actions[:, :, 9:]), dim=-1)
    l1 = F.l1_loss(prediction, batch["action"], reduction="mean")
    kl = (-0.5 * (1 + log_var - mu.pow(2) - log_var.exp())).sum(-1).mean()
    return {"l1_loss": l1.detach(), "loss": l1 + kl * policy.config.kl_weight,
            "kld_loss": kl.detach()}, prediction


class _Prefetch:
    """Move the next pinned batch on a copy stream while the current step runs."""

    def __init__(self, loader, policy, device):
        self.loader = loader
        self.device = device
        self.keys = (*policy.config.input_shapes, *policy.config.output_shapes, "is_pad")
        self.stream = torch.cuda.Stream(device=device)

    def __len__(self):
        return len(self.loader)

    def __getattr__(self, name):
        return getattr(self.loader, name)

    def _copy(self, batch):
        if batch is None:
            return None
        with torch.cuda.stream(self.stream):
            # The optional startup loss builds its mask from both fields.
            keys = (*self.keys, EPISODE_TICK) if EPISODE_TICK in batch else self.keys
            for key in keys:
                batch[key] = batch[key].to(self.device, non_blocking=True)
            return batch, self.stream.record_event(), keys

    def __iter__(self):
        current = torch.cuda.current_stream(self.device)
        batches = iter(self.loader)
        pending = self._copy(next(batches, None))
        fences = deque()
        try:
            while pending is not None:
                data, ready, keys = pending
                current.wait_event(ready)
                for key in keys:
                    data[key].record_stream(current)
                pending = self._copy(next(batches, None))
                # forward_pass still selects its keys in the policy's original order.
                yield data
                fences.append(current.record_event())
                if len(fences) > 2:
                    fences.popleft().synchronize()
        finally:
            self.stream.synchronize()
            current.synchronize()


@contextmanager
def optimized_training(policy, loader):
    cfg = policy.config
    if (type(policy) is not ACTPolicy or "forward" in vars(policy)
            or cfg.vision_backbone != "resnet18" or not policy.expected_image_keys
            or policy.expected_depth_keys or cfg.control_mode != ControlMode.TASK_SPACE
            or cfg.robot_mode != RobotMode.SINGLE_ROBOT_GRIPPER or not cfg.use_vae
            or cfg.use_success_detector):
        raise ValueError("Optimized ACT requires the standard capstone RGB policy. Use --training-mode original.")
    device = next(policy.parameters()).device
    if device.type != "cuda" or torch.backends.cuda.matmul.allow_tf32 or any(
            p.dtype != torch.float32 for p in policy.parameters()):
        raise ValueError("Optimized ACT requires CUDA FP32 with matmul TF32 disabled.")

    epsilon = torch.tensor([1e-8], dtype=torch.float32, device=device)

    def normalize_vector(v):
        magnitude = torch.max(torch.sqrt(v.pow(2).sum(1)), epsilon)
        return v / magnitude.view(v.shape[0], 1).expand(v.shape[0], v.shape[1])

    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, _compiler_environment()))
        data = stack.enter_context(mapped_loader(loader))
        for norm in (policy.normalize_inputs, policy.normalize_targets):
            stack.enter_context(patch.object(norm, "forward", _normalizer(norm)))
        stack.enter_context(patch.object(TorchRotMatFunc, "normalize_vector", staticmethod(normalize_vector)))
        stack.enter_context(patch.object(policy, "forward", lambda batch: _training_forward(policy, batch)))
        _compile_backbone(stack, policy.model)
        yield _Prefetch(data, policy, device)
