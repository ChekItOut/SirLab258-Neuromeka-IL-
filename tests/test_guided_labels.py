"""Local cam2 evidence rules and frozen label artifact checks."""

import hashlib
import json
import unittest

import numpy as np

try:
    from scripts.act import guided_experiment as experiment, guided_labels as labels
except ModuleNotFoundError as error:
    if error.name not in ("cv2", "h5py"):
        raise
    raise unittest.SkipTest("Use the ACT image/data environment") from error


class VisualEvidenceTest(unittest.TestCase):
    def test_border_overlap_and_insufficient_contrast(self):
        image = np.full((480, 640, 3), 245, np.uint8)
        handle = np.array([350, 180])
        self.assertEqual(labels._measure(image, handle, (350, 475), False), (None, "partial_at_border"))
        self.assertEqual(labels._measure(image, handle, (350, 173), False), (None, "possible_bar_overlap"))
        self.assertEqual(labels._measure(image, handle, (350, 450), False), (None, "no_four_tip_evidence"))
        # A black horizontal bar cannot count as four separate fingertips.
        image[445:458, 300:400] = 0
        self.assertIsNone(labels._measure(image, handle, (350, 445), False)[0])
        image.fill(245)
        for x in (325, 342, 359, 376):
            image[445:459, x-4:x+5] = 85
        self.assertEqual(labels._measure(image, handle, (350, 445), False), (None, "single_threshold_only"))
        image[image == 85] = 30
        point, reason = labels._measure(image, handle, (350, 445), False)
        self.assertEqual(reason, "lower_four_tips")
        np.testing.assert_allclose(point, [350.5, 445])

    @unittest.skipUnless(experiment.LABELS.exists() and labels.ORIGINAL.exists(), "Local labels unavailable")
    def test_new_artifact_preserves_snapshot_and_masks(self):
        coverage = json.loads(experiment.LABELS.with_name("coverage.json").read_text())
        self.assertEqual(hashlib.sha256(experiment.LABELS.read_bytes()).hexdigest(), coverage["labels_sha256"])
        self.assertEqual(hashlib.sha256(labels.ORIGINAL.read_bytes()).hexdigest(), labels.HASHES[labels.ORIGINAL])
        with self.assertRaisesRegex(ValueError, "FK-checked"):
            experiment.read_labels(labels.ORIGINAL)
        table, totals = experiment.read_labels(experiment.LABELS)
        self.assertEqual(table.shape, (91079, 6))
        self.assertEqual(np.sum(totals, axis=0).tolist(), [20905, 18764])
        with np.load(labels.ORIGINAL) as old, np.load(experiment.LABELS) as new:
            for key in ("uv", "delta"):
                valid = old[key + "_valid"]
                self.assertTrue(new[key + "_valid"][valid].all())
                np.testing.assert_array_equal(old[key][valid], new[key][valid])
            valid = new["delta_valid"]
            dist = new["fk_residual_px"]
            self.assertTrue(((dist[valid] >= 0) & (dist[valid] <= 8)).all())
            self.assertTrue((new["delta_weight"][valid & (dist > 5)] <= .5).all())
            self.assertTrue((new["delta_weight"][~valid] == 0).all())
        for key, expected in (("tcp_x_315_to_345_mm", 539), ("last_30_before_close", 1737),
                              ("after_first_close", 0)):
            self.assertEqual(coverage["coverage"][key]["delta"]["after"], expected)
