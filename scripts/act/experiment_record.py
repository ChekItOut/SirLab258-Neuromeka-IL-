"""Optional field evaluations. The recovery CLI never imports a robot controller."""

import argparse
import json
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import sys
from time import monotonic
from uuid import uuid4

from .experiment_context import describe_context, PROTOCOL
from .experiment_store import atomic, Store
from .experiment_zones import AREAS, ZONE_HINT, ZONE_REGION


ROOT = Path(__file__).resolve().parents[2]


def _now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def choose_zone(supplied, area):
    while True:
        value = supplied if supplied is not None else input(f"바구니 구역 [{ZONE_HINT}] > ")
        zone = value.strip().upper()
        region = ZONE_REGION.get(zone)
        if region is not None and area in (None, AREAS[region]):
            return zone, AREAS[region]
        message = (f"구역은 {ZONE_HINT} 중 하나를 입력해 주세요." if region is None
                   else f"{zone}은 --basket-position {AREAS[region]}에 해당합니다.")
        if supplied is not None:
            raise ValueError(message)
        print(message)


def ask_detail(previous=None):
    # Enable the terminal's multibyte line editor only after device cleanup.
    # Both deployment libedit and GNU readline support history recall with Up.
    recall = ""
    if sys.stdin.isatty() and sys.stdout.isatty():
        try:
            import readline
        except ImportError:
            pass
        else:
            if previous and previous.isprintable():
                readline.add_history(previous)
            recall = "↑ 불러와 수정 / "

    detail = previous if previous and previous.isprintable() else None
    while True:
        if detail:
            print(f"실패 상세 확인  {detail}")
            value = input(f"[Enter 저장 / {recall}새 문장 입력] > ")
            if value == "":
                return detail
        else:
            value = input("실패 상세 (한 줄) > ")
        detail = value.strip()
        if not detail or not detail.isprintable():
            print("빈 문장이나 깨진 문자, 제어 문자는 저장할 수 없습니다. 다시 입력해 주세요.")
            detail = None


def ask_result():
    while True:
        result = input("결과 [S 성공 / F 실패 / N 평가 제외·Trace 삭제] > ").strip().upper()
        if result in ("S", "N"):
            return result, None
        if result == "F":
            return result, ask_detail()


def edit_detail_interactive(store, trial_id):
    if trial_id is None:
        rows = sorted((r for r in store.trials() if r["status"] == "confirmed" and r["result"] == "F"),
                      key=lambda r: r["started_at"])
        if not rows:
            print("정정할 실패 기록이 없습니다.")
            return
        for i, row in enumerate(rows, 1):
            model = json.loads((store.base / "models" / (row["model_id"] + ".json")).read_bytes())
            print(f"{i:3}  {model['name']} Trial {row['number']:03d}  {row['zone']}  {row['detail']!r}")
        choice = input("정정할 목록 번호 (Enter 취소) > ").strip()
        if not choice:
            return
        if not choice.isdecimal() or not 1 <= int(choice) <= len(rows):
            raise ValueError("목록의 번호를 선택해 주세요.")
        row = rows[int(choice) - 1]
    else:
        row = json.loads(store.path(trial_id).read_bytes())
        if row["id"] != trial_id or row["status"] != "confirmed" or row["result"] != "F":
            raise ValueError("확정된 실패 기록만 정정할 수 있습니다.")
    print(row["started_at"], row["zone"], row["checkpoint"])
    detail = ask_detail(row["detail"])
    if detail == row["detail"]:
        print("변경 사항이 없습니다.")
        return
    store.edit_detail(row["id"], row["detail"], detail)
    print(f"실패 상세 정정 완료  {row['id']}")


def score_interactive(store, trial_id):
    try:
        result, detail = ask_result()
    except (KeyboardInterrupt, EOFError):
        with store.locked():
            store.refresh()
        print(f"\n미판정 보존. .venv_deploy/bin/python -B -m scripts.act.experiment_record score {trial_id}")
        return
    row = store.score(trial_id, result, detail)
    if result == "N":
        print("평가 제외. 실행 이력만 보존했습니다.")
    else:
        print(f"Trial {row['number']:03d}  {row['zone']}  {result}  {row['trace']}")


class Experiment:
    """Callbacks inside the control thread only borrow existing data or read the host clock."""

    def __init__(self, root, zone):
        self.store = Store(root)
        zone, area = choose_zone(zone, None)
        self.row = dict(schema=1, protocol=PROTOCOL, id=uuid4().hex, zone=zone,
                        basket_position=area, status="running", result=None,
                        started_at=_now(), started_host_s=monotonic())
        self.trace = None
        self.cameras = {}
        self.released = False
        self._raw = None
        self._slot = 0
        self._hook = None

    def __enter__(self):
        self.store.begin(self.row)
        return self

    def prepare(self, checkpoint, policy, limits, cameras):
        from .experiment_model import describe_model

        model = describe_model(checkpoint, self.store.root / "tmp/act/runs")
        cfg, env = describe_context(self.store.root, checkpoint, self.trace.metadata, limits, cameras)
        self.row["checkpoint"] = str(checkpoint)
        self.store.register(self.row, model, cfg, env)
        if cfg["mode"] == "base":
            self._hook = policy.policy.model.register_forward_hook(self._observe_chunk)
        print(f"평가 {self.row['id']}  {model['name']}  epoch {model['epoch']}  {self.row['zone']}  "
              f"{cfg['mode']}  {env['layout']} / {env['basket']} / {env['contents']}", flush=True)
        for warning in model.get("warnings", []):
            print(f"모델 메타데이터 주의  {warning}", file=sys.stderr)

    def _observe_chunk(self, _module, _inputs, result):
        # Match the pinned ACT action queue, including configs with n_action_steps != 10.
        self._raw = result[0]["actions"][0].detach()
        self._slot = 0

    def initial(self, state):
        if "initial" not in self.row:
            self.row["initial"] = {"tcp_mm_deg": state["p"], "q_deg": state["q"], "host_s": monotonic()}

    def observe(self, row):
        row["camera"] = {key: cam.last_read for key, cam in self.cameras.items()}

    def action(self, row):
        if "ensembled_raw_action" in row:
            row["action_slot"] = 0
        elif self._raw is not None:
            row["action_slot"] = self._slot
            row["latest_raw_action"] = self._raw[self._slot]
            self._slot += 1

    def __exit__(self, exc_type, exc, tb):
        if self._hook is not None:
            self._hook.remove()
        try:
            self._finish(exc)
        except Exception as error:
            # Never replace a durable pending/confirmed decision if postprocessing fails.
            try:
                path = self.store.path(self.row["id"])
                if json.loads(path.read_bytes())["status"] == "running":
                    self.row.update(status="error", record_error=str(error))
                    self.row.pop("metrics", None)
                    self.store.stage(self.row)
            except Exception as save_error:
                print(f"평가 오류 이력 저장 실패  {save_error}", file=sys.stderr)
            if exc is None:
                raise
            # Preserve the original controller error and exit status.
            print(f"평가 기록 처리 오류 ({self.row['id']}) {error}", file=sys.stderr)

    def _finish(self, exc):
        row = self.row
        field = self.trace.field if self.trace else {}
        rows = self.trace.rows if self.trace else []
        reason = field.get("termination", "not_started")
        if reason == "controller_finished":
            if field.get("loop_exit") == "TASK_IN_PROGRESS":
                reason = "duration_elapsed"
            elif field.get("loop_exit") == "TASK_FINISH":
                reason = "policy_finished"
        if exc is not None and reason != "controller_error":
            reason = "session_error"
        row.update(ended_at=_now(), ended_host_s=monotonic(), termination=reason,
                   controller_error=field.get("controller_error") or (str(exc) if exc else None),
                   stop_confirmed=field.get("stop_confirmed", False), resources_released=self.released)
        for key in ("stop_started_s", "cat2_requested_s", "stop_finished_s", "loop_exit", "ga12_drive_checks"):
            if key in field:
                row[key] = field[key]
        # Keep technical evidence even when cleanup prevents scoring or NPZ export.
        states = {v for r in rows for v in (r.get("observed_op_state"), r.get("send_gate", {}).get("op_state"))
                  if isinstance(v, int) and v >= 0}
        # Pinned ROBOT_STATE.STOP / VIOLATE / COLLISION. CAT2 fallback is separate.
        row["safety_stop"] = bool(states & {0, 2, 8}) if states else None
        if rows and rows[-1].get("send_gate") and "sdk_sent_host_s" not in rows[-1]:
            # Preserve the existing readback on the interrupted send, even if no RPC followed.
            row["last_unsent_gate"] = rows[-1]["send_gate"]
        attempted = [r for r in rows if "sdk_sent_host_s" in r]
        row["command_error"] = (any(not r.get("sdk_acknowledged") or r.get("gripper_error") for r in attempted)
                                if attempted else None)
        if not rows:
            row["status"] = "error" if exc else "aborted"
            self.store.stage(row)
            return
        if not row["stop_confirmed"] or not self.released:
            # No blocking result input or bulk export if cleanup was unsuccessful.
            print(f"정지 또는 장비 해제 미확인. 채점 중단  {row['controller_error'] or reason}",
                  file=sys.stderr, flush=True)
            row["status"] = "error"
            self.store.stage(row)
            return

        from .experiment_trace import compact
        from .experiment_metrics import compute_metrics
        import numpy as np

        meta = self.trace.metadata
        arrays = compact(rows, temporal=meta.get("inference_mode") == "temporal_ensembling")
        path = self.store.trace_path(row["id"])
        path.parent.mkdir(parents=True, exist_ok=False)
        with atomic(path) as stream:
            np.savez_compressed(stream, **arrays)
        row.update(trace=str(path.relative_to(self.store.root)), trace_sha256=sha256(path.read_bytes()).hexdigest(),
                   trace_bytes=path.stat().st_size)
        row["status"] = "pending"
        try:
            row["metrics"] = compute_metrics(arrays, meta["control_dt_s"])
        except Exception as error:
            row["metrics_error"] = str(error)
            print(f"지표 계산 실패, 원본 Trace 보존 ({error})", file=sys.stderr)
        self.store.stage(row)
        print(f"정지 및 장비 해제 확인. 평가 기록 {row['id']}  {row['trace_bytes']/2**20:.3f} MiB")
        if exc is not None:
            print(f"제어 오류  {exc}", file=sys.stderr)
        score_interactive(self.store, row["id"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("rebuild", help="Regenerate EXPERIMENT_RECORD.md from new trial files")
    commands.add_parser("pending", help="List unscored, interrupted or erroneous sessions")
    commands.add_parser("score", help="Finish a pending score").add_argument("trial_id")
    edit = commands.add_parser("edit-detail", help="Correct a confirmed failure note, preserving its history")
    edit.add_argument("trial_id", nargs="?", help="Trial UUID (omit to select from a list)")
    args = parser.parse_args()
    store = Store(ROOT)
    if args.command == "rebuild":
        store.rebuild()
    elif args.command == "edit-detail":
        try:
            edit_detail_interactive(store, args.trial_id)
        except (KeyboardInterrupt, EOFError):
            print("\n정정 취소")
        except (FileNotFoundError, ValueError) as error:
            parser.error(str(error))
    elif args.command == "pending":
        for row in sorted(store.trials(), key=lambda r: r["started_at"]):
            if row["status"] in ("running", "error", "pending"):
                print(row["id"], row["started_at"], row["zone"], row["status"], row.get("termination", ""))
    else:
        row = store.path(args.trial_id)
        data = json.loads(row.read_bytes())
        if data["status"] != "pending":
            parser.error("Only a pending stopped session may be scored")
        print(data["started_at"], data["zone"], data["termination"], data["checkpoint"])
        score_interactive(store, args.trial_id)


if __name__ == "__main__":
    main()
