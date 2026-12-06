"""STEP 10 standalone Mark7 check using Xbox A/B and the existing serial client."""

import argparse
from contextlib import closing
from time import sleep

from scripts.act.mark7 import Mark7Client
from scripts.act.xbox import EvdevXbox, XboxDevice


def check_mark7(port, xbox_path, share_code):
    with closing(EvdevXbox.connect(xbox_path, share_code=share_code)) as source, closing(
        Mark7Client.connect(port)
    ) as mark7:
        poll_s = 0.05
        # Only poll buttons. The TCP target calculation never runs in this check.
        xbox = XboxDevice(source, control_dt=poll_s, max_pos_speed=0.010, max_rot_speed=0.020)
        print("Mark7: A = Grasp (0), B = Open (1). Ctrl+C exits.", flush=True)
        while True:
            xbox.poll_operator()
            if xbox.last_error is not None:
                raise RuntimeError(xbox.last_error)
            grasp_edge, open_edge = xbox._gripper_edges
            if grasp_edge or open_edge:
                value = int(open_edge)
                name = "Open" if open_edge else "Grasp"
                duplicate = value == mark7.last_written_command
                mark7.MoveGripperWThread(gripper_value=value)
                if duplicate:
                    print(f"{name} ({value}): duplicate, no write", flush=True)
                else:
                    print(f"{name} ({value}): serial write complete (2 packets). "
                          "Verify physical motion separately.", flush=True)
            sleep(poll_s)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="Mark7 serial device path")
    parser.add_argument("--xbox", required=True, help="Xbox evdev device path")
    parser.add_argument("--share-code", type=int)
    args = parser.parse_args()
    try:
        check_mark7(args.port, args.xbox, args.share_code)
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
