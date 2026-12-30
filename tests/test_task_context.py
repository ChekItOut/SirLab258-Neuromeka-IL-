"""Offline v7 contract tests using synthetic episodes and the v3 encoder hook."""

from types import SimpleNamespace
import unittest

import numpy as np
import torch
from torch import nn

from scripts.act.guided_action import CAMERAS, install_guidance
from scripts.act.task_context import K, install_context, task_losses
from scripts.act.task_history import DIM, LAGS, OnlineHistory, episode_history


def episode(n=427):
    rng = np.random.default_rng(41)
    xyz = rng.uniform(.30, .35, (n, 3)).astype(np.float32)
    gripper = np.ones((n, 1), np.float32)
    gripper[29:392] = 0
    return {
        "observation.qpos": rng.normal(size=(n, 6)).astype(np.float32),
        "observation.qvel": rng.normal(size=(n, 6)).astype(np.float32),
        "observation.end_position": xyz,
        "observation.prev_gripper_command": np.vstack(([1.], gripper[:-1])).astype(np.float32),
        "action.end_pos": xyz + np.float32(.001),
        "action.gripper_command": gripper,
    }


class HistoryTest(unittest.TestCase):
    def test_online_replays_offline_through_rollover_and_reset(self):
        data = episode()
        offline = episode_history(data)
        history = OnlineHistory()
        self.assertFalse(history.features().any())
        online = []
        for t in range(len(offline)):
            history.observe(np.rad2deg(data["observation.qpos"][t].astype(float)),
                            np.rad2deg(data["observation.qvel"][t].astype(float)),
                            1000 * data["observation.end_position"][t].astype(float))
            history.command(1000 * data["action.end_pos"][t].astype(float))
            history.gripper(data["action.gripper_command"][t, 0])
            online.append(history.features()[0])
        np.testing.assert_array_equal(online, offline)
        for index, lag in enumerate(LAGS):
            self.assertFalse(offline[:lag, index].any())
            np.testing.assert_array_equal(offline[lag:, index, -1], 1)
        np.testing.assert_array_equal(offline[:, 0, -2], data["observation.prev_gripper_command"][:, 0])
        np.testing.assert_array_equal(offline[0, 0, 18:21], 0)
        np.testing.assert_allclose(offline[1, 0, 18:21],
                                   (data["action.end_pos"][0] - data["observation.end_position"][1]) * 50)
        history.gripper(0)
        history.reset()
        self.assertFalse(history.features().any())
        history.observe(np.zeros(6), np.zeros(6), [120, 230, 430])
        self.assertEqual(history.features()[0, 0, -2], 1)
        np.testing.assert_array_equal(history.features()[0, 0, 18:21], 0)
        with self.assertRaises(ValueError):
            history.gripper(2)
        with self.assertRaises(ValueError):
            history.observe(np.zeros(6), np.zeros(6), [0, np.nan, 0])

    def test_current_action_and_future_observations_do_not_change_history(self):
        data = episode()
        before = episode_history(data)
        t = 375
        for key, values in data.items():
            start = t if key.startswith("action.") else t + 1
            values[start:] += .01
        after = episode_history(data)
        np.testing.assert_array_equal(before[:t+1], after[:t+1])
        np.testing.assert_array_equal(before[:t+1], episode_history(data, limit=t+1))
        self.assertFalse(np.array_equal(before[t+1], after[t+1]))


def guided_policy():
    model = nn.Module()
    model.encoder = nn.Identity()
    model.encoder_img_feat_input_proj = nn.Linear(2, 16)
    model.use_input_state = model.use_image = True
    model.use_depth = False
    model.config = SimpleNamespace(input_shapes={key: [3, 224, 224] for key in CAMERAS})
    policy = SimpleNamespace(model=model, expected_image_keys=CAMERAS)
    install_guidance(policy)
    return policy


class ContextTest(unittest.TestCase):
    def setUp(self):
        self.policy = guided_policy()
        self.model = self.policy.model
        self.tokens = torch.randn(100, 3, 16, generator=torch.Generator().manual_seed(8))
        self.history = episode_history(episode())[[0, 150, 426]]

    def test_cvae_independence_freshness_and_strict_reload(self):
        self.model.eval()
        rng = torch.get_rng_state()
        ctx = install_context(self.policy)
        self.assertFalse(ctx.training)
        self.assertTrue(torch.equal(rng, torch.get_rng_state()))
        with self.assertRaises(ValueError):
            install_context(self.policy)
        with self.assertRaises(ValueError):
            ctx.set_history(np.zeros((3, len(LAGS), DIM + 1)))
        ctx.set_history(self.history)
        out = self.model.encoder(self.tokens)
        last = ctx.last
        with self.assertRaises(ValueError):
            self.model.encoder(self.tokens)
        changed = self.tokens.clone()
        changed[0] += 100
        ctx.set_history(self.history)
        out2 = self.model.encoder(changed)
        torch.testing.assert_close(out2[1:], out[1:])
        torch.testing.assert_close(out2[0], changed[0])
        torch.testing.assert_close(out2[2:], changed[2:])
        torch.testing.assert_close(ctx.last, last)
        second = guided_policy()
        install_context(second).set_history(self.history)
        second.model.load_state_dict(self.model.state_dict(), strict=True)
        torch.testing.assert_close(second.model.encoder(self.tokens), out)

    def test_action_state_backpropagates_to_task_predictor(self):
        guided = self.model.encoder(self.tokens)
        ctx = install_context(self.policy)
        ctx.set_history(self.history)
        out = self.model.encoder(self.tokens)
        self.assertFalse(torch.equal(out[1], guided[1]))
        out[1].square().mean().backward()
        for module in (ctx.to_state, ctx.history, ctx.predict, ctx.images, ctx.state,
                       self.model.handle_guidance.to_state):
            grad = next(module.parameters()).grad
            self.assertTrue(torch.isfinite(grad).all())
            self.assertGreater(float(grad.abs().sum()), 0)

    def test_masked_task_losses_and_isolation_from_shared_inputs(self):
        ctx = install_context(self.policy)
        ctx.set_history(self.history)
        self.model.encoder(self.tokens.requires_grad_())
        targets = torch.tensor([[0, .05, 1., 1., 0.], [4, .8, .5, 0., 0.], [K-1, 1., 1., 1., 1.]])
        loss, metrics = task_losses(ctx.last, targets)
        self.assertTrue(torch.isfinite(torch.stack((loss, *metrics))).all())
        self.assertGreater(loss.item(), 0.)
        masked = targets.clone()
        masked[:, 2:4] = 0
        self.assertEqual(task_losses(ctx.last, masked)[0].item(), 0.)
        loss.backward()
        self.assertIsNone(self.tokens.grad)
        self.assertTrue(all(p.grad is None for p in self.model.handle_guidance.parameters()))
        self.assertIsNone(ctx.to_state.weight.grad)
        self.assertGreater(ctx.predict[-1].weight.grad.abs().sum().item(), 0.)
