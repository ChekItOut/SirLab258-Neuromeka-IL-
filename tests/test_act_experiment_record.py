"""Offline store, IPC, controller-boundary and raw-action checks. No physical devices."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import pty
from select import select
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import torch

from scripts.act import infer
from scripts.act.experiment_context import describe_context, digest
from scripts.act.experiment_record import Experiment, choose_zone, ask_result, edit_detail_interactive
from scripts.act.experiment_store import Store
from scripts.act.experiment_trace import compact
from scripts.act.infer_temporal import TemporalPolicy, _TemporalEnsembler
from scripts.act.mark7 import Mark7Client


class RecordTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root)
        self.ckpt = self.root / "example/epoch-3"
        self.ckpt.mkdir(parents=True)
        (self.ckpt / "config.yaml").write_text("policy: {}")
        (self.ckpt / "policy_last.ckpt").write_bytes(b"stub")
        (self.ckpt / "dataset_stats.pkl").write_bytes(b"stub")
        (self.root / "example/run.json").write_text('{"model_id":"fixture"}')
        preset = self.root / "ros2_ws/src/capstone_mark7/config/mark7.yaml"
        preset.parent.mkdir(parents=True)
        preset.write_text("dummy")
        self.limits = SimpleNamespace(enforce_tcp_bounds=False, tcp_min_mm=None, tcp_max_mm=None,
                                      rpc_s=.5, settle_s=2., home=SimpleNamespace(joints_deg=[0.]*6))

    def stage(self, choice, zone="R5", confirmed=True, released=True):
        with patch("builtins.input", side_effect=choice) as answer, Experiment(self.root, zone) as session:
            session.trace = trace = infer._InferenceTrace(None, dict(
                policy_duration_s=70, mode="task_abs", control_dt_s=1/30, vel_ratio=.1, acc_ratio=.5,
                chunk_size=20, n_action_steps=1, inference_mode="temporal_ensembling",
                temporal_ensemble_coeff=.01), basket_position=session.row["basket_position"], experiment=session)
            session.prepare(self.ckpt, None, self.limits, {})
            session.released = released
            trace.field.update(stop_confirmed=confirmed, termination="controller_finished", loop_exit="TASK_IN_PROGRESS")
            for i in range(3):
                trace.rows.append(dict(phase="policy", observed_op_state=17, gripper_command=1,
                    sdk_sent_host_s=100+i/30, sdk_acknowledged=True, processing_end_s=100+i/30+.003,
                    observation_requested_host_s=100+i/30-.01, observation_host_s=100+i/30-.009,
                    observed_tcp_mm_deg=[float(i),0,0,0,0,179], latest_raw_action=torch.arange(10),
                    ensembled_raw_action=torch.arange(10) / 10))
        if not confirmed or not released:
            answer.assert_not_called()
        return json.loads(self.store.path(session.row["id"]).read_bytes())

    def test_prompt(self):
        self.assertEqual(choose_zone("l5", "left"), ("L5", "left"))
        with self.assertRaises(ValueError):
            choose_zone("L9", "right")
        for bad in ["L0", "C10", "R88", "ALL", "R²", "X", "c", "LC", "RC0", "LC10", "CR5", "RL5"]:
            with self.assertRaises(ValueError):
                choose_zone(bad, None)
        with patch("builtins.input", side_effect=["L0", "L1", "c1"]):
            self.assertEqual(choose_zone(None, "center"), ("C1", "center"))
        with patch("builtins.input", side_effect=["", "bad", "f", "   ", " 반복 | 회전 ", ""]):
            self.assertEqual(ask_result(), ("F", "반복 | 회전"))

    def test_intermediate_regions(self):
        for code, area in (("LC", "left-center"), ("RC", "right-center")):
            for n in range(1, 10):
                self.assertEqual(choose_zone(f" {code.lower()}{n} ", area), (f"{code}{n}", area))
            with patch("builtins.input", return_value=code.lower()+"5") as prompt:
                self.assertEqual(choose_zone(None, None), (code+"5", area))
                self.assertIn(code+"1–"+code+"9", prompt.call_args.args[0])
            with self.assertRaises(ValueError):
                choose_zone(code+"5", "left" if code == "LC" else "right")
            row = self.stage(["S"], zone=code+"5")
            self.assertEqual((row["zone"], row["basket_position"]), (code+"5", area))
            self.assertTrue(self.store.trace_path(row["id"]).is_file())
            self.assertIn(f"| {code}5 | 성공 |", (self.root / "EXPERIMENT_RECORD.md").read_text())

    def test_intermediate_zone_cli(self):
        with patch.object(infer, "_run") as run, patch.object(infer, "ROOT", self.root), \
                patch("sys.stdin.isatty", return_value=True):
            for zone, area in (("lc4", "left-center"), ("RC6", "right-center")):
                with patch("sys.argv", ["act", str(self.ckpt), "--duration", "70", "--experiment",
                                        "--zone", zone, "--basket-position", area]):
                    infer.main()
                options = run.call_args.kwargs
                self.assertEqual(options["experiment"].row["zone"], zone.upper())
                self.assertEqual(options["basket_position"], area)

    def test_review_failure_before_commit(self):
        detail = "그리퍼가 오른쪽으로 감 | 한글·TCP 30 Hz"
        out = StringIO()
        with patch("sys.stdout", out):
            fail = self.stage(["F", "잘못된\x1b[D입력", "깨진\udc80문자", "오른에", detail, ""])
        self.assertIn("실패 상세 확인  오른에", out.getvalue())
        self.assertIn("실패 상세 확인  " + detail, out.getvalue())
        self.assertNotIn("잘못된", out.getvalue())
        self.assertEqual(fail["detail"], detail)
        for cancel in (KeyboardInterrupt(), EOFError()):
            pending = self.stage(["F", "확정 전", cancel])
            self.assertEqual(pending["status"], "pending")
            self.assertTrue(self.store.trace_path(pending["id"]).is_file())

    def test_korean_terminal_backspace_and_recall(self):
        # Mocked input cannot catch byte-wise deletion or literal cursor escape sequences.
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        script = ("from scripts.act.experiment_record import ask_result; "
                  "assert ask_result() == ('F', '바구니 오른쪽에서 정체')")
        proc = subprocess.Popen([sys.executable, "-B", "-c", script], stdin=slave, stdout=slave,
                                stderr=slave, env=dict(os.environ, TERM="xterm-256color", PYTHONUTF8="1"))
        try:
            for prompt, keys in (("삭제] > ", "F\r"),
                                 ("(한 줄) > ", "바구니 오른종에\x1b[D\x7f쪽\r"),
                                 ("새 문장 입력] > ", "\x1b[A서 정체\r"),
                                 ("새 문장 입력] > ", "\r")):
                output = b""
                while prompt.encode() not in output:
                    self.assertTrue(select([master], [], [], 5)[0], output)
                    output += os.read(master, 4096)
                os.write(master, keys.encode())
            self.assertEqual(proc.wait(timeout=5), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def test_edit_failure_only_and_rebuild(self):
        row = self.stage(["F", "오른에", ""])
        trial_id = row["id"]
        text = "오른쪽에 바구니 없음 | 파지 시도"
        with patch("builtins.input", side_effect=["1", text, ""]):
            edit_detail_interactive(self.store, None)
        updated = json.loads(self.store.path(trial_id).read_bytes())
        self.assertEqual(updated.pop("detail_history")[0]["detail"], row["detail"])
        self.assertEqual(updated, dict(row, detail=text))
        self.assertEqual(sha256((self.root / row["trace"]).read_bytes()).hexdigest(), row["trace_sha256"])
        report = (self.root / "EXPERIMENT_RECORD.md").read_text()
        self.assertEqual(report.count(text.replace("|", r"\|")), 2)
        self.assertNotIn("오른에", report)
        with patch("builtins.input", return_value=""):
            edit_detail_interactive(self.store, trial_id)
        with self.assertRaises(ValueError):
            self.store.edit_detail(trial_id, row["detail"], "오래된 입력")
        self.store.rebuild()
        self.assertEqual((self.root / "EXPERIMENT_RECORD.md").read_text(), report)
        for bad in ["", "   ", "두\n줄", "\x1b[D"]:
            with self.assertRaises(ValueError):
                self.store.edit_detail(trial_id, text, bad)
        for choices in (["S"], ["N"], [EOFError()]):
            other = self.stage(choices)
            with self.assertRaises(ValueError):
                self.store.edit_detail(other["id"], None, "다른 판정")

    def test_new_only_pending_and_exclusion(self):
        old = self.root / "tmp/act/fake/action-tcp.json"
        old.parent.mkdir(parents=True)
        old.write_text("unreadable unregistered legacy data")
        success = self.stage(["s"])
        self.assertEqual(success["number"], 1)
        self.assertEqual(success["termination"], "duration_elapsed")
        self.assertIsNone(success["metrics"]["task_s"])
        self.assertEqual(success["metrics"]["distance_mm"], 2)
        path = self.root / success["trace"]
        with np.load(path, allow_pickle=False) as a:
            self.assertNotIn("raw_action_chunk", a)
            self.assertEqual(a["latest_raw_action"].shape, (3, 10))
            self.assertEqual(a["observed_tcp_mm_deg"].dtype, np.float64)
        self.assertEqual(success["trace_sha256"], sha256(path.read_bytes()).hexdigest())
        excluded = self.stage(["n"])
        self.assertEqual(excluded["status"], "excluded")
        self.assertNotIn("metrics", excluded)
        self.assertNotIn("trace", excluded)
        self.assertFalse(self.store.trace_path(excluded["id"]).exists())
        self.assertTrue(path.exists())
        pending = self.stage(["f", KeyboardInterrupt()])
        self.assertEqual(pending["status"], "pending")
        self.assertIsNone(pending["result"])
        with self.assertRaises(ValueError):
            self.store.score(pending["id"], "F", "  ")
        fail = self.store.score(pending["id"], "F", "개방 안 됨 | 정체")
        self.assertEqual(fail["number"], 2)
        self.assertEqual(success["model_id"], fail["model_id"])
        self.assertEqual(success["config_id"], fail["config_id"])
        with self.assertRaises(ValueError):
            self.store.score(fail["id"], "N")
        self.assertEqual(old.read_text(), "unreadable unregistered legacy data")
        doc = (self.root / "EXPERIMENT_RECORD.md").read_text()
        self.assertIn("50.0%", doc)
        self.assertIn(fail["trace"], doc)
        self.assertNotIn(excluded["id"], doc)
        self.assertEqual(len(list((self.store.base/"configs").glob("*.json"))), 1)

    def test_unconfirmed_or_cleanup_failure_no_prompt(self):
        for options in (dict(confirmed=False), dict(released=False)):
            row = self.stage([], **options)
            self.assertEqual(row["status"], "error")
            self.assertFalse(self.store.trace_path(row["id"]).exists())

    def test_stop_before_send_preserves_technical_evidence(self):
        with patch("builtins.input") as prompt, Experiment(self.root, "R9") as session:
            trace = session.trace = infer._InferenceTrace(None, {}, basket_position="right", experiment=session)
            trace.field.update(termination="controller_error", controller_error="stop unconfirmed",
                               cat2_requested_s=123.5, stop_confirmed=False)
            trace.rows.append(dict(phase="policy", observed_op_state=17, send_gate={
                "op_state": infer.ROBOT_STATE.COLLISION, "observed_host_s": 123.4}))
        prompt.assert_not_called()
        row, = self.store.trials()
        self.assertEqual(row["status"], "error")
        self.assertTrue(row["safety_stop"])
        self.assertIsNone(row["command_error"])
        self.assertEqual(row["last_unsent_gate"]["observed_host_s"], 123.4)
        self.assertEqual(row["cat2_requested_s"], 123.5)

    def test_rebuild_finishes_interrupted_exclusion(self):
        pending = self.stage([EOFError()])
        path = self.root / pending["trace"]
        with patch.object(Store, "_discard", side_effect=OSError("interrupted")), self.assertRaises(OSError):
            self.store.score(pending["id"], "N")
        self.assertTrue(path.exists())
        self.store.rebuild()
        self.assertFalse(path.exists())
        self.assertIn("N 1", (self.root / "EXPERIMENT_RECORD.md").read_text())

    def test_recovery_after_report_error(self):
        with patch.object(Store, "_render", side_effect=OSError("full")):
            row = self.stage(["F", "hold", ""])
        self.assertEqual(row["result"], "F")
        self.store.rebuild()
        self.assertIn(row["trace"], (self.root / "EXPERIMENT_RECORD.md").read_text())

    def test_failed_compression_is_not_a_score(self):
        with patch("numpy.savez_compressed", side_effect=OSError("full")), self.assertRaises(OSError):
            self.stage(["S"])
        row, = self.store.trials()
        self.assertEqual(row["status"], "error")
        self.assertIsNone(row["result"])
        self.assertFalse(self.store.trace_path(row["id"]).exists())

    def test_mock_full_run(self):
        from nrmk_il.policies.selection import ControlMode, GripperMode
        from scripts.act.task_absolute import Home, TaskLimits

        (self.root / ".act_deploy").mkdir()
        devices = self.root / "ros2_ws/src/capstone_teleop/config/devices.yaml"
        devices.parent.mkdir(parents=True)
        devices.write_text("cam1_serial: s1\ncam2_serial: s2\n")
        spec = {"devices": {"ip": "offline", "mark7_port": "offline"}}
        limits = TaskLimits(None, None, 100, 2, .05, .5, .05, .1, enforce_tcp_bounds=False,
                            approved=True, home=Home([0]*6, 5, 5, .5, 1))
        state = dict(op_state=infer.ROBOT_STATE.IDLE, q=[0.]*6, qdot=[0.]*6,
                     p=[290., -3., 460., 0., 0., 0.], pdot=[0.]*6, is_robot_connected=True, sim_mode=False)
        sdk = Mock()
        sdk.get_robot_data.side_effect = state.copy
        sdk.get_motion_data.return_value = dict(is_in_motion=False, is_stopping=False, motion_queue_size=0)
        sdk.get_teleop_state.return_value = dict(mode=infer.control_msgs.TELE_RAW,
                                                method=infer.control_msgs.TELE_TASK_ABSOLUTE)
        ack = {"code": "0"}
        sdk.start_teleop.side_effect = lambda **_: state.update(op_state=infer.ROBOT_STATE.TELE_OP) or ack
        sdk.stop_teleop.side_effect = lambda: state.update(op_state=infer.ROBOT_STATE.IDLE) or ack
        target = np.array([264., -19., 459., 0., 0., 0.])

        def fake_policy(policy, robot, task):
            policy.use_gripper, policy.n_robots = True, 1
            policy.control_mode, policy.gripper_mode = ControlMode.TASK_SPACE, GripperMode.BINARY
            keys = ["observation.images.rgb.cam1", "observation.images.rgb.cam2"]
            config = SimpleNamespace(chunk_size=20, n_action_steps=10, temporal_ensemble_momentum=None,
                                     input_shapes={key: [3, 224, 224] for key in keys})
            policy.policy = SimpleNamespace(expected_image_keys=keys, config=config, reset=Mock(),
                                            model=Mock(), _action_queue=[])

        def predict(**_):
            return dict(robot_action_0=target, gripper_action_0=1,
                        control_state=infer.NN_CONTROL_STATE.TASK_IN_PROGRESS)

        # A single iteration followed by the original controller's soft stop.
        for mode in ("baseline", "experiment", "rejected"):
            sdk.reset_mock()
            events = []
            sdk.movetelel_abs.side_effect = lambda **_: events.append("move") or (
                {"code": "1"} if mode == "rejected" else ack)
            cams = [Mock(ready=True, _thread_running=True, last_read={"frame_number": i},
                         get_all=Mock(return_value={"rgb": np.zeros((2, 2, 3)), "intrinsics": np.eye(3)}))
                    for i in (34, 56)]
            transport = Mock()
            transport.write.side_effect = lambda data: events.append("write") or len(data)
            session = Experiment(self.root, "L5") if mode != "baseline" else None
            keys = iter(["2"])
            answers = iter(["F", "rejected", ""] if mode == "rejected" else ["S"])

            def score(prompt):
                self.assertTrue(session.released)
                self.assertEqual(state["op_state"], infer.ROBOT_STATE.IDLE)
                transport.close.assert_called_once()
                sdk.control_channel.close.assert_called_once()
                for camera in cams:
                    camera.stop.assert_called_once()
                staged = json.loads(self.store.path(session.row["id"]).read_bytes())
                self.assertEqual(staged["status"], "pending")
                self.assertTrue(staged["stop_confirmed"])
                return next(answers)

            with (patch.object(infer, "ROOT", self.root),
                  patch.object(infer, "load_operation", return_value=(spec, limits)),
                  patch.object(infer, "_ARM_READBACK_S", 0),
                  patch.object(infer, "TimedCamera", side_effect=cams),
                  patch.object(infer, "terminal_keys", return_value=nullcontext(lambda: next(keys, ""))),
                  patch.object(infer.Mark7Client, "connect", return_value=Mark7Client(transport)),
                  patch("communication.robot.RobotClient", return_value=sdk),
                  patch.object(infer.NN_policy, "__init__", fake_policy),
                  patch.object(infer.NN_policy, "__call__", side_effect=predict),
                  patch("builtins.input", side_effect=score) as prompt,
                  self.assertRaisesRegex(RuntimeError, "MoveTeleL rejected") if mode == "rejected" else nullcontext(),
                  session or nullcontext()):
                infer._run(self.ckpt, .01, experiment=session, vel_ratio=.1)
            sdk.get_control_state.assert_not_called()
            sdk.movetelel_abs.assert_called_with(tpos=target.tolist(), vel_ratio=.1, acc_ratio=.5)
            # Compare the entire SDK order through the first move, independent of soft-stop length.
            calls = [c[0] for c in sdk.mock_calls]
            prefix = calls[:calls.index("movetelel_abs") + 1]
            if session is None:
                prompt.assert_not_called()
                baseline = prefix
                self.assertEqual(events[:3], ["move", "write", "write"])
                continue
            self.assertEqual(prefix, baseline)
            row = json.loads(self.store.path(session.row["id"]).read_bytes())
            self.assertEqual(row["result"], "F" if mode == "rejected" else "S")
            self.assertEqual(row["command_error"], mode == "rejected")
            self.assertEqual(row["initial"]["tcp_mm_deg"], state["p"])
            self.assertEqual(row["basket_position"], "left")
            with np.load(self.root / row["trace"], allow_pickle=False) as a:
                np.testing.assert_array_equal(a["camera_frame_number"][0], [34, 56])
                self.assertEqual(a["sdk_acknowledged"][0], int(mode != "rejected"))
                if mode == "rejected":
                    self.assertEqual(events, ["move"])
                else:
                    self.assertEqual(events[:3], ["move", "write", "write"])
                    self.assertGreaterEqual(a["gripper_sent_s"][0], a["sdk_reply_host_s"][0])
                    self.assertEqual(a["phase"][-1], 1)

    def test_parallel_and_corrupt(self):
        rows = [self.stage([EOFError()]) for _ in range(5)]
        with ThreadPoolExecutor(4) as pool:
            committed = list(pool.map(lambda r: Store(self.root).score(r["id"], "S"), rows[:4]))
        self.assertEqual(sorted(x["number"] for x in committed), [1, 2, 3, 4])
        bad = rows[4]
        (self.root / bad["trace"]).write_bytes(b"damaged")
        with self.assertRaises(ValueError):
            self.store.score(bad["id"], "S")
        self.assertEqual(sum(r["status"] == "pending" for r in self.store.trials()), 1)
        with self.assertRaises(ValueError):
            self.store.score("../", "S")

    def test_config_and_environment_separate(self):
        meta = dict(policy_duration_s=70, mode="task_abs", vel_ratio=.05)
        def ids():
            return tuple(map(digest, describe_context(self.root, self.ckpt, meta, self.limits, {})))
        c, e = ids()
        with patch.dict(os.environ, ACT_CONTENTS="test-tools"):
            self.assertEqual(ids()[0], c)
            self.assertNotEqual(ids()[1], e)
        for key, value in [("vel_ratio", .1), ("inference_mode", "temporal_ensembling"),
                           ("n_action_steps", 5), ("temporal_ensemble_coeff", .02)]:
            with patch.dict(meta, {key:value}):
                self.assertNotEqual(ids()[0], c)
        (self.ckpt / "dataset_stats.pkl").write_bytes(b"different")
        self.assertNotEqual(ids()[0], c)
        new, _ = ids()
        target = self.root / "scripts/act/integration.py"
        target.parent.mkdir(parents=True)
        target.write_text("different preprocessing")
        self.assertNotEqual(ids()[0], new)

    def test_cli_checks_before_setup(self):
        with patch.object(infer, "_run") as run, patch("sys.stdin.isatty", return_value=True):
            for options in (["--zone", "C2"], ["--experiment", "--zone", "C2", "--basket-position", "right"],
                            ["--experiment", "--trace", "other"], ["--experiment", "--trace-policy-inputs"]):
                with patch("sys.argv", ["act", str(self.ckpt), "--duration", "70", *options]), self.assertRaises(SystemExit):
                    infer.main()
            run.assert_not_called()


class InstrumentationTest(unittest.TestCase):
    def test_debug_capture_keeps_rgb_and_full_temporal_chunks(self):
        from nrmk_il.policies.selection import ControlMode
        from scripts.act.infer_field_trace import PolicyInputCapture

        with TemporaryDirectory() as directory:
            stream = StringIO()
            trace = infer._InferenceTrace(stream, {}, basket_position="left")
            trace.current = {"phase": "policy"}
            trace.rows.append(trace.current)
            capture = trace.policy_inputs = PolicyInputCapture(Path(directory), trace.field)
            capture.cameras = {k: SimpleNamespace(serial=k, last_read={"frame_number": 2})
                               for k in ("cam1", "cam2")}
            capture.begin(trace.current, 1)
            for v in (1, 2):
                capture.image(np.full((2, 2, 3), v, dtype=np.uint8))
            policy = TemporalPolicy.__new__(TemporalPolicy)
            policy.trace = trace
            policy.control_mode = ControlMode.TASK_SPACE
            policy.policy = SimpleNamespace(unnormalize_outputs=lambda d: d)
            policy.ensembler = _TemporalEnsembler(2)
            policy.latest_predictions = []
            trace.export_predictions = policy._export_latest_predictions
            chunk = torch.tensor([[[.2, .1, .3, 1., 0., 0., 0., 1., 0., .75]]]).repeat(1, 2, 1)
            policy._ensemble_output(None, None, ({"actions": chunk}, None))
            trace.save()
            doc = json.loads(stream.getvalue())
            self.assertEqual(doc["frames"][0]["raw_action_chunk"], chunk[0].tolist())
            self.assertEqual(doc["frames"][0]["ensembled_raw_action"], chunk[0, 0].tolist())
            self.assertEqual(doc["frames"][0]["latest_prediction_gripper_command"], 1)
            self.assertEqual(doc["metadata"]["field_trial"]["policy_rgb"]["frames"], 1)
            for i in (1, 2):
                np.testing.assert_array_equal(np.load(Path(directory) / f"cam{i}.npy"), i)

    def test_base_queue_and_temporal_payload(self):
        x = torch.arange(60, dtype=torch.float32).reshape(1, 6, 10)
        session = Experiment(".", "C1")
        session._observe_chunk(None, None, ({"actions": x}, None))
        rows = [{"phase":"policy"} for _ in range(3)]
        for row in rows:
            session.action(row)
        a = compact(rows, temporal=False)
        np.testing.assert_array_equal(a["action_slot"], [0,1,2])
        np.testing.assert_array_equal(a["latest_raw_action"], x[0,:3].numpy())
        self.assertNotIn("ensembled_raw_action", a)
        session = Experiment(".", "C1")
        policy = TemporalPolicy.__new__(TemporalPolicy)
        policy.trace = infer._InferenceTrace(None, {}, basket_position="center", experiment=session)
        policy.ensembler = _TemporalEnsembler(6)
        policy.latest_predictions = None
        baseline = _TemporalEnsembler(6)
        for i in range(10):
            row = {"phase":"policy"}
            policy.trace.current = row
            chunk = x + i
            out = policy._ensemble_output(None, None, ({"actions":chunk}, None))
            session.action(row)
            self.assertTrue(torch.equal(out[0]["actions"], baseline.update(chunk)))
            self.assertEqual(row["action_slot"], 0)
            self.assertTrue(torch.equal(row["latest_raw_action"], chunk[0, 0]))
            self.assertTrue(torch.equal(row["ensembled_raw_action"], out[0]["actions"][0, 0]))

    def test_actual_mark7_write_dedup(self):
        fake = Mock()
        fake.write.side_effect = len
        robot = infer._TaskRobot.__new__(infer._TaskRobot)
        robot.disarm = infer.Event()
        robot.experiment = Experiment(".", "L1")
        robot.trace = Mock()
        robot.gripper_client = Mark7Client(fake)
        flags = []
        for command in [1, 1, 0, 0, 1]:
            row = robot.trace.current = {}
            robot.move_gripper("thread", command)
            flags.append("gripper_sent_s" in row)
            self.assertIn("processing_end_s", row)
        self.assertEqual(flags, [True, False, True, False, True])
        self.assertEqual(fake.write.call_count, 6)
        fake.write.side_effect = OSError("serial failure")
        robot.trace.current = {}
        with self.assertRaises(OSError):
            robot.move_gripper("thread", 0)
        self.assertTrue(robot.trace.current["gripper_error"])
        self.assertNotIn("gripper_sent_s", robot.trace.current)

    def test_missing_send_preserved(self):
        rows = [dict(phase="policy", sdk_acknowledged=False), dict(phase="soft_stop", sdk_sent_host_s=5.,
                                                                 sdk_acknowledged=False, sdk_code="42")]
        a = compact(rows, temporal=False)
        np.testing.assert_array_equal(a["sdk_acknowledged"], [-1, 0])
        np.testing.assert_array_equal(a["phase"], [0,1])
        self.assertEqual(a["sdk_code"][1], 42)
