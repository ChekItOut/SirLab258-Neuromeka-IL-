"""Timing metadata alongside the official RGB recordings."""

import json
from threading import Event, Lock, Thread
from time import monotonic

import numpy as np
import pyrealsense2 as rs


class TimedCamera:
    """RGB-only Recorder camera with the interface used by the official Collector."""

    def __init__(self, serial):
        self.serial = serial
        self._pipeline = None
        self._thread = None
        self._stopping = Event()
        self._lock = Lock()
        self._error = None
        self._published = (None, None)
        self.last_read = None

    @property
    def _thread_running(self):
        # The official Scheduler checks this before calling start() on an injected camera.
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if self._error is not None:
            raise RuntimeError(self._error)
        if self._thread_running:
            return
        try:
            config = rs.config()
            config.enable_device(self.serial)
            config.enable_stream(rs.stream.color, 640, 480, rs.format.rgb8, 60)
            pipeline = rs.pipeline()
            profile = pipeline.start(config)
            self._pipeline = pipeline
            intr = profile.get_stream(rs.stream.color).as_video_stream_profile().get_intrinsics()
            self._intrinsics = np.array([[intr.fx, 0., intr.ppx], [0., intr.fy, intr.ppy], [0., 0., 1.]])
            self._stopping.clear()
            self._thread = Thread(target=self._capture, name=f"RGB-{self.serial}", daemon=True)
            self._thread.start()
        except Exception as exc:
            self._error = f"RealSense {self.serial} RGB initialization failed: {exc}"
            try:
                self.stop()
            except Exception as cleanup_error:
                self._error += f" (cleanup failed: {cleanup_error})"
            raise RuntimeError(self._error) from exc

    def _capture(self):
        try:
            while not self._stopping.is_set():
                started = monotonic()
                frames = self._pipeline.wait_for_frames()
                received = monotonic()
                rgb = frames.get_color_frame()
                if not rgb:
                    raise RuntimeError("frameset has no color frame")
                image = np.asanyarray(rgb.get_data()).copy()
                metadata = {
                    "received_host_s": received,
                    "frame_number": rgb.get_frame_number(),
                    "source_ms": rgb.get_timestamp(),
                    "source_domain": str(rgb.get_frame_timestamp_domain()),
                }
                with self._lock:
                    self._published = image, metadata
                # Match the official Handler's 30 ms publication interval.
                self._stopping.wait(max(0., .03 - (monotonic() - started)))
        except Exception as exc:
            if not self._stopping.is_set():
                with self._lock:
                    self._error = f"RealSense {self.serial} RGB capture failed: {exc}"

    @property
    def ready(self):
        with self._lock:
            if self._error is not None:
                raise RuntimeError(self._error)
            return self._published[0] is not None

    def get_all(self):
        with self._lock:
            if self._error is not None:
                raise RuntimeError(self._error)
            image, self.last_read = self._published
            if image is None:
                return None
            return {"rgb": image.copy(), "intrinsics": self._intrinsics.copy()}

    def preview_rgb(self):
        with self._lock:
            return self._published[0]

    def stop(self):
        self._stopping.set()
        try:
            if self._pipeline is not None:
                self._pipeline.stop()
        finally:
            if self._thread is not None and self._thread.ident is not None:
                self._thread.join()
            self._thread = self._pipeline = None
            with self._lock:
                self._published = (None, None)
                self.last_read = None


class RecordingTiming:
    def __init__(self, directory, cameras, *, action_source=None, joint_solver=None, control_dt_s=None):
        self.directory = directory
        self.cameras = cameras
        self.action_source = action_source
        self.joint_solver = joint_solver
        self.control_dt_s = control_dt_s
        self.reset()

    def reset(self):
        self.rows = []
        self.frame = None
        self._last_ack_at = None
        self._initial_action_ack_at = None

    def begin_frame(self):
        self.frame = {"frame_host_s": monotonic()}

    def observe_robot(self):
        # The first GetControlData in the official buffer supplies the recorded joints/TCP.
        if self.frame is not None and "robot_observed_host_s" not in self.frame:
            self.frame["robot_observed_host_s"] = monotonic()

    def arm_action(self, sent_at, *, accepted_at=None):
        self._last_ack_at = monotonic() if accepted_at is None else accepted_at
        self.frame.update(
            arm_sent_host_s=sent_at, arm_accepted_host_s=self._last_ack_at,
            camera={name: camera.last_read for name, camera in self.cameras.items()},
        )
        self.rows.append(self.frame)

    def hold_action(self, *, accepted_at=None):
        """A recorded observation may reuse a previously ACKed relative target."""
        if not self.rows and accepted_at is not None:
            self._initial_action_ack_at = self._last_ack_at = accepted_at
        if self._last_ack_at is not None:
            self.frame.update(
                arm_sent_host_s=None, arm_accepted_host_s=None, action_source_ack_host_s=self._last_ack_at,
                camera={name: camera.last_read for name, camera in self.cameras.items()},
            )
            self.rows.append(self.frame)

    def gripper_done(self):
        if self.rows and self.rows[-1] is self.frame:
            self.frame["gripper_done_host_s"] = monotonic()

    def save(self, episode_id, frames):
        if len(self.rows) != frames:
            raise ValueError(f"Episode {episode_id}: {len(self.rows)} timing rows for {frames} recorded frames")
        path = self.directory / f"{episode_id}.json"
        with path.open("x", encoding="utf-8") as output:
            metadata = {"episode": episode_id, "clock": "host monotonic seconds", "frames": self.rows}
            if self._initial_action_ack_at is not None:
                metadata["initial_action_ack_host_s"] = self._initial_action_ack_at
            if self.action_source is not None:
                metadata["action_source"] = self.action_source
            if self.joint_solver is not None:
                metadata["joint_solver"] = self.joint_solver
            if self.control_dt_s is not None:
                metadata["control_dt_s"] = self.control_dt_s
            json.dump(metadata, output, allow_nan=False)
        print(f"Timing saved to {path}", flush=True)
