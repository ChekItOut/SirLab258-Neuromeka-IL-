"""Optional supervision of recorded TCP XYZ on the first ticks of each episode."""

from bisect import bisect_right

import torch
from torch.utils.data import DataLoader, Dataset

XYZ = "action.end_pos"
EPISODE_TICK = "episode_start_tick"
STARTUP_TICKS = 10
STARTUP_WEIGHT = 0.02


class _EpisodeTimeDataset(Dataset):
    def __init__(self, dataset):
        self.dataset = dataset
        self.start_indices = dataset.start_indices.tolist()
        self.camera_names = dataset.camera_names

    def __len__(self):
        return len(self.dataset)

    def __getitem__(self, index):
        sample = self.dataset[index]
        episode = bisect_right(self.start_indices, index) - 1
        sample[EPISODE_TICK] = index - self.start_indices[episode]
        return sample


def with_episode_time(loader):
    # Retain the official sampler, batch sampler and RNG. Only add sample metadata.
    return DataLoader(_EpisodeTimeDataset(loader.dataset), batch_sampler=loader.batch_sampler,
                      num_workers=loader.num_workers, pin_memory=loader.pin_memory,
                      prefetch_factor=loader.prefetch_factor, generator=loader.generator)


def startup_mask(start_tick, is_pad):
    chunk_tick = torch.arange(is_pad.shape[1], device=start_tick.device)
    return (start_tick[:, None] + chunk_tick < STARTUP_TICKS) & ~is_pad


def with_startup_loss(forward_pass, data, policy, weight=STARTUP_WEIGHT):
    """Add normalized XYZ L1 to the original posterior loss and return its original predictions."""
    losses, prediction = forward_pass(data, policy)
    mask = startup_mask(data[EPISODE_TICK], data["is_pad"])
    targets = int(mask.sum())
    if targets:
        # Official ACT leaves normalized XYZ in the first three output channels.
        mask = mask.to(prediction.device)
        truth = policy.normalize_targets({XYZ: data[XYZ].to(prediction.device)})[XYZ]
        abs_xyz = (prediction[..., :3] - truth).abs()
        xyz_l1 = torch.where(mask[..., None], abs_xyz, 0.0).sum() / (3 * targets)
        weighted = weight * xyz_l1
        losses["loss"] = losses["loss"] + weighted
        l1_value = float(xyz_l1.detach())
        losses.update(startup_l1=l1_value, startup_weighted=weight * l1_value)
    else:
        losses.update(startup_l1=0.0, startup_weighted=0.0)
    losses.update(startup_targets=targets, startup_active=int(targets > 0))
    return losses, prediction
