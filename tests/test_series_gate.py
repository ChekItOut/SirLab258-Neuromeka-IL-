"""Temporary offline ACT bundles only. Never connect to a robot or a camera."""

from contextlib import nullcontext
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.act.series_gate import check_series_gate, set_gate


class SeriesGateTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run = self.root / "run"
        self.bundle = self.run / "checkpoints/epoch-10"
        self.bundle.mkdir(parents=True)
        (self.bundle / "config.yaml").write_text("policy: {}\nseries_managed: true\n")
        (self.bundle / "dataset_stats.pkl").write_bytes(b"stub")
        (self.bundle / "policy_last.ckpt").write_bytes(b"offline")
        self.alias = self.run / "alias"
        self.alias.symlink_to(self.bundle, target_is_directory=True)
        set_gate(self.run, "pending")

    def test_pending_failed_and_revoked(self):
        with self.assertRaisesRegex(ValueError, "pending"):
            check_series_gate(self.alias)
        set_gate(self.run, "passed", selected=self.bundle)
        self.assertEqual(check_series_gate(self.alias), self.bundle)
        set_gate(self.run, "failed", reason="Rotation 179 degrees")
        with self.assertRaisesRegex(ValueError, "179"):
            check_series_gate(self.alias, preflight=True)
        with self.assertRaisesRegex(ValueError, "179"):
            check_series_gate(self.bundle)
        with self.assertRaises(ValueError):
            set_gate(self.run, "passed", selected=self.bundle)

    def test_only_selected_epoch_and_exact_inputs(self):
        other = copytree(self.bundle, self.bundle.with_name("epoch-20"))
        set_gate(self.run, "passed", selected=self.bundle)
        for path in (other, self.bundle.parent):
            with self.assertRaisesRegex(ValueError, "selected epoch"):
                check_series_gate(path)
        for name in ("policy_last.ckpt", "dataset_stats.pkl", "config.yaml"):
            path = self.bundle / name
            initial = path.read_bytes()
            path.write_bytes(initial + b"changed")
            with self.assertRaisesRegex(ValueError, "changed"):
                check_series_gate(self.alias)
            path.write_bytes(initial)
        self.assertEqual(check_series_gate(self.alias), self.bundle)

    def test_loss_of_gate_or_copy_is_blocked(self):
        detached = copytree(self.bundle, self.root / "copy")
        with self.assertRaises(ValueError):
            set_gate(self.run, "passed", selected=detached)
        with self.assertRaisesRegex(ValueError, "original series run"):
            check_series_gate(detached)
        (self.run / "series-gate.json").unlink()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            check_series_gate(self.bundle)
        (self.run / ".series-managed").unlink()
        with self.assertRaises(ValueError):
            check_series_gate(self.alias)

    def test_legacy_unchanged_and_weight_link_blocked(self):
        legacy = copytree(self.bundle, self.root / "legacy")
        (legacy / "config.yaml").write_text("policy: {}\n")
        self.assertEqual(check_series_gate(legacy), legacy)
        target = legacy / "policy_last.ckpt"
        target.unlink()
        target.symlink_to(self.bundle / target.name)
        with self.assertRaises(ValueError):
            check_series_gate(legacy)

    def test_every_field_cli_checks_before_zone_or_device_setup(self):
        try:
            from scripts.act import infer, infer_guided, infer_temporal
        except ModuleNotFoundError as error:
            raise unittest.SkipTest("Requires the deployment PYTHONPATH") from error
        for entry, options, kwargs in (
            (infer.main, [], {}),
            (infer_temporal.main, [], {"temporal": True}),
            (infer_guided.main, [], {}),
            (infer_guided.main, ["--temporal"], {}),
        ):
            argv = ["offline", str(self.alias), "--duration", "1", "--experiment", *options]
            for approved in (False, True):
                with (patch("sys.argv", argv), patch("sys.stdin.isatty", return_value=True),
                      patch("scripts.act.experiment_record.choose_zone", return_value=("L1", "left")) as zone,
                      patch("scripts.act.experiment_record.Experiment", return_value=nullcontext()),
                      patch.object(infer, "load_operation", side_effect=AssertionError("hardware unavailable")),
                      patch.object(infer, "_run") as run):
                    if approved:
                        set_gate(self.run, "passed", selected=self.bundle)
                        entry(**kwargs)
                        zone.assert_called_once()
                        run.assert_called_once()
                        self.assertEqual(run.call_args.args[0], self.bundle)
                        set_gate(self.run, "pending")
                    else:
                        with self.assertRaises(SystemExit):
                            entry(**kwargs)
                        zone.assert_not_called()
                        run.assert_not_called()
        with patch.object(infer, "load_operation") as operation, self.assertRaisesRegex(ValueError, "pending"):
            infer._run(self.bundle, 1)
        operation.assert_not_called()
