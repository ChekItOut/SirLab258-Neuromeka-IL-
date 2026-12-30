"""v8 reference lookup uses predicted task state and a different training path."""
import unittest
import torch
from torch import nn
from types import SimpleNamespace

from scripts.act.path_reference import GRID, PathReference, install_reference, training_routes
from scripts.act.task_context import K, install_context
from scripts.act.task_history import DIM, LAGS
from scripts.act.guided_action import CAMERAS, install_guidance


class PathTest(unittest.TestCase):
    def test_structured_mask(self):
        row, same = training_routes(torch.arange(128), torch.ones(128))
        self.assertEqual(int((row < 0).sum()), 16)
        self.assertEqual(int(same.sum()), 80)
        self.assertEqual(int(((row >= 0) & ~same).sum()), 32)

    def test_route_fallback_uncertainty_and_interpolation(self):
        ref = PathReference(2)
        with torch.no_grad():
            ref.motion.weight.zero_()
            ref.motion.weight[0, 0] = 1
            ref.waypoint.weight.zero_()
            ref.waypoint.weight[1, 0] = 1
            ref.paths[0, 2, :, 0] = 1
            ref.paths[0, 2, :, 4] = torch.arange(GRID)*.001
            ref.paths[0, 2, :, 19] = .65
        def forward(idx=0, align=True, score=1., mismatch=0.):
            ref.set_route([idx], [align])
            ref.xyz = torch.tensor([[mismatch, 0., 0.]])
            logits = torch.zeros(1, K)
            logits[0, 2] = 100.
            return ref((logits, torch.full_like(logits, .265625), torch.zeros(1),
                        torch.tensor([score])))
        torch.testing.assert_close(forward(), torch.tensor([[.085, .20]]))
        torch.testing.assert_close(forward(align=False), torch.tensor([[.085, 0.]]))
        torch.testing.assert_close(forward(mismatch=.10), torch.tensor([[.0425, .1]]))
        for empty in (forward(idx=-1), forward(idx=1), forward(score=0.)):
            torch.testing.assert_close(empty, torch.zeros_like(empty))

    def test_hook_and_checkpoint(self):
        def policy():
            m = nn.Module()
            m.encoder = nn.Identity()
            m.encoder_img_feat_input_proj = nn.Linear(1, 8)
            m.use_input_state = m.use_image = True
            m.use_depth = False
            m.config = SimpleNamespace(input_shapes={k: [3,224,224] for k in CAMERAS})
            p = SimpleNamespace(model=m, expected_image_keys=CAMERAS)
            install_guidance(p)
            install_context(p)
            return p

        p = policy()
        tokens = torch.randn(100, 2, 8)
        history = torch.zeros(2,len(LAGS),DIM)
        p.model.task_context.set_history(history)
        old = p.model.encoder(tokens)
        rng = torch.get_rng_state()
        ref = install_reference(p)
        self.assertTrue(torch.equal(torch.get_rng_state(), rng))
        ref.paths[1, ..., 0] = 1
        ref.paths[1, ..., 4] = .01
        ref.paths[1, ..., 19] = .8

        def run(model, x):
            model.path_reference.set_route([1, -1], [True, False])
            model.task_context.set_history(history)
            return model.encoder(x)

        result = run(p.model, tokens)
        torch.testing.assert_close(result[:,1], old[:,1])
        self.assertGreater(float((result[1,0]-old[1,0]).abs().sum().detach()),0)
        perturbed = tokens.clone()
        perturbed[0] += 50.
        torch.testing.assert_close(result[1:], run(p.model, perturbed)[1:])
        result[1].sum().backward()
        for layer in (ref.motion, ref.waypoint):
            self.assertGreater(float(layer.weight.grad.norm()), 0.)
        p.model.task_context.set_history(history)
        with self.assertRaises(ValueError):
            p.model.encoder(tokens)
        another = policy()
        install_reference(another)
        another.model.load_state_dict(p.model.state_dict(), strict=True)
        torch.testing.assert_close(result, run(another.model, tokens))
