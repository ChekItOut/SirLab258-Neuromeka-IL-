"""Offline checks for the two opt-in gripper ablations."""
import unittest
from types import SimpleNamespace

import numpy as np
import torch
from torch import nn

from scripts.act.gripper_features import elapsed_seconds, install_clock, transition_loss


class CommandFeaturesTest(unittest.TestCase):
    def test_only_previous_changed_writes(self):
        obs = 1000000. + np.array([0., .032, .068, .101, .140, .179])
        writes = obs + .002
        age = elapsed_seconds(obs, writes, [1, 0, 0, 0, 1, 1])
        np.testing.assert_allclose(age, [-1, -1, .034, .067, .106, .037], atol=1e-7)
        # Changing the label at the current tick cannot change that tick's input.
        later = elapsed_seconds(obs, writes, [1, 0, 0, 0, 0, 0])
        np.testing.assert_array_equal(later[:5], age[:5])
        self.assertAlmostEqual(later[5], .145)
        np.testing.assert_array_equal(elapsed_seconds(obs, writes, [1] * 6), [-1] * 6)

    def test_invalid_timing(self):
        for done in (0., 2., np.nan):
            with self.assertRaises(ValueError):
                elapsed_seconds([1., 2.], [done, 2.1], [0, 0])

    def test_clock_is_additive_and_strictly_loadable(self):
        def make():
            model = nn.Module()
            model.encoder = nn.Identity()
            model.encoder_img_feat_input_proj = nn.Linear(2, 5)
            model.handle_guidance = nn.Identity()
            return SimpleNamespace(model=model)
        policy = make()
        rng = torch.get_rng_state()
        clock = install_clock(policy)
        self.assertTrue(torch.equal(rng, torch.get_rng_state()))
        x = torch.randn(100, 2, 5)
        clock.set_elapsed([-1., .2])
        torch.testing.assert_close(policy.model.encoder(x), x)
        clock.to_state.weight.data.fill_(1.)
        out = policy.model.encoder(x)
        self.assertTrue(torch.equal(out[:, 0], x[:, 0]))
        self.assertTrue(torch.equal(out[2:], x[2:]))
        self.assertTrue(torch.all(out[1, 1] > x[1, 1]))
        second = make()
        install_clock(second).set_elapsed([-1., .2])
        second.model.load_state_dict(policy.model.state_dict(), strict=True)
        torch.testing.assert_close(second.model.encoder(x), out)

    def test_slot_zero_inner_transition_and_padding(self):
        y = torch.zeros(3, 20, 1)
        y[1, 4:] = 1
        y[2, 19:] = 1
        pad = torch.zeros(3, 20, dtype=torch.bool)
        pad[2, 19] = True
        batch = {"action.gripper_command": y, "is_pad": pad,
                 "observation.prev_gripper_command": torch.tensor([[1.], [0.], [0.]])}
        pred = torch.full((3, 20, 13), 0.25, requires_grad=True)
        loss, count = transition_loss(pred, batch)
        self.assertEqual(int(count), 2)
        loss.backward()
        expected = torch.zeros_like(pred)
        expected[0, :2, -1] = torch.tensor([1., .5])
        expected[1, 3:6, -1] = torch.tensor([.5, -1., -.5])
        torch.testing.assert_close(pred.grad * 3 * 20 * 13, expected)
        y.zero_()
        batch["observation.prev_gripper_command"].zero_()
        self.assertEqual(float(transition_loss(pred, batch)[0].detach()), 0.)
