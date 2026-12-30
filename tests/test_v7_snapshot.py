"""v7 stratification and held-out work state diagnostics."""
import csv
import unittest
import numpy as np

from scripts.act.v7_snapshot import V3, STEP0, balanced_split, read
from scripts.act.task_context import diagnostics, K


class TestV7(unittest.TestCase):
    @unittest.skipUnless(STEP0.is_file() and (V3 / "150/source_manifest.json").is_file(), "local snapshot")
    def test_stratify_frozen_data(self):
        with STEP0.open(encoding="utf-8-sig", newline="") as stream:
            data = list(csv.DictReader(stream))
        lengths = [e["frames"] for e in read(V3 / "150/source_manifest.json")["episodes"]]
        original = read(V3 / "150/split.json")
        parts, audit = balanced_split(data, lengths, original)
        self.assertEqual(sorted(parts["validation"] + parts["train"]), list(range(150)))
        self.assertEqual(len({(data[e]["group"], data[e]["proxy_band"]) for e in parts["validation"]}), 15)
        self.assertEqual(len(audit["common_validation"]), 11)
        self.assertEqual(audit["train_frames"], 207784)
        self.assertEqual(audit["validation_frames"], audit["v3_validation_frames"])
        self.assertEqual(parts, balanced_split(data, lengths, original)[0])
        for key, invalid in (("layout", "B"), ("episode", 1), ("proxy_band", 99), ("group", "C")):
            with self.assertRaises(ValueError):
                balanced_split([dict(data[0], **{key: invalid}), *data[1:]], lengths, original)

    def test_metrics_reset_across_episodes(self):
        out = np.zeros((2, K*2+2))
        out[1, K-1] = 1
        out[:, -2] = [-1, 1]
        labels = dict(episode=np.array([0, 0, 3, 3]), stage=np.array([0, K-1]*2),
                      progress=np.array([0, 1]*2), progress_weight=np.array([1, 0]*2),
                      done=np.array([0, 1]*2))
        results = diagnostics({0: out, 3: out}, labels)
        for key in ("stage_accuracy", "done_precision", "done_recall"):
            self.assertEqual(results[key], 1)
        for key in ("backward_switches", "true_stage_progress_mae"):
            self.assertEqual(results[key], 0)
        out[1, 1] = np.nan
        with self.assertRaises(ValueError):
            diagnostics({0: out}, labels)
