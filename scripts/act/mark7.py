"""ROS-free Mark7 transport and binary commands for the official Robot."""

import fcntl
from numbers import Real
import os
from pathlib import Path
import termios
from threading import Lock

import yaml


BASE_PRESETS = (Path(__file__).resolve().parents[2]
                / "ros2_ws/src/capstone_mark7/config/mark7.yaml")


def build_packet(positions, speed_raw, current_raw):
    # The Base encoder lives in a ROS node. Keep the same wire format here.
    if len(positions) != 6 or not (0 <= speed_raw <= 255 and 0 <= current_raw <= 255):
        raise ValueError("Expected six positions and speed/current bytes")
    raw = [max(1, min(255, (int(steps) + 21) // 2)) for steps in positions]
    return bytes([0xFF, 0x3F, speed_raw, current_raw, *raw, 1])


class SerialTransport:
    def __init__(self, path):
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            attrs = termios.tcgetattr(self.fd)
            attrs[:6] = [0, 0, termios.CS8 | termios.CLOCAL | termios.CREAD,
                         0, termios.B115200, termios.B115200]
            attrs[6][termios.VMIN] = attrs[6][termios.VTIME] = 0
            termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
            termios.tcflush(self.fd, termios.TCIOFLUSH)
        except Exception:
            os.close(self.fd)
            raise

    def write(self, data):
        return os.write(self.fd, data)

    def close(self):
        os.close(self.fd)


class Mark7Client:
    # The official Robot exposes these fields even when a policy doesn't use them.
    gripper_pos = None
    is_grasping = None

    def __init__(self, transport, *, presets=BASE_PRESETS):
        settings = yaml.safe_load(Path(presets).read_text())["mark7_node"]["ros__parameters"]
        self._packets = {
            command: build_packet(settings[name], settings["speed_raw"], settings["current_raw"])
            for command, name in ((1, "open_position"), (0, "grasp_position"))
        }
        self._transport = transport
        self._lock = Lock()
        self._closed = False
        self.last_written_command = None

    @classmethod
    def connect(cls, path, *, presets=BASE_PRESETS):
        transport = SerialTransport(path)
        try:
            return cls(transport, presets=presets)
        except Exception:
            transport.close()
            raise

    def MoveGripper(self, gripper_value):
        if not isinstance(gripper_value, Real) or gripper_value not in (0, 1):
            raise ValueError("Mark7 accepts 1 (open) or 0 (grasp)")
        with self._lock:
            if self._closed:
                raise RuntimeError("Mark7 transport is closed")
            if gripper_value == self.last_written_command:
                return
            self.last_written_command = None
            packet = self._packets[gripper_value]
            for _ in range(2):
                remaining = packet
                while remaining:
                    written = self._transport.write(remaining)
                    if not 0 < written <= len(remaining):
                        raise OSError("Invalid Mark7 serial write length")
                    remaining = remaining[written:]
            self.last_written_command = int(gripper_value)

    # Nonblocking FD writes run synchronously so errors reach the official caller.
    MoveGripperWThread = MoveGripper
    MoveGripperWOThread = MoveGripper

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                self._transport.close()
