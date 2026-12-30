"""로봇 팔을 움직이지 않고 Mark7 그리퍼 개방 명령을 한 번 전송합니다."""

import argparse
from contextlib import closing
from fcntl import LOCK_EX, LOCK_NB, flock
import json
from pathlib import Path
import sys

from scripts.act.mark7 import Mark7Client


ROOT = Path(__file__).resolve().parents[2]
PROFILE = Path(__file__).with_name("team-operation.json")


def run():
    port = json.loads(PROFILE.read_text())["devices"]["mark7_port"]
    with (ROOT / ".act_deploy/task_absolute.lock").open("a") as lock:
        flock(lock, LOCK_EX | LOCK_NB)
        with closing(Mark7Client.connect(port)) as gripper:
            gripper.MoveGripper(1)
    print("Mark7 그리퍼 개방 명령 전송 완료.")


if __name__ == "__main__":
    argparse.ArgumentParser(prog="gripopen", description=__doc__).parse_args()
    try:
        run()
    except KeyboardInterrupt:
        sys.exit("gripopen 중단.")
    except BlockingIOError as exc:
        sys.exit(f"제어권 또는 Mark7 포트 사용 상태를 확인하세요.  {exc}")
    except Exception as exc:
        sys.exit(f"gripopen 오류  {exc}")
