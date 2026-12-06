"""Check the official RGB episode schema and report recording timing."""

import argparse
from datetime import datetime, timezone
from fcntl import LOCK_EX, LOCK_NB, flock
import json
from math import isfinite
from pathlib import Path
import re
import sys
from uuid import uuid4

import h5py
import numpy as np

TASK = "capstone_act_rgb"
CAMERAS = ("cam1", "cam2")
DEFAULT_ROOT = Path(__file__).resolve().parents[2] / "tmp/act/datasets"
CONTRACT = {
    "name": TASK,
    "version": 1,
    "official_il_commit": "6d3e1bb9bfe7e4886f83141c443df39f7078fad0",
    "cameras": list(CAMERAS),
    "rgb_shape": [480, 640, 3],
    "control": "task_absolute_mm_deg",
    "gripper": {"grasp": 0, "open": 1},
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _write_manifest(directory, manifest):
    pending = directory / f".manifest-{uuid4().hex}.json"
    try:
        with pending.open("x", encoding="utf-8") as stream:
            json.dump(manifest, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
        pending.replace(directory / "manifest.json")
    finally:
        pending.unlink(missing_ok=True)


def dataset_path(root, dataset_id):
    if re.fullmatch(r"[0-9a-f]{12}", dataset_id) is None:
        raise ValueError("Expected a 12-character Dataset ID")
    path = root.resolve() / dataset_id
    if path.is_symlink() or path.resolve() != path:
        raise ValueError(f"Dataset path must be a real directory: {path}")
    return path


def read_manifest(path):
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    if manifest["dataset_id"] != path.name or manifest["contract"] != CONTRACT:
        raise ValueError(f"Dataset ID or contract mismatch: {path}")
    return manifest


def create_dataset(root, name):
    name = name.strip()
    if not name:
        raise ValueError("Enter a dataset name")
    path = dataset_path(root, uuid4().hex[:12])
    path.mkdir(parents=True)
    _write_manifest(path, {"dataset_id": path.name, "name": name, "created_at": _now(),
                           "contract": CONTRACT, "episodes": []})
    return path.name


def list_datasets(root):
    return [(item["dataset_id"], item["name"]) for path in sorted(root.glob("*/manifest.json"))
            if re.fullmatch(r"[0-9a-f]{12}", path.parent.name) and not path.parent.is_symlink()
            for item in (read_manifest(path.parent),)]


def totals(manifest):
    episodes = manifest["episodes"]
    return len(episodes), sum(e["frames"] for e in episodes), sum(e["duration_s"] for e in episodes)


def next_episode(manifest):
    return max((entry["episode"] for entry in manifest["episodes"]), default=-1) + 1


def _artifacts(path, number):
    raw = path / "data" / TASK / f"{number}.h5"
    timing = path / "timing" / f"{number}.json"
    viz = sorted((path / "viz" / TASK).glob(f"{number}_*"))
    return raw, timing, viz


def check_manifest(path, manifest):
    raw_paths, timing_paths, viz_paths = set(), set(), set()
    numbers = set()
    for entry in manifest["episodes"]:
        number = entry["episode"]
        if type(number) is not int or number < 0 or number in numbers:
            raise ValueError(f"Invalid or duplicate Episode number: {number}")
        numbers.add(number)
        raw, timing, viz = _artifacts(path, number)
        artifacts = [raw, timing, *viz]
        references = [entry["hdf5"], entry["timing"], *entry["visualizations"]]
        if (references != [p.relative_to(path).as_posix() for p in artifacts]
                or any(not p.is_file() or p.is_symlink() for p in artifacts)):
            raise ValueError(f"Episode {number}: inconsistent artifact references")
        raw_paths.add(raw)
        timing_paths.add(timing)
        viz_paths.update(viz)
    if (raw_paths != set((path / "data" / TASK).glob("*.h5"))
            or timing_paths != set((path / "timing").glob("*.json"))
            or viz_paths != set((path / "viz" / TASK).glob("*_*"))):
        raise ValueError(f"Unregistered files in {path}. Inspect the originals before resuming collection.")


class Dataset:
    """Hold one dataset's writer lock and index the files saved by the official Collector."""

    def __init__(self, root, dataset_id):
        self.path = dataset_path(root, dataset_id)
        self._lock = (self.path / ".record.lock").open("a")
        try:
            flock(self._lock, LOCK_EX | LOCK_NB)
            self.manifest = read_manifest(self.path)
            check_manifest(self.path, self.manifest)
            for directory in ("data", f"data/{TASK}", "timing", "viz", f"viz/{TASK}"):
                path = self.path / directory
                if path.is_symlink():
                    raise ValueError(f"Dataset directory must not be a symlink: {path}")
                path.mkdir(exist_ok=True)
        except BaseException:
            self.close()
            raise

    def close(self):
        self._lock.close()

    @property
    def next_episode(self):
        return next_episode(self.manifest)

    def check_save(self, number):
        raw, timing, viz = _artifacts(self.path, number)
        if number != self.next_episode or viz or any(p.exists() or p.is_symlink() for p in (raw, timing)):
            raise FileExistsError(f"Refusing to overwrite Dataset {self.path.name}, Episode {number}")

    def register(self, number, frames, rows, reference_poses):
        raw, timing, viz = _artifacts(self.path, number)
        with h5py.File(raw, "r") as file:
            joints = file["q_0"][0].tolist()
            tcp = file["p_0"][0].tolist()
        if not timing.is_file() or len(rows) != frames:
            raise ValueError(f"Episode {number}: timing data is incomplete")
        duration = rows[-1]["frame_host_s"] - rows[0]["frame_host_s"]
        if not isfinite(duration) or duration < 0:
            raise ValueError(f"Episode {number}: invalid duration")
        pose = next((name for name, target, tolerance in reference_poses
                     if np.max(np.abs(np.asarray(joints) - target)) <= tolerance), "current")
        entry = {
            "episode": number, "saved_at": _now(), "frames": frames, "duration_s": duration,
            "start_pose": pose, "start_joints_deg": joints, "start_tcp_mm_deg": tcp,
            "hdf5": raw.relative_to(self.path).as_posix(), "timing": timing.relative_to(self.path).as_posix(),
            "visualizations": [p.relative_to(self.path).as_posix() for p in viz],
        }
        manifest = dict(self.manifest, episodes=[*self.manifest["episodes"], entry])
        _write_manifest(self.path, manifest)
        self.manifest = manifest


def resolve_input(root, source):
    candidate = Path(source)
    if candidate.is_dir():
        return candidate.resolve()
    return dataset_path(root, source)


def _report(label, seconds):
    if not len(seconds):
        print(f"  {label}: no samples")
        return
    median, p95 = np.percentile(seconds, [50, 95]) * 1000
    print(f"  {label}: median {median:.2f}, P95 {p95:.2f}, max {np.max(seconds) * 1000:.2f} ms")


def validate(run):
    raw = run / "data" / TASK
    episodes = sorted(raw.glob("*.h5"))
    index = None
    if (run / "manifest.json").is_file():
        manifest = read_manifest(run)
        check_manifest(run, manifest)
        index = {entry["episode"]: entry for entry in manifest["episodes"]}
    if not episodes:
        raise ValueError(f"No episodes under {raw}")
    for episode in episodes:
        with h5py.File(episode, "r") as file:
            count = len(file["q_0"])
            expected = {
                key: ((count, 6), np.float32)
                for key in ("q_0", "qdot_0", "p_0", "pdot_0", "tele_abs_control_0")
            }
            expected["gripper_command_0"] = ((count, 1), np.float32)
            for name in CAMERAS:
                expected[f"images.rgb.{name}"] = ((count, 480, 640, 3), np.uint8)
                expected[f"images.intrinsics.{name}"] = ((3, 3), np.float32)
            if not count or set(file) != set(expected):
                raise ValueError(f"{episode}: empty episode or unexpected HDF5 keys")
            for key, (shape, dtype) in expected.items():
                if file[key].shape != shape or file[key].dtype != dtype:
                    raise ValueError(f"{episode}: invalid shape or dtype for {key}")
                if dtype == np.float32 and not np.isfinite(file[key][:]).all():
                    raise ValueError(f"{episode}: non-finite {key}")
            if not np.isin(file["gripper_command_0"][:], [0, 1]).all():
                raise ValueError(f"{episode}: gripper commands must be binary")
            start = file["q_0"][0].tolist(), file["p_0"][0].tolist()
        metadata = json.loads((run / "timing" / f"{episode.stem}.json").read_text())
        frames = metadata["frames"]
        if metadata["episode"] != int(episode.stem) or len(frames) != count:
            raise ValueError(f"{episode}: timing sidecar does not match the episode")
        if index is not None:
            entry = index[int(episode.stem)]
            duration = frames[-1]["frame_host_s"] - frames[0]["frame_host_s"]
            if (entry["frames"] != count or entry["duration_s"] != duration
                    or (entry["start_joints_deg"], entry["start_tcp_mm_deg"]) != start):
                raise ValueError(f"{episode}: Manifest does not match the raw data")
        _timing_report(episode.name, frames, initial_ack=metadata.get("initial_action_ack_host_s"))
    return episodes


def _timing_report(episode, frames, *, initial_ack=None):
    host_keys = ("frame_host_s", "robot_observed_host_s", "arm_sent_host_s",
                 "arm_accepted_host_s", "gripper_done_host_s")
    times = np.asarray([[frame[key] for key in host_keys] for frame in frames], dtype=float)
    sent = np.array([frame["arm_sent_host_s"] is not None for frame in frames])
    observations = times[:, [0, 1, 4]]
    if (not np.isfinite(observations).all() or (np.diff(observations, axis=1) < 0).any()
            or not np.isfinite(times[sent]).all() or (np.diff(times[sent], axis=1) < 0).any()):
        raise ValueError(f"{episode}: inconsistent host timestamps")
    if initial_ack is not None and (
            sent[0] or not isinstance(initial_ack, (int, float)) or not np.isfinite(initial_ack)
            or initial_ack > frames[0]["frame_host_s"]):
        raise ValueError(f"{episode}: initial held action must precede capture")
    last_ack = initial_ack
    for row, was_sent in zip(frames, sent):
        if was_sent:
            last_ack = row["arm_accepted_host_s"]
        elif (row["arm_accepted_host_s"] is not None or last_ack is None
              or row.get("action_source_ack_host_s") != last_ack or last_ack > row["frame_host_s"]):
            raise ValueError(f"{episode}: held action must reference the preceding accepted command")
    frame_at, robot_at, arm_at, accepted_at, gripper_at = times.T
    periods = np.diff(frame_at)
    if (periods <= 0).any():
        raise ValueError(f"{episode}: non-increasing frame time")
    fps = f"{1 / periods.mean():.2f} FPS" if len(periods) else "one frame, no FPS"
    print(f"{episode}: {len(frames)} frames, {fps}")
    _report("frame interval", periods)
    if not sent.all():
        print(f"  joint commands: {sent.sum()} accepted, {(~sent).sum()} frames holding a prior action")
    _report("robot observation to arm send", (arm_at - robot_at)[sent])
    _report("arm RPC", (accepted_at - arm_at)[sent])
    _report("robot observation to gripper call completion", gripper_at - robot_at)
    camera_times = []
    for name in CAMERAS:
        samples = [frame["camera"][name] for frame in frames]
        available = np.asarray([sample is not None for sample in samples])
        received = np.asarray([sample["received_host_s"] if sample else np.nan for sample in samples])
        by = np.where(sent, arm_at, gripper_at)
        if not np.isfinite(received[available]).all() or (received[available] > by[available]).any():
            raise ValueError(f"{episode}: invalid {name} receive time")
        camera_times.append(received)
        source_domains = sorted({sample["source_domain"] for sample in samples if sample is not None})
        repeats = sum(a is not None and b is not None and a["frame_number"] == b["frame_number"]
                      and a["source_domain"] == b["source_domain"] for a, b in zip(samples, samples[1:]))
        print(f"  {name}: metadata missing {len(frames) - available.sum()}, adjacent repeats {repeats}, "
              f"source clocks {source_domains}")
        _report(f"{name} receive to arm send", (arm_at - received)[available & sent])
        _report(f"{name} / robot host skew", np.abs(robot_at - received)[available])
    skew = np.abs(camera_times[0] - camera_times[1])
    _report("cam1 / cam2 host receive skew", skew[np.isfinite(skew)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="dataset directory")
    parser.add_argument("command", nargs="?", default="list",
                        help="list, create NAME, show ID, validate ID or a legacy capture path")
    parser.add_argument("value", nargs="?")
    args = parser.parse_args()
    try:
        if args.command == "list" and args.value is None:
            for dataset_id, name in list_datasets(args.root):
                count, frames, seconds = totals(read_manifest(dataset_path(args.root, dataset_id)))
                print(f"{dataset_id}\t{name}\t{count} episodes\t{frames} frames\t{seconds:.2f} s")
        elif args.command == "create" and args.value:
            print(create_dataset(args.root, args.value))
        elif args.command == "show" and args.value:
            manifest = read_manifest(dataset_path(args.root, args.value))
            count, frames, seconds = totals(manifest)
            print(json.dumps(dict(manifest, next_episode=next_episode(manifest),
                                  totals=dict(episodes=count, frames=frames, duration_s=seconds)),
                             ensure_ascii=False, indent=2))
        elif args.command in ("validate", "resolve") and args.value:
            path = resolve_input(args.root, args.value)
            if args.command == "validate":
                validate(path)
            else:
                print(path)
        elif args.value is None and Path(args.command).is_dir():
            validate(Path(args.command).resolve())
        else:
            parser.error("expected list, create NAME, show ID, validate ID or a legacy capture path")
    except (ValueError, OSError, KeyError) as exc:
        print(f"Dataset: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
