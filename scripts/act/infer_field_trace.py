"""Optional read-only SDK samples for a labeled ACT field trace."""

from contextlib import contextmanager
from threading import Event, Thread
from time import monotonic

import grpc
import numpy as np

from scripts.act.task_absolute import _DeadlineStub, _ack


_SAMPLE_PERIOD_S = 0.2
_SAFETY_SAMPLE_EVERY = 5


class PolicyInputCapture:
    """Hold the exact resized RGB inputs in memory and write them after DISARM."""

    def __init__(self, directory, field):
        self.directory = directory
        self.field = field
        self.cameras = {}
        self.rows = []
        self.images = []
        self.row = None

    def begin(self, row, prev_gripper):
        self.row = row
        self.images = []
        row["policy_prev_gripper_command"] = prev_gripper
        row["camera"] = {name: camera.last_read for name, camera in self.cameras.items()}

    def image(self, rgb):
        self.images.append(rgb)
        if len(self.images) == len(self.cameras):
            self.row["policy_rgb_index"] = len(self.rows)
            self.rows.append(tuple(self.images))

    def save(self):
        info = {
            "directory": self.directory.name,
            "frames": len(self.rows),
            "pixel_format": "RGB uint8, resized to policy input before division by 255",
            "cameras": {name: {"serial": str(camera.serial), "file": f"{name}.npy"}
                        for name, camera in self.cameras.items()},
        }
        self.field["policy_rgb"] = info
        if not self.rows:
            return
        for index, camera in enumerate(info["cameras"].values()):
            path = self.directory / camera["file"]
            images = np.lib.format.open_memmap(path, mode="w+", dtype=np.uint8,
                                              shape=(len(self.rows), *self.rows[0][index].shape))
            for tick, row in enumerate(self.rows):
                images[tick] = row[index]
            images.flush()
            del images
        self.rows.clear()


def _read(sdk, method, fields):
    row = {"requested_host_s": monotonic()}
    try:
        data = _ack(getattr(sdk, method)(), method, read=True)
        row.update({key: data[key] for key in fields if key in data})
    except (AttributeError, RuntimeError, grpc.RpcError) as exc:
        row["error"] = str(exc) or type(exc).__name__
    finally:
        row["observed_host_s"] = monotonic()
    return row


@contextmanager
def sample_controller(arm, field):
    """Keep extra RPCs outside the inference thread and stop sampling before SDK close."""
    sdk = arm._sdk
    original_device = sdk.device
    sdk.device = _DeadlineStub(original_device, arm.limits.rpc_s)
    quit_sampling = Event()
    state_samples, safety_samples = [], []
    safety_fields = ("auto_mode", "reduced_mode", "enabler_pressed", "safety_state")
    field["sdk_diagnostics"] = diagnostics = {
        "state_period_s": _SAMPLE_PERIOD_S,
        "safety_period_s": _SAMPLE_PERIOD_S * _SAFETY_SAMPLE_EVERY,
        "get_control_state": state_samples,
        "get_safety_control_data": safety_samples,
    }

    def sample():
        ticks = 0
        state_available = safety_available = True
        while (state_available or safety_available) and not quit_sampling.wait(_SAMPLE_PERIOD_S):
            if not arm.owns_teleop:
                continue
            if state_available:
                row = _read(sdk, "get_control_state", ("q", "qdes", "manipulability"))
                state_samples.append(row)
                state_available = "error" not in row
                if state_available and len(row.get("qdes", ())) != 6:
                    row["qdes"] = None
                    row["error"] = "GetControlState did not return six joint targets"
                    state_available = False
            if safety_available and ticks % _SAFETY_SAMPLE_EVERY == 0 and arm.owns_teleop:
                row = _read(sdk, "get_safety_control_data", safety_fields)
                safety_samples.append(row)
                safety_available = "error" not in row
            ticks += 1

    try:
        diagnostics["safety_limits"] = _read(sdk, "get_safety_limits", (
            "joint_lower_limits", "joint_upper_limits", "tcp_speed_limit", "tcp_speed_limit_ratio",
            "tcp_force_limit", "tcp_force_limit_ratio", "power_limit", "power_limit_ratio",
        ))
        worker = Thread(target=sample, name="act-field-readback")
        worker.start()
        try:
            yield
        finally:
            quit_sampling.set()
            worker.join()
            diagnostics["final_stop_state"] = _read(sdk, "get_stop_state", ("category",))
            diagnostics["final_violation"] = _read(sdk, "get_violation_data", (
                "violation_code", "violation_id", "violation_str", "j_index", "i_args", "f_args",
            ))
            diagnostics["final_safety_state"] = _read(sdk, "get_safety_control_data", safety_fields)
    finally:
        sdk.device = original_device
