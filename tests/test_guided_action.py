"""CPU checks for the opt-in guidance and supervision, independent of robot clients."""

from types import SimpleNamespace
import unittest

try:
    import torch
    from torch import nn
except ModuleNotFoundError as error:
    raise unittest.SkipTest("Use the ACT PyTorch environment") from error

from scripts.act.guided_action import CAMERAS, HandleGuidance, guidance_losses, install_guidance


def fixture():
    model = nn.Module()
    model.config = SimpleNamespace(input_shapes={key: [3, 224, 224] for key in CAMERAS})
    model.encoder = nn.Identity()
    model.encoder_img_feat_input_proj = nn.Conv2d(16, 8, 1)
    model.use_input_state = model.use_image = True
    model.use_depth = False
    return SimpleNamespace(expected_image_keys=CAMERAS.copy(), model=model)


class GuidedActionTest(unittest.TestCase):
    def test_isolated_installation_and_strict_load(self):
        policy, plain = fixture(), fixture()
        rng = torch.get_rng_state()
        guide = install_guidance(policy)
        self.assertTrue(torch.equal(rng, torch.get_rng_state()))
        self.assertFalse(hasattr(plain.model, "handle_guidance"))
        with self.assertRaises(ValueError):
            install_guidance(policy)
        with self.assertRaises(RuntimeError):
            plain.model.load_state_dict(policy.model.state_dict())
        install_guidance(plain)
        plain.model.load_state_dict(policy.model.state_dict())
        self.assertIs(policy.model.handle_guidance, guide)
        wrong_order = fixture()
        wrong_order.expected_image_keys.reverse()
        with self.assertRaises(ValueError):
            install_guidance(wrong_order)
        with self.assertRaises(ValueError):
            policy.model.encoder(torch.rand(51, 2, 8))

    def test_estimates_ignore_latent_and_other_camera(self):
        policy = fixture()
        guide = install_guidance(policy)
        tokens = torch.randn(100, 2, 8, requires_grad=True)
        result = policy.model.encoder(tokens)
        estimate = guide.last
        torch.testing.assert_close(result[:1], tokens[:1])
        torch.testing.assert_close(result[2:], tokens[2:])
        torch.testing.assert_close(result[1] - tokens[1], guide.condition(estimate))
        grad, = torch.autograd.grad(result[1].sum(), tokens)
        image_grad = grad[2:].reshape(7, 14, 2, 8)
        self.assertEqual(grad[0].count_nonzero(), 0)
        self.assertEqual(image_grad[:, :7].count_nonzero(), 0)
        self.assertGreater(image_grad[:, 7:].abs().sum(), 0)
        altered = tokens.detach().clone()
        altered[:2] = 10
        altered[2:].view(7, 14, 2, 8)[:, :7] = 10
        policy.model.encoder(altered)
        torch.testing.assert_close(guide.last, estimate, atol=0, rtol=0)

    def test_independent_gates_and_loss_masks(self):
        guide = HandleGuidance(4)
        with torch.no_grad():
            guide.to_state.weight.copy_(torch.eye(4))
        point = torch.tensor([[.75, .25, .1, -.1, 100., -100.]])
        torch.testing.assert_close(guide.condition(point), torch.tensor([[.25, -.25, 0., 0.]]))
        point[:, 4:] *= -1
        torch.testing.assert_close(guide.condition(point), torch.tensor([[0., 0., .1, -.1]]))
        estimate = torch.zeros((2, 6), requires_grad=True)
        labels = torch.ones_like(estimate)
        full = guidance_losses(estimate, labels)
        labels[:, 4:] = torch.tensor([[.5, .25], [0., 0.]])
        uv, delta, confidence = guidance_losses(estimate, labels)
        torch.testing.assert_close(uv, full[0] * .5)
        torch.testing.assert_close(delta, full[1] * .25)
        (uv + delta + confidence).backward()
        self.assertEqual(estimate.grad[1, :4].count_nonzero(), 0)
        self.assertEqual(estimate.grad[1, 4:].count_nonzero(), 2)
        labels.zero_()
        uv, delta, confidence = guidance_losses(estimate, labels)
        self.assertEqual((uv + delta).item(), 0)
        self.assertTrue(confidence.isfinite())
