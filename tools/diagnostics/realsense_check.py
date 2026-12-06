"""Measure both configured ACT cameras through the official RealSense handler."""

import argparse
from contextlib import ExitStack
from math import isfinite
from pathlib import Path
from time import monotonic, sleep

import numpy as np
import pyrealsense2 as rs
import yaml

from perception.realsense import RealsenseCamHandler


DEVICES = Path(__file__).resolve().parents[2] / "ros2_ws/src/capstone_teleop/config/devices.yaml"


class CountedHandler(RealsenseCamHandler):
    """Count newly published frames without polling the SDK a second time."""

    received = 0
    error = None

    def _update_measurement(self):
        previous = self.camera.color_image
        try:
            super()._update_measurement()
        except Exception as exc:
            self.error = exc
            self._thread_running = False
            return
        # update_data() keeps the previous image when either source frame is missing.
        if self.camera.color_image is not previous:
            self.received += 1

    def stop(self):
        if hasattr(self, "camera"):
            super().stop()


def check_workers(cameras):
    for name, camera in cameras.items():
        if camera.error is not None:
            raise RuntimeError(f"{name} failed to publish a frame") from camera.error


def describe_camera(name, camera, count, elapsed, include_depth):
    profile = camera.camera.pipeline.get_active_profile()
    device = profile.get_device()
    serial = device.get_info(rs.camera_info.serial_number)
    color = profile.get_stream(rs.stream.color).as_video_stream_profile()
    depth = profile.get_stream(rs.stream.depth).as_video_stream_profile()
    frame = camera.get_all()
    rgb = frame["rgb"]
    expected_rgb = (color.height(), color.width(), 3)
    if color.format() != rs.format.rgb8 or rgb.shape != expected_rgb or rgb.dtype != np.uint8:
        raise RuntimeError(f"{name} unexpected RGB format: {color.format()}, {rgb.shape}, {rgb.dtype}")
    if frame["intrinsics"].shape != (3, 3):
        raise RuntimeError(f"{name} invalid RGB intrinsics shape: {frame['intrinsics'].shape}")
    print(f"{name} serial={serial} RGB active={color.width()}x{color.height()} "
          f"{color.format()} {color.fps()} FPS, array={rgb.shape} {rgb.dtype}, "
          f"received={count} in {elapsed:.2f}s ({count / elapsed:.2f} FPS)")
    print(f"{name} Depth active={depth.width()}x{depth.height()} {depth.format()} {depth.fps()} FPS")
    if include_depth:
        image = frame["depth"]
        if image.shape != expected_rgb[:2] or image.dtype != np.float32:
            raise RuntimeError(f"{name} unexpected aligned Depth: {image.shape}, {image.dtype}")
        print(f"{name} aligned Depth array={image.shape} {image.dtype} metres, "
              f"nonzero={np.count_nonzero(image)}/{image.size}")
    return rgb


def capture(seconds, include_depth):
    devices = yaml.safe_load(DEVICES.read_text())
    cameras = {}
    with ExitStack() as cleanup:
        for name in ("cam1", "cam2"):
            camera = CountedHandler(serial_number=devices[f"{name}_serial"], align=True,
                                    clipping_distance_m=1.)
            cleanup.callback(camera.stop)
            cameras[name] = camera
            camera.start()
        deadline = monotonic() + 8.
        while not all(camera.received for camera in cameras.values()):
            check_workers(cameras)
            if monotonic() >= deadline:
                pending = ", ".join(name for name, camera in cameras.items() if not camera.received)
                raise RuntimeError(f"No first frame from {pending}")
            sleep(0.05)
        start = monotonic()
        baseline = {name: camera.received for name, camera in cameras.items()}
        sleep(seconds)
        elapsed = monotonic() - start
        counts = {name: camera.received - baseline[name] for name, camera in cameras.items()}
        check_workers(cameras)
        for name, count in counts.items():
            if not count:
                raise RuntimeError(f"{name} received no new frames in {elapsed:.2f}s")
        return {
            name: describe_camera(name, camera, counts[name], elapsed, include_depth)
            for name, camera in cameras.items()
        }


def resize_difference(rgb):
    import cv2
    import torch
    from torchvision.transforms import Resize

    # Reproduce the STEP 08 RGB comparison with no crop or augmentation.
    train = torch.from_numpy(cv2.resize(rgb, (224, 224))).permute(2, 0, 1).float() / 255.
    deploy = Resize((224, 224))(torch.from_numpy(rgb.astype(np.float32)).permute(2, 0, 1)) / 255.
    difference = (train - deploy).abs()
    return tuple(train.shape), difference.max().item(), difference.mean().item()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=5., help="dual-camera receive window")
    parser.add_argument("--depth", action="store_true", help="also validate the aligned Depth arrays")
    parser.add_argument("--compare-preprocess", action="store_true",
                        help="compare OpenCV and TorchVision RGB resizing after closing both cameras")
    args = parser.parse_args()
    if not isfinite(args.seconds) or args.seconds <= 0:
        parser.error("--seconds must be finite and positive")
    frames = capture(args.seconds, args.depth)
    if args.compare_preprocess:
        for name, rgb in frames.items():
            shape, maximum, mean = resize_difference(rgb)
            print(f"{name} float32 CHW={shape}, train/deploy RGB resize max_abs={maximum:.6f}, "
                  f"mean_abs={mean:.6f} on [0, 1]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
