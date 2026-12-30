"""Residuals must reconstruct the absolute pose before the existing ACT loss and ensembling."""
from types import SimpleNamespace
import unittest

import torch
from torch import nn

from scripts.act.pose_residual import POS_UNIT, ROT_UNIT, K, as_columns, as_rotation, compose, install_residual


class PoseTests(unittest.TestCase):
    def setUp(self):
        self.R = torch.tensor([[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]])
        self.S = torch.tensor([[1., 0., 0.], [0., 0., -1.], [0., 1., 0.]])
        self.mean = torch.tensor([.5, .2, .65])
        self.std = torch.tensor([.14, .34, .08])

    def policy(self):
        model = nn.Module()
        model.action_head = nn.Linear(4, 10)
        nn.init.zeros_(model.action_head.weight)
        nn.init.zeros_(model.action_head.bias)
        model.path_reference = nn.Module()
        model.path_reference.phase = torch.arange(K)
        stats = SimpleNamespace(buffer_action_end_pos=dict(mean=self.mean, std=self.std))
        return SimpleNamespace(model=model, normalize_targets=stats)

    def test_compose_in_local_frame_and_backprop(self):
        raw = torch.zeros(2, 20, 10)
        raw[..., :3] = torch.tensor([.2, 0., -.3])/POS_UNIT
        raw[..., 3:9] = as_columns(self.S - torch.eye(3))/ROT_UNIT
        raw[..., 9] = -.75
        raw.requires_grad_()
        result = compose(raw, self.mean, self.R, self.mean, self.std, as_columns(torch.eye(3)))
        torch.testing.assert_close((result[..., :3]*self.std)[0, 0], torch.tensor([.2, 0., -.3]))
        torch.testing.assert_close(as_rotation(result[0, 0, 3:9]), self.R @ self.S)
        self.assertTrue(torch.equal(result[..., 9], raw[..., 9]))
        (result * torch.arange(1, 11)).sum().backward()
        self.assertTrue(torch.isfinite(raw.grad).all() and torch.all(raw.grad.abs() > 0))

    def test_interpolation_and_missing_route_after_strict_load(self):
        first = self.policy()
        res = install_residual(first)
        res.increments[7, 3, :2, :, 3:] = as_columns(self.S - torch.eye(3))
        res.increments[7, 3, 1, :, 0] = .02
        p = self.policy()
        loaded = install_residual(p)
        p.model.load_state_dict(first.model.state_dict(), strict=True)
        ref = p.model.path_reference
        weights = torch.zeros(2, K)
        weights[0, 3] = 1.
        ref.residual_lookup = (self.mean.expand(2, -1), torch.tensor([[7], [7]]),
                               weights.long()*0, torch.full_like(weights, .25), weights)
        loaded.set_rotation(self.R.expand(2, -1, -1))
        result = p.model.action_head(torch.zeros(2, 20, 4))
        torch.testing.assert_close(result[:, 0, 0]*self.std[0], torch.tensor([.005, 0.]))
        torch.testing.assert_close(as_rotation(result[:, -1, 3:9]), torch.stack([self.R @ self.S, self.R]))
        self.assertIsNone(ref.residual_lookup)
        self.assertIsNone(loaded.rotation)
        with self.assertRaises(ValueError):
            p.model.action_head(torch.zeros(2, 20, 4))

    def test_reject_bad_shape_and_double_install(self):
        p = self.policy()
        residual = install_residual(p)
        with self.assertRaises(ValueError):
            residual.set_rotation(torch.ones(2, 9))
        with self.assertRaises(ValueError):
            install_residual(p)
        self.assertFalse(any(True for _ in residual.parameters()))
