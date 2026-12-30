"""Opt-in v7. Soft state prediction with a direct, causal path into ACT."""
from math import log

import torch
from torch import nn
from torch.nn import functional as F

from .task_history import DIM, LAGS, WIDTH
from .task_labels import STAGES

FORMAT = "act-task-context-v7-1"
K = len(STAGES)
LOSS = {"stage": 0.001, "progress": 0.001, "done": 0.0005, "done_positive": 20.0}


class TaskContext(nn.Module):
    def __init__(self, channels):
        super().__init__()
        self.history = nn.Sequential(nn.Linear(WIDTH, 128), nn.LayerNorm(128), nn.SiLU())
        self.images = nn.Sequential(nn.LayerNorm(channels * 2), nn.Linear(channels * 2, 64), nn.SiLU())
        self.state = nn.Sequential(nn.LayerNorm(channels), nn.Linear(channels, 64), nn.SiLU())
        self.predict = nn.Sequential(nn.Linear(256, 128), nn.LayerNorm(128), nn.SiLU(),
                                     nn.Linear(128, 2*K+1))
        self.to_state = nn.Linear(2*K+1, channels, bias=False)
        nn.init.uniform_(self.to_state.weight, -0.01, 0.01)
        self.pending = self.last = None

    def set_history(self, array):
        weight = self.to_state.weight
        x = torch.as_tensor(array, device=weight.device, dtype=weight.dtype)
        if x.ndim != 3 or x.shape[1:] != (len(LAGS), DIM):
            raise ValueError("invalid task history shape")
        self.pending = x.flatten(1)

    def forward(self, tokens):
        x, self.pending = self.pending, None
        if tokens.shape[0] != 100 or x is None or len(x) != tokens.size(1):
            raise ValueError("v7 requires fresh history per ACT forward")
        # No CVAE token. Auxiliary gradients cannot change the shared RGB or v3 heads.
        cams = tokens[2:].detach().transpose(0, 1).reshape(len(x), 7, 2, 7, -1)
        vision = self.images(cams.mean((1, 3)).flatten(1))
        fused = torch.cat((self.history(x), self.state(tokens[1].detach()), vision), dim=1)
        stage, local, end = self.predict(fused).split([K, K, 1], dim=-1)
        prob = stage.softmax(-1)
        conf = (1 + (prob * stage.log_softmax(-1)).sum(-1, keepdim=True) / log(K)).clamp(0, 1)
        progress = local.sigmoid()
        self.last = (stage, progress, end[:, 0], conf[:, 0])
        # Soft phase mixture. Uncertain states attenuate the new token contribution.
        condition = torch.cat((prob, prob * progress, prob[:, -1:] * end.sigmoid()), dim=-1)
        return self.to_state(condition * conf)

    def inject(self, _encoder, args):
        tokens, = args
        state = tokens[1:2] + self(tokens).unsqueeze(0)
        return (torch.cat((tokens[:1], state, tokens[2:])),)


def install_context(policy):
    model = policy.model
    if (not hasattr(model, "handle_guidance") or hasattr(model, "task_context")
            or hasattr(model, "gripper_clock")):
        raise ValueError("v7 requires the v3 guidance hook alone")
    weight = model.encoder_img_feat_input_proj.weight
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(0)
        ctx = TaskContext(weight.shape[0]).to(weight)
    model.add_module("task_context", ctx.train(model.training))
    model.encoder.register_forward_pre_hook(ctx.inject)
    return ctx


def task_losses(last, targets):
    scores, local, end, confidence = last
    index, progress, weight, progress_weight, done = targets.unbind(dim=1)
    ids = index.long()
    phase = (F.cross_entropy(scores, ids, reduction="none") * weight).mean()
    position = local.gather(1, ids[:, None]).squeeze(1)
    advance = (F.smooth_l1_loss(position, progress, reduction="none", beta=0.1) * progress_weight).mean()
    finish = (F.binary_cross_entropy_with_logits(end, done, reduction="none")
              * (1 + (LOSS["done_positive"]-1)*done) * weight).mean()
    aux = LOSS["stage"]*phase + LOSS["progress"]*advance + LOSS["done"]*finish
    return aux, (phase.detach(), advance.detach(), finish.detach(), confidence.detach().mean())


def diagnostics(per_episode, teacher):
    """Open-loop estimates, with recorded history. Never interpret completion as physical success."""
    import numpy as np
    observations = []
    backwards = 0
    for ep, predictions in per_episode.items():
        keep = teacher["episode"] == ep
        if len(predictions) != keep.sum() or not np.isfinite(predictions).all():
            raise ValueError("Invalid v7 validation sequence")
        stage = predictions[:, :K].argmax(axis=1)
        backwards += int((np.diff(stage) < 0).sum())
        truth = teacher["stage"][keep].astype(int)
        progress = predictions[np.arange(len(stage)), K+truth]
        observations.append(np.column_stack((stage, truth, abs(progress-teacher["progress"][keep]),
                            teacher["progress_weight"][keep], predictions[:, -2] >= 0,
                            teacher["done"][keep], predictions[:, -1])))
    pred, target, err, weights, end, done, confidence = np.concatenate(observations).T
    both = (end*done).sum()
    return dict(stage_accuracy=float((pred == target).mean()), backward_switches=backwards,
                recall={name: float((pred[target == i] == i).mean())
                        for i, name in enumerate(STAGES) if (target == i).any()},
                true_stage_progress_mae=float(np.average(err, weights=weights)),
                mean_confidence=float(confidence.mean()),
                done_precision=float(both/max(end.sum(), 1)), done_recall=float(both/max(done.sum(), 1)))
