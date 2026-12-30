"""Causal v8 route selection. No model load, controller, or devices."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import h5py
import numpy as np

from scripts.act.reference_route import CAMERA, DIM, build_keys, same_layout, select


def shelf(u=92, signature=1, shoulders=True):
    frame = np.full((224, 224, 3), 150, np.uint8)
    if shoulders:
        frame[77:84, u-9:u+10] = 55
    frame[77:84, u-2:u+3] = [150, 32, 32]
    if signature == 1:
        frame[218:, 122:125] = 60
    if signature == 2:
        frame[221:, 126:129] = 60
    return frame


class RouteTest(unittest.TestCase):
    def test_invalid_absent_multiple_and_unsupported(self):
        keys = np.array([[92., 80., 1.]])
        for im in (np.zeros_like(shelf()), shelf(shoulders=False), shelf(120),
                   np.minimum(shelf(92), shelf(133))):
            self.assertEqual(select(im, keys), -1)
        self.assertEqual(select(shelf(), np.array([[89, 80, 1], [95, 80, 1]])), -1)
        self.assertEqual(select(shelf(), keys, exclude=0), -1)
        with self.assertRaises(ValueError):
            select(shelf().astype(float), keys)
        with self.assertRaises(ValueError):
            select(shelf(), keys, exclude=1)

    def test_exclude_before_matching(self):
        keys = np.array([[92., 80., 1.], [93., 80., 1.], [90., 80., 1.]])
        self.assertEqual(select(shelf(), keys), 0)
        row = select(shelf(), keys, exclude=0)
        self.assertNotEqual(row, 0)
        keys[0] = [115, 80, 2]
        self.assertEqual(select(shelf(), keys, exclude=0), row)

    def test_layout_disagreement_and_unknown_tip(self):
        keys = np.array([[92., 80., 1.], [93., 80., 2.]])
        self.assertTrue(same_layout(shelf(), keys[0]))
        self.assertFalse(same_layout(shelf(signature=0), keys[0]))
        self.assertFalse(same_layout(shelf(signature=2), keys[0]))
        self.assertEqual(select(shelf(signature=2), keys), 1)
        self.assertEqual(select(shelf(signature=2), keys[:1]), 0)

    def test_only_frame_zero_from_training_ids(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "processed").mkdir()
            for i, u in ((3, 92), (8, 125)):
                with h5py.File(path / f"processed/{i}.h5", "w") as file:
                    file[CAMERA] = np.stack([shelf(u), shelf(109)])
            keys = build_keys(path, [8, 3])
            self.assertEqual(keys.shape, (2, DIM))
            self.assertEqual(keys.dtype, np.float32)
            np.testing.assert_allclose(keys, [[125, 80, 1], [92, 80, 1]])
            with h5py.File(path / "processed/3.h5", "r+") as file:
                file[CAMERA][1] = 0
            np.testing.assert_array_equal(build_keys(path, [8, 3]), keys)

    def test_snapshot_leave_one_out_and_validation(self):
        base = Path(__file__).resolve().parents[1] / "tmp/act"
        snapshot = base / "act-v7-20261227.qV0BjcW0/snapshot/150"
        truth = base / "step0-20261227.HkajEvQg/episodes.csv"
        if not (truth.is_file() and (snapshot / "split.json").is_file()):
            self.skipTest("v7 archive not available")
        train = json.loads((snapshot / "split.json").read_bytes())["train"]
        keys = build_keys(snapshot, train)
        with truth.open(encoding="utf-8-sig") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual((len(rows), len(keys)), (150, 135))
        for i, actual in enumerate(rows):
            with h5py.File(snapshot / f"processed/{i}.h5") as file:
                rgb = file[CAMERA][0]
            row = select(rgb, keys, exclude=train.index(i) if i in train else -1)
            self.assertGreaterEqual(row, 0)
            self.assertNotEqual(train[row], i)
            self.assertTrue(same_layout(rgb, keys[row]))
            for col in ("group", "proxy_band", "layout"):
                self.assertEqual(actual[col], rows[train[row]][col])
