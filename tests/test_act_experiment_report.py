import copy
import unittest

from scripts.act.experiment_report import render


def trial(number, zone="L1", result="S", **fields):
    row = {
        "status": "confirmed", "id": f"t{number:02}", "number": number,
        "started_at": f"2026-12-24T12:{number:02}:00+09:00",
        "model_id": "alpha", "config_id": "base", "environment_id": "lab",
        "result": result, "zone": zone, "detail": None, "termination": "controller_finished",
        "trace": f"experiments/traces/t{number:02}.npz",
    }
    row.update(fields)
    return row


class ExperimentReportTests(unittest.TestCase):
    def setUp(self):
        self.models = {
            "alpha": {"name": "v4", "run": "same-run", "epoch": 120,
                      "dataset_name": "train-set", "episodes": 60, "weights_sha256": "7" * 64,
                      "training": {"seed": 0, "batch_size": 128}, "architecture": {"vision_backbone": "resnet18"}},
            "beta": {"name": "v4", "run": "same-run", "epoch": 110},
        }
        self.configs = {"base": {"mode": "base"}, "temp": {"mode": "temporal", "coeff": 0.01}}
        self.environments = {"lab": {"basket": "blue"}, "lab2": {"basket": "red"}}

    def report(self, rows):
        return render(rows, self.models, self.configs, self.environments)

    def test_adjusted_counts_keep_raw_events_and_later_trials(self):
        rows = [trial(1, "L4", safety_stop=False), trial(2, "LC4"), trial(3, "LC4"),
                trial(4, "L4", "F"), trial(5, "L4", config_id="temp")]
        original = copy.deepcopy(rows)
        key = dict(model_id="alpha", config_id="base", environment_id="lab")
        edits = [dict(**key, zone="L4", successes=2, trial_ids=["t01"]),
                 dict(**key, zone="LC4", successes=1, trial_ids=["t02", "t03"])]
        report = render(rows, self.models, self.configs, self.environments, adjustments=edits)
        self.assertIn("2/3 (66.7%)<br>수동 정정 | 1/1 (100.0%)<br>수동 정정", report)
        self.assertIn("M1 · I2 · E1 | 1/1 | 100.0%", report)
        self.assertIn("0/1 (0.0%)<br>미확인 4회", report)
        self.assertEqual(report.count("[Trace]("), 5)
        self.assertEqual(rows, original)
        with self.assertRaises(ValueError):
            render(rows, self.models, self.configs, self.environments, adjustments=edits * 2)
        rows[0]["result"] = "F"
        with self.assertRaises(ValueError):
            render(rows, self.models, self.configs, self.environments, adjustments=edits)

    def test_unconfirmed_trials_only_affect_operational_counts(self):
        rows = [{"status": s, "result": None} for s in ("error", "running", "aborted")]
        rows += [{"status": "excluded", "result": "N", "detail": "secret"},
                 {"status": "pending", "result": "F", "detail": "unconfirmed"}]
        for subset in (rows, rows + [trial(1)]):
            data = self.report(subset)
            self.assertIn("N 1 · 판정 대기 1 · 실행 중 1 · 중단 1 · 오류 1", data)
            for text in ("secret", "unconfirmed", "beta.json", "red", "temp.json"):
                self.assertNotIn(text, data)
        self.assertIn("공식 시도 **0회**", render(rows, {}, {}, {}))
        self.assertNotIn("0.0%", self.report([]))

    def test_initial_report_has_no_fabricated_rows(self):
        report = render([], {}, {}, {})
        for heading in ("모델 비교", "실험 조건", "구역별 성적", "정량 지표", "실패 원인", "개별 실험"):
            self.assertIn(f"## {heading}", report)
        self.assertNotIn("Trial ", report)
        self.assertNotIn("(experiments/", report)

    def test_uneven_coverage_wilson_and_unknown_events(self):
        rows = [trial(i, command_error=False, safety_stop=None) for i in (1, 2, 3)]
        rows.append(trial(4, "R9", "F", safety_stop=True, command_error=True))
        report = self.report(rows)
        self.assertIn("3/4 | 75.0% | 30.1%–95.4% | 50.0% | 2/45", report)
        self.assertIn("1/1 (100.0%)<br>미확인 3회 | 1/4 (25.0%)", report)
        self.assertIn("발생 / 발생", report)
        self.assertIn("— / 없음", report)
        self.assertIn("| 1 | 3/3 (100.0%)<br>43.9%–100.0% | — | — |", report)
        self.assertIn("| 9 | — | — | — | — | 0/1 (0.0%)<br>0.0%–79.3% |", report)
        self.assertIn("| 대구역 전체 | 3/3", report)

    def test_every_zone_and_full_coverage(self):
        zones = [f"{region}{i}" for region in ("L", "LC", "C", "RC", "R") for i in range(1, 10)]
        report = self.report([trial(i, zone) for i, zone in enumerate(zones, 1)])
        self.assertIn("100.0% | 45/45", report)
        self.assertEqual(report.count("1/1 (100.0%)"), 45)
        self.assertEqual(report.count("9/9 (100.0%)"), 5)
        self.assertEqual(report.count("[Trace]("), 45)

    def test_middle_zones_do_not_count_as_side_zones(self):
        report = self.report([trial(1, "L5"), trial(2, "LC5", "F"), trial(3, "RC5"), trial(4, "R5", "F")])
        self.assertIn("왼쪽 (L) | 왼쪽–가운데 (LC) | 가운데 (C) | 가운데–오른쪽 (RC) | 오른쪽 (R)", report)
        for prefix in ("| 대구역 전체 |", "| 5 |"):
            row = next(line for line in report.splitlines() if line.startswith(prefix))
            self.assertEqual([c.strip().split("<br>")[0] for c in row.split("|")[2:-1]],
                             ["1/1 (100.0%)", "0/1 (0.0%)", "—", "1/1 (100.0%)", "0/1 (0.0%)"])

    def test_separate_checkpoint_settings_and_environments(self):
        rows = [trial(1), trial(2, result="F", config_id="temp"), trial(3, environment_id="lab2"),
                trial(4, model_id="beta")]
        rows[-1]["number"] = 1
        original = copy.deepcopy(rows)
        report = self.report(rows)
        self.assertEqual(rows, original)
        self.assertEqual(report, self.report(list(reversed(rows))))
        self.assertIn("v4 | 120 | 2/3", report)
        self.assertIn("v4 | 110 | 1/1", report)
        self.assertIn("M1 · I2 · E1 | 0/1", report)
        self.assertIn("M1 · I1 · E2 | 1/1", report)
        self.assertIn("M2 · I1 · E1 | 1/1", report)
        self.assertIn("M1 전체", report)
        self.assertIn("M2 Trial 001", report)
        self.assertIn("resnet18 | 0 | 128", report)
        for path in ("models/beta", "configs/temp", "environments/lab2", "trials/t04"):
            self.assertIn(f"(experiments/{path}.json)", report)

    def test_missing_values_and_separate_success_failure_metrics(self):
        rows = [
            trial(1, metrics={"control_s": 2., "distance_mm": 10., "x_reversals": 0}),
            trial(2, metrics={"control_s": 4., "distance_mm": None, "overrun_rate": .01}),
            trial(3, result="F", detail="정체", metrics={"control_s": 9., "task_s": 8., "distance_mm": 60.}),
            trial(4, result="F", detail="정체", metrics=None, trace=None),
        ]
        report = self.report(rows)
        self.assertIn("성공 | 2 | — | 3.00 | 10.00 (n=1)", report)
        self.assertIn("실패 | 2 | 8.00 (n=1) | 9.00 (n=1) | 60.00 (n=1)", report)
        self.assertIn("정체 | 2 | 100.0%", report)
        self.assertIn("X 방향 전환 (회)", report)
        self.assertIn("성공 | 2 | 0.00 (n=1)", report)
        self.assertIn("1.00% (n=1)", report)
        self.assertEqual(report.count("[Trace]("), 3)

    def test_notes_and_paths_cannot_break_tables(self):
        rows = [trial(1, result="F", detail="원인|[표시](test)\n<tag>", trace="experiments/traces/a (b).npz"),
                trial(2, trace="../private.npz")]
        report = self.report(rows)
        self.assertIn(r"원인\|\[표시\](test)<br>&lt;tag&gt;", report)
        self.assertIn("[Trace](experiments/traces/a%20%28b%29.npz)", report)
        self.assertNotIn("](../private.npz)", report)


if __name__ == "__main__":
    unittest.main()
