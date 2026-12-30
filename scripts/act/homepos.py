"""녹화 없이 Indy7을 Recorder Home으로 한 번 이동합니다. 정지 요청은 숫자 0~9 또는 Xbox Share."""

import argparse
from contextlib import ExitStack, closing
from copy import deepcopy
from dataclasses import replace
import os
from select import select
import signal
import sys
import termios
from tempfile import TemporaryDirectory
import tty


ROBOT_IP = "10.42.0.52"


def home_once(session, fd):
    from scripts.act.xbox import OperatorRequest

    # Use the Recorder's interrupt checks before MoveJ and while awaiting arrival.
    # Never interrupt the actual CAT2 request or its Idle confirmation.
    def pending():
        if session._stopping or session.shutdown:
            return None
        if os.tcgetpgrp(fd) != os.getpgrp():
            return signal.SIGHUP
        if select([fd], [], [], 0)[0]:
            keys = os.read(fd, 4096)
            if not keys or any(48 <= key <= 57 for key in keys):
                return signal.SIGINT
        return None

    with ExitStack() as cleanup:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGTSTP, signal.SIGQUIT):
            cleanup.callback(signal.signal, sig, signal.signal(sig, session._signal))
        session._pending_signal = pending
        cleanup.callback(setattr, session, "_pending_signal", None)
        try:
            arrived = session.home(OperatorRequest.HOME)
        except KeyboardInterrupt:
            arrived = False
        if arrived and session.stop_confirmed:
            print("Home 도착 및 정지 확인.")
            return 0
        if session.stop_confirmed:
            print("Home 미완료. 정지 확인.", file=sys.stderr)
        else:
            print("Home 미완료. 정지 미확인 시 현장 비상정지 절차를 사용하세요.", file=sys.stderr)
        if session.error:
            print(session.error, file=sys.stderr)
        return 1


def run(fd):
    from communication.robot import Robot
    from data_collector.config import CONFIGS
    from evdev import ecodes
    from helper.config_utils import CAMERA_CONFIG
    from scripts.act.collect import ROOT, _REVIEWED_HOME, _REVIEWED_WORK_START, load_record_profile
    from scripts.act.task_absolute import ArmStart, guarded_xbox_scheduler
    from scripts.act.team_joint import TeamJointTeleop
    from scripts.act.xbox import EvdevXbox, XboxDevice

    _, spec, limits = load_record_profile(None, None)
    home = limits.home
    if (spec.get("controller") != "team_qp" or home is None or home.joints_deg != _REVIEWED_HOME
            or home.vel_ratio > 40 or home.acc_ratio > 10 or home.tolerance_deg > 0.5):
        raise ValueError("Recorder Home 설정을 확인하세요.")
    devices = spec["devices"]
    team = TeamJointTeleop()
    dt = 1. / team.parameters["control_hz"]
    config = deepcopy(CONFIGS["default"])
    config.robot_config = replace(config.robot_config, control_dt=dt)
    config.task_config.camera_config = CAMERA_CONFIG(cam_params={})
    config.data_to_collect["camera"] = {}
    with TemporaryDirectory() as work, closing(EvdevXbox.connect(
            devices["xbox"], share_code=devices.get("share_code"))) as source:
        if source.device.info.bustype != ecodes.BUS_USB:
            raise ValueError("유선 Xbox를 연결하세요.")
        config.task_config.data_config.data_dir = config.task_config.data_config.data_viz_dir = work
        xbox = XboxDevice(source, control_dt=dt, **spec["xbox"])
        robot = Robot(robot_ip=ROBOT_IP, gripper_config=None)
        with guarded_xbox_scheduler(
                config, robot=robot, xbox=xbox, mark7=None, limits=limits,
                lock_path=ROOT / ".act_deploy/task_absolute.lock",
                work_start_route=ArmStart(_REVIEWED_WORK_START, tolerance_deg=0.5),
                team_controller=team, operational_team=True) as session:
            if not session._is_approved_ga12():
                raise RuntimeError("Indy7 GA12 제어기 확인 실패.")
            return home_once(session, fd)


def main():
    parser = argparse.ArgumentParser(prog="homepos", description=__doc__)
    parser.parse_args()
    fd = sys.stdin.fileno()
    if not sys.stdin.isatty() or not sys.stdout.isatty() or os.tcgetpgrp(fd) != os.getpgrp():
        parser.error("활성 터미널에서 직접 실행하세요.")
    print(f"Indy7 {ROBOT_IP} → Home 1회. 중단하려면 숫자 0~9 또는 Xbox Share를 누르세요.", flush=True)
    original = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd, termios.TCSANOW)
        return run(fd)
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, original)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BlockingIOError:
        sys.exit("제어권을 얻지 못했습니다. Recorder와 추론 프로그램을 확인하세요.")
    except KeyboardInterrupt:
        sys.exit("homepos 취소.")
    except Exception as exc:
        sys.exit(f"homepos 오류  {exc}")
