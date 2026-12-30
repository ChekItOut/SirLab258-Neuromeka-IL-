"""Numerical checks only. No hardware modules, recorded data or model needed."""

import json
import unittest

import numpy as np

from scripts.act.experiment_metrics import compute_metrics


def samples(n, dt=.1):
    t = 5_600_000. + np.arange(n) * dt
    return {
        "phase": np.zeros(n, np.int8),
        "observation_requested_host_s": t,
        "observation_host_s": t + .002,
        "policy_started_host_s": t + .003,
        "policy_finished_host_s": t + .008,
        "sdk_sent_host_s": t + .010,
        "sdk_reply_host_s": t + .012,
        "processing_end_s": t + .015,
        "gripper_sent_s": np.full(n, np.nan),
        "camera_received_s": np.column_stack((t - .010, t - .030)),
        "camera_frame_number": np.repeat(np.arange(n, dtype=np.int64)[:, None], 2, axis=1),
        "observed_tcp_mm_deg": np.zeros((n, 6)),
        "observed_tcp_velocity_mm_deg_s": np.zeros((n, 6)),
        "sdk_target_tcp_mm_deg": np.zeros((n, 6)),
        "observed_q_deg": np.zeros((n, 6)),
        "observed_qdot_deg_s": np.zeros((n, 6)),
        "gripper_command": np.ones(n, np.int8),
        "sdk_acknowledged": np.ones(n, np.int8),
    }


class ExperimentMetricsTest(unittest.TestCase):
    def compute(self, arrays, dt=.1):
        for a in arrays.values():
            a.flags.writeable = False
        m = compute_metrics(arrays, dt)
        self.assertEqual(m, json.loads(json.dumps(m, allow_nan=False)))
        self.assertTrue(all(type(v) in (int, float, type(None)) for v in m.values()))
        return m

    def test_empty_soft_stop_only_and_missing_data(self):
        for arrays in (samples(0), {"phase": np.ones(3)}, {"phase": np.zeros(3)}):
            m = self.compute(arrays)
            for key in ("control_s", "task_s", "hz", "policy_first_ms", "policy_mean_ms",
                        "overrun_rate", "distance_mm", "tracking_rmse_mm", "speed_rms_mm_s",
                        "stationary_s", "gripper_transitions", "hold_s"):
                self.assertIsNone(m[key], key)
        with self.assertRaises(ValueError):
            compute_metrics(samples(1), 0.)
        with self.assertRaises(ValueError):
            compute_metrics({"phase": np.zeros(1), "camera_frame_number": np.zeros(1)}, .1)

    def test_latency_percentiles_and_overrun_include_first_not_stop(self):
        a = samples(5)
        a["phase"][-1] = 1
        a["policy_finished_host_s"] = a["policy_started_host_s"] + [.150, .010, .020, .030, 8.]
        a["processing_end_s"] = a["observation_requested_host_s"] + [.165, .100, .030, .040, 9.]
        a["observed_tcp_mm_deg"][-1] = 50.
        m = self.compute(a)
        self.assertEqual(m["policy_rows"], 4)
        self.assertAlmostEqual(m["control_s"], .34)
        self.assertIsNone(m["task_s"])
        self.assertEqual(m["distance_mm"], 0.)
        self.assertAlmostEqual(m["hz"], 10.)
        self.assertAlmostEqual(m["observed_hz"], 10.)
        for suffix, value in (("mean", 52.5), ("p50", 25.), ("p95", 132.), ("p99", 146.4),
                              ("max", 150.), ("first", 150.)):
            self.assertAlmostEqual(m[f"policy_{suffix}_ms"], value, places=5)
        self.assertEqual(m["overruns"], 1)
        self.assertEqual(m["overrun_rate"], .25)
        self.assertAlmostEqual(m["sdk_p95_ms"], 2., places=5)

    def test_uses_measured_send_time_and_real_overrun_denominator(self):
        a = samples(5)
        a["sdk_sent_host_s"][-1] += .1
        a["sdk_reply_host_s"][-1] = np.nan
        a["processing_end_s"][-1] = np.nan
        a["policy_started_host_s"][0] = np.inf
        a["policy_finished_host_s"][1] -= .02
        m = self.compute(a)
        self.assertEqual(m["processing_n"], 4)
        self.assertEqual(m["sdk_n"], 4)
        self.assertAlmostEqual(m["control_s"], .315)
        self.assertEqual(m["policy_n"], 3)
        self.assertIsNone(m["policy_first_ms"])
        self.assertAlmostEqual(m["hz"], 8.)
        self.assertAlmostEqual(m["observed_hz"], 10.)

    def test_sent_gripper_only_unconfirmed_task_and_unreleased_grasp(self):
        a = samples(8)
        a["gripper_command"][:] = [1, 0, 0, 0, 1, 1, 0, 1]
        writes = [0, 2, 5, 6, 7]
        a["gripper_sent_s"][writes] = a["processing_end_s"][writes]
        m = self.compute(a)
        self.assertEqual((m["gripper_sends"], m["gripper_transitions"]), (5, 4))
        self.assertAlmostEqual(m["first_grasp_s"], .215)
        self.assertAlmostEqual(m["first_release_s"], .515)
        self.assertAlmostEqual(m["hold_s"], .3)
        self.assertIsNone(m["task_s"])
        b = self.compute({k: v[:5] for k, v in a.items()})
        self.assertIsNone(b["hold_s"])
        self.assertEqual(b["gripper_transitions"], 1)

    def test_tcp_distance_and_rotation_wrap_and_equivalent_euler(self):
        a = samples(4)
        a["observed_tcp_mm_deg"][:] = [
            [0, 0, 0, 0, 0, 179], [3, 4, 0, 0, 0, -179],
            [3, 4, 12, 180, 180, 1], [3, 4, 12, 0, 0, 1],
        ]
        m = self.compute(a)
        self.assertAlmostEqual(m["distance_mm"], 17.)
        self.assertAlmostEqual(m["rotation_deg"], 182., places=5)
        self.assertAlmostEqual(m["angular_speed_rms_deg_s"], np.sqrt((20**2 + 1800**2)/3), places=4)

    def test_tracking_pairs_only_previous_ack_with_subsequent_observation(self):
        a = samples(5)
        a["observed_tcp_mm_deg"][:, 0] = [50, 1, 2, 3, 4]
        a["sdk_target_tcp_mm_deg"][:, 0] = [4, 6, 200, 300, 400]
        a["sdk_target_tcp_mm_deg"][:2, 5] = [359., 1.]
        a["sdk_acknowledged"][2] = 0
        a["sdk_reply_host_s"][3] += .1
        m = self.compute(a)
        self.assertEqual(m["tracking_n"], 2)
        self.assertAlmostEqual(m["tracking_rmse_mm"], np.sqrt((3**2 + 4**2)/2))
        self.assertAlmostEqual(m["tracking_rmse_deg"], 1.)

    def test_joint_paths_and_polynomial_speed(self):
        a = samples(7, .25)
        t = a["observation_host_s"] - a["observation_host_s"][0]
        a["observed_tcp_velocity_mm_deg_s"][:, 0] = t**2
        a["observed_q_deg"][:, 1] = [0, 1, 2, 3, 2, 1, 0]
        a["observed_q_deg"][:, 4] = 2 * t
        a["observed_qdot_deg_s"][:, :2] = [3, -4]
        m = self.compute(a, .25)
        self.assertEqual(m["joint_travel_deg"], 9.)
        self.assertEqual(m["j2_travel_deg"], 6.)
        self.assertEqual(m["joint_speed_rms_deg_s"], 5.)
        self.assertAlmostEqual(m["speed_rms_mm_s"], np.sqrt(np.mean(t**4)))
        self.assertAlmostEqual(m["accel_max_mm_s2"], 2.25)
        self.assertAlmostEqual(m["jerk_rms_mm_s3"], 2.)
        self.assertEqual((m["accel_n"], m["jerk_n"]), (4, 3))

    def test_interrupted_sampling_prevents_invalid_pairs(self):
        a = samples(8)
        a["phase"][2] = 1
        a["observed_tcp_mm_deg"][4] = np.nan
        a["observation_host_s"][5:] += 2.
        a["observed_tcp_mm_deg"][:, 0] = np.arange(8)
        m = self.compute(a)
        self.assertEqual(m["path_steps"], 3)
        self.assertEqual(m["distance_mm"], 3.)
        self.assertEqual(m["accel_n"], 0)
        self.assertIsNone(m["jerk_rms_mm_s3"])
        self.assertIsNone(m["stationary_s"])

    def test_stationary_window_and_five_tick_reversals(self):
        a = samples(31)
        # Small steps are below the reversal threshold. The final 1.5 s is still.
        a["observed_tcp_mm_deg"][:, 0] = np.interp(np.arange(31), [0, 5, 10, 15, 30], [0, 10, 10.5, 0, 0])
        m = self.compute(a)
        self.assertEqual((m["x_reversals"], m["y_reversals"]), (1, 0))
        self.assertEqual(m["stationary_s"], 1.5)
        self.assertEqual(m["stationary_evaluable_s"], 3.)

    def test_camera_age_and_repeats_exclude_invalid_rows(self):
        a = samples(6)
        a["camera_frame_number"][:, 0] = [1, 1, 3, -1, 3, 3]
        a["camera_received_s"][1, 1] += .5
        m = self.compute(a)
        self.assertAlmostEqual(m["cam1_age_p95_ms"], 13., places=5)
        self.assertAlmostEqual(m["cam2_age_p95_ms"], 33., places=5)
        self.assertEqual(m["cam2_age_n"], 5)
        self.assertAlmostEqual(m["cam1_repeat_rate"], 2/3)
        self.assertEqual(m["cam2_repeat_rate"], 0.)
