"""Read immutable, contiguous ACT episodes through file-backed NumPy arrays."""

from contextlib import contextmanager
from copy import copy
import os
from types import FunctionType, SimpleNamespace

import h5py
import numpy as np

from nrmk_il.dataset.imitation_dataset import ImageLoadDataset

from .startup_loss import _EpisodeTimeDataset


def _unsupported(reason):
    raise ValueError(f"ACT memory mapping requires {reason}. Use --training-mode original.")


class _Array:
    def __init__(self, data):
        self.data = data

    def __getitem__(self, index):
        # h5py returns writable copies. PyTorch must never write into the mapping.
        return self.data[index].copy()


class _Episode(dict):
    def close(self):
        # The mapping belongs to the loader context, not the individual sample.
        pass


class _MappedSamples:
    def __init__(self, dataset, episodes):
        self.dataset = dataset

        def read_episode(path, mode):
            if mode != "r":
                _unsupported("read-only access")
            return episodes[path]

        # Give just this copy of the pinned sample function a private h5py lookup.
        # The upstream transforms and other dataset instances remain unchanged.
        sample = ImageLoadDataset.__getitem__
        namespace = dict(sample.__globals__, h5py=SimpleNamespace(File=read_episode))
        self.read = FunctionType(sample.__code__, namespace, sample.__name__,
                                 sample.__defaults__, sample.__closure__)

    def __getitem__(self, index):
        return self.read(self.dataset, index)


def _map_episode(path):
    episode = _Episode()
    with h5py.File(path, "r") as file:
        buffer = np.memmap(path, dtype=np.uint8, mode="r")
        for key in file:
            if not isinstance(file.get(key, getlink=True), h5py.HardLink):
                _unsupported(f"local datasets without external or soft links ({path}, {key})")
            data = file[key]
            if (not isinstance(data, h5py.Dataset) or data.is_virtual or data.external
                    or data.id.get_create_plist().get_layout() != h5py.h5d.CONTIGUOUS
                    or data.dtype.kind not in "buif" or not data.dtype.isnative):
                _unsupported(f"contiguous, uncompressed native numeric datasets ({path}, {key})")
            offset = data.id.get_offset()
            if (offset is None or data.id.get_storage_size() != data.nbytes
                    or offset + data.nbytes > buffer.nbytes):
                _unsupported(f"fully allocated data within the episode file ({path}, {key})")
            episode[key] = _Array(np.ndarray(data.shape, dtype=data.dtype, buffer=buffer, offset=offset))
    return episode


@contextmanager
def mapped_loader(loader):
    """Use the official sampler, augmentation and collation with read-only episode maps.

    Enter before iterating the loader. Linux fork workers inherit the same file-backed
    pages. All HDF5 handles are closed before the workers start.
    """
    outer = loader.dataset
    dataset = outer.dataset if isinstance(outer, _EpisodeTimeDataset) else outer
    if type(dataset) is not ImageLoadDataset or hasattr(outer, "__getitems__"):
        _unsupported("the standard Neuromeka ImageLoadDataset")
    if loader.batch_sampler is None:
        _unsupported("automatic batching")
    if loader.persistent_workers and loader._iterator is not None:
        _unsupported("a fresh loader before starting persistent workers")

    episodes = {}
    for episode_id in dataset.episode_ids:
        path = os.path.join(dataset.dataset_dir, f"{episode_id}.h5")
        episodes[path] = _map_episode(path)

    samples = _MappedSamples(dataset, episodes)
    if outer is not dataset:
        # Preserve the wrapper's episode tick calculation without changing its source.
        wrapped = copy(outer)
        wrapped.dataset = samples
        samples = wrapped

    # PyTorch's optional batched fetch hook is local to this dataset instance.
    def fetch_batch(indices):
        return [samples[index] for index in indices]

    outer.__getitems__ = fetch_batch
    try:
        yield loader
    finally:
        del outer.__getitems__
        if loader.persistent_workers:
            # A subsequent iteration outside this context needs the original reader.
            loader._iterator = None
        episodes.clear()
