"""No-device tests of the serial runner and safety-aware model selection."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.act import series_queue as queue
from scripts.act.series_gate import check_series_gate, set_gate
from scripts.act.series_snapshot import split, write, read


class SeriesQueueTest(unittest.TestCase):
    def test_partition(self):
        for size in (60, 150):
            partitions = split(size)
            self.assertEqual(sorted(partitions["train"] + partitions["validation"]), list(range(size)))
            for start in range(0, size, 30):
                self.assertEqual(len(set(range(start, start + 30)) & set(partitions["validation"])), 3)
        self.assertEqual(split(60)["validation"], split(150)["validation"][:6])

    def test_select_by_common_loss_then_rotation_with_veto(self):
        records = [dict(epoch=e, safety_passed=True, safety_failures=[], rotation_179_detected=False,
                        val_loss=1., rotation_mean_deg=2.) for e in range(10, 121, 10)]
        records[0].update(val_loss=1.009, rotation_mean_deg=1.)
        records[1].update(val_loss=1.011, rotation_mean_deg=.8)
        self.assertEqual(queue.choose(records)[0]["epoch"], 10)
        records[0]["safety_passed"] = False
        self.assertEqual(queue.choose(records)[0]["epoch"], 120)
        records[3]["rotation_179_detected"] = True
        self.assertIsNone(queue.choose(records)[0])
        records[3]["rotation_179_detected"] = False
        records[-1].update(safety_passed=False, safety_failures=["start_position"])
        self.assertIsNone(queue.choose(records)[0])
        with self.assertRaises(ValueError):
            queue.choose(records[:-1])

    def test_failure_then_block_then_pass(self):
        def fake_worker(run, module, *args):
            if run.name == "one":
                raise RuntimeError("fixture error")
            if module != "series_queue":
                return
            if run.name == "two":
                write(run / "selection.json", dict(selected=None, blocked_reason="near_half_turn"))
                return
            bundle = run / "checkpoints/epoch-100"
            bundle.mkdir(parents=True)
            for name in ("policy_last.ckpt", "config.yaml", "dataset_stats.pkl"):
                (bundle / name).write_bytes(b"fixture")
            write(run / "selection.json", dict(selected=dict(epoch=100, weights_sha256=queue.sha256(b"fixture").hexdigest())))

        with (TemporaryDirectory() as root, patch.object(queue, "check_code"), patch.object(queue, "check_data"),
              patch.object(queue, "worker", fake_worker), patch.object(queue.signal, "signal"),
              redirect_stdout(StringIO())):
            top = Path(root)
            jobs = []
            for name in ("one", "two", "three"):
                run = top / name
                run.mkdir()
                set_gate(run, "pending")
                jobs.append(dict(path=str(run), model_id=name))
            write(top / "queue.json", dict(jobs=jobs))
            queue.execute(top)
            self.assertEqual([item["status"] for item in read(top / "status.json")["jobs"]],
                             ["failed", "blocked", "passed"])
            self.assertIn("fixture error", (top / "one/error.log").read_text())
            self.assertFalse((top / "two/two").exists())
            self.assertEqual(check_series_gate(top / "three/three"), top / "three/checkpoints/epoch-100")
