"""No robot or dataset required. Exercise the opt-in V9 hook and metric loss contract."""
from types import SimpleNamespace
import unittest

import torch
from torch import nn

from scripts.act.grasp_refinement import GraspRefinement, grasp_losses, install_grasp
from scripts.act.guided_action import CAMERAS, install_guidance
from scripts.act.task_history import LAGS, DIM
from scripts.act.task_context import install_context
from scripts.act.path_reference import install_reference


class GraspTest(unittest.TestCase):
    def policy(self):
        model = nn.Module()
        model.encoder = nn.Identity()
        model.encoder_img_feat_input_proj = nn.Linear(1, 8)
        model.use_input_state = model.use_image = True
        model.use_depth = False
        model.config = SimpleNamespace(input_shapes={k: [3,224,224] for k in CAMERAS})
        p = SimpleNamespace(model=model, expected_image_keys=CAMERAS)
        install_guidance(p)
        install_context(p)
        install_reference(p)
        return p

    def test_causal_condition_and_strict_load(self):
        policy = self.policy()
        rng = torch.get_rng_state()
        head = install_grasp(policy)
        self.assertTrue(torch.equal(torch.get_rng_state(), rng))
        with self.assertRaises(ValueError):
            install_grasp(policy)
        tokens = torch.randn(100, 3, 8)
        history = torch.randn(3,len(LAGS),DIM)
        def apply(m, x):
            m.task_context.set_history(history)
            m.path_reference.set_route([0, 2, -1], [True, False, False])
            return m.encoder(x)
        result = apply(policy.model, tokens)
        goal = head.last
        other = tokens.clone()
        other[0] += 1000.
        torch.testing.assert_close(result[1:], apply(policy.model, other)[1:])
        torch.testing.assert_close(goal, head.last)
        result[1].sum().backward()
        for m in (head.goal[-1], head.to_state):
            self.assertGreater(float(m.weight.grad.norm()), 0.)
        new = self.policy()
        install_grasp(new)
        new.model.load_state_dict(policy.model.state_dict(), strict=True)
        torch.testing.assert_close(result, apply(new.model, tokens))
        with self.assertRaises(ValueError):
            new.model.encoder(tokens)

    def test_masks_units_and_rotations(self):
        head = GraspRefinement(8)
        head.last = torch.tensor([[.03, -.01, .07, 1.,0.,0.,0.,1.,0.]])
        pos = torch.tensor([.87, -.23, .53]).expand(1,20,3).clone()
        pos[:, :6, 0] -= torch.arange(6, 0, -1) * .003
        info = dict(mean=torch.tensor([.55,.13,.60]), std=torch.tensor([.14,.30,.08]))
        data = {"is_pad": torch.zeros(1,20,dtype=torch.bool), "action.end_pos":pos,
                "action.end_ori":torch.eye(3).flatten().expand(1,20,9)}
        data["is_pad"][:, 18:] = True
        labels = torch.zeros(1,52)
        labels[:, :3], labels[:, 3], labels[:, 4:6] = head.last[:, :3], 1., pos[:,7,:2]
        labels[:, 6:14], labels[:, 32:46], labels[:, 46:] = 1., 1., head.last[:, 3:]
        pred = torch.zeros(1,20,13)
        pred[:, :, :3] = (pos-info["mean"]) / (info["std"] + 1e-8)
        pred[:, :, 3:12] = data['action.end_ori']
        pred[:, 18:] = 1000.
        def losses():
            return grasp_losses(head, pred, labels, data, info)
        self.assertLess(float(losses()[0]), 1.e-9)
        pred[:, 3, 1] += .01
        pred[:, 10, 0] += .01
        pred[:, 10, 4] += .003
        pred.requires_grad_()
        main, values = losses()
        self.assertTrue(all(v > 0 for v in values[2:]))
        main.backward()
        self.assertTrue(torch.isfinite(pred.grad).all())
        self.assertEqual(float(pred.grad[:,18:].abs().sum()), 0.)
        self.assertEqual(float(pred.grad[...,12].abs().sum()), 0.)
        labels.zero_()
        self.assertEqual(float(losses()[0].detach()), 0.)
