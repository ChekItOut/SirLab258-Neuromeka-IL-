"""Prepare optional 2D shelf-camera supervision for the IL-version1 60-episode run.

Run with .venv_act/bin/python -B -m scripts.act.handle_labels BASE_RUN OUTPUT.npz.
The hand landmark is the mean visible position of four fingertips. Neither landmark
is a calibrated 3D point. No TCP, future action, or previous detection fills a miss.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path

import cv2
import h5py
import numpy as np


SCALE = np.array([639, 479], dtype=np.float32)


def _handle(rgb, anchor=None):
    # The red tape on the dark horizontal bar stays in the shelf band before pickup.
    roi = rgb[144:221]
    h, s, v = cv2.split(cv2.cvtColor(roi, cv2.COLOR_RGB2HSV))
    red = ((h <= 10) | (h >= 168)) & (s >= 85) & (v >= 54)
    _, _, boxes, centers = cv2.connectedComponentsWithStats(red.astype(np.uint8))
    found = []
    for (_, _, w, height, area), (u, r) in zip(boxes[1:], centers[1:]):
        if not (80 <= area <= 500 and 8 <= w <= 27 and 9 <= height <= 25
                and area >= .55 * w * height and 24 <= u < 616 and 5 <= r < 72):
            continue
        left, row = round(u), round(r)
        if any(roi[row-3:row+4, left+dx:left+dx+11].mean() >= 110 for dx in (-23, 13)):
            continue
        point = np.array([u, r + 144])
        if anchor is None or np.linalg.norm(point - anchor) <= 18:
            found.append(point)
    return found[0] if len(found) == 1 else None


def _fingertips(rgb):
    # Four dark, separated fingers above the white palm, with the thumb on the right.
    dark = (cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY) < 95) & (cv2.inRange(rgb, (0, 0, 0), (129, 129, 129)) != 0)
    edges = np.diff(np.pad(dark[186:410].astype(np.int8), ((0, 0), (1, 1))), axis=1)
    rows, left = np.nonzero(edges == 1)
    right = np.nonzero(edges == -1)[1]
    good = (right - left >= 6) & (right - left <= 17)
    rows = rows[good] + 186
    mid = (left[good] + right[good] - 1) // 2
    candidates = []
    for k in np.flatnonzero(rows[3:] == rows[:-3]):
        row = rows[k]
        xs = mid[k:k+4]
        gaps = np.diff(xs)
        if not (40 < xs[0] and xs[-1] < 575 and np.all((gaps >= 10) & (gaps <= 22))):
            continue
        # Require actual dark tips with clear space above. Reject cropped or merged silhouettes.
        top = dark[row-22:row+1, xs].argmax(axis=0) + row - 22
        if top.min() <= max(183, row - 22) or top.max() > row - 4 or np.ptp(top) > 11:
            continue
        if dark[row:row+10, xs].mean(axis=0).min() < .7:
            continue
        y, x = int(top.mean()), xs[-1]
        if dark[y+35:y+64, x+10:x+40].mean(axis=1).max() < .75:
            continue
        candidates.append((xs.mean(), top.mean()))
    if len(candidates) < 2 or np.ptp(candidates, axis=0).max() > 7:
        return None
    return np.median(candidates, axis=0)


def _prepare_episode(source, staged, count, destination):
    with h5py.File(source, "r") as raw, h5py.File(staged, "r") as data:
        images = raw["images.rgb.cam2"]
        grip = raw["gripper_command_0"][:, 0]
        trained = data["observation.images.rgb.cam2"]
        if (images.shape != (count, 480, 640, 3) or images.dtype != np.uint8
                or trained.shape != (count, 224, 224, 3) or len(grip) != count
                or not np.array_equal(grip, data["action.gripper_command"][:, 0])):
            raise ValueError(f"Frame or gripper mismatch for {source}")
        closes = np.flatnonzero(grip == 0)
        if not len(closes) or grip[0] != 1:
            raise ValueError(f"Expected an open start and a recorded close in {source}")
        # The observation on the first close tick precedes its command.
        last = int(closes[0])
        for tick in (0, last, count - 1):
            if not np.array_equal(cv2.resize(images[tick], (224, 224)), trained[tick]):
                raise ValueError(f"Staged RGB differs from {source} at frame {tick}")
        anchor = _handle(images[0])
        if anchor is None:
            raise ValueError(f"Review the initial red handle in {source}")
        for tick in range(last + 1):
            rgb = images[tick]
            handle = _handle(rgb, anchor)
            if handle is None:
                continue
            destination["uv"][tick] = handle / SCALE
            destination["uv_valid"][tick] = True
            hand = _fingertips(rgb)
            if hand is not None:
                destination["delta"][tick] = (handle - hand) / SCALE
                destination["delta_valid"][tick] = True


def prepare(run):
    config = json.loads((run / "run.json").read_bytes())
    payload = (run / "source_manifest.json").read_bytes()
    manifest = json.loads(payload)
    with (run / "splits.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    episodes = {ep["episode"]: ep for ep in manifest["episodes"]}
    total = sum(int(row["frames"]) for row in rows)
    if (manifest["name"] != "IL-version1" or manifest["dataset_id"] != config["dataset_id"]
            or hashlib.sha256(payload).hexdigest() != config["source_manifest_sha256"]
            or manifest["contract"]["gripper"] != {"open": 1, "grasp": 0}
            or len(rows) != 60 or total != 91079 or config["frames"] != total):
        raise ValueError("Expected the original IL-version1 60-episode run and its frozen manifest")
    labels = {k: np.zeros((total, 2), np.float32) for k in ("uv", "delta")}
    labels.update({k: np.zeros(total, bool) for k in ("uv_valid", "delta_valid")})
    labels.update({k: np.zeros(total, np.int32) for k in ("episode", "frame")})
    start = 0
    for ep, row in enumerate(rows):
        count = int(row["frames"])
        if (int(row["staged_episode"]) != ep or int(row["source_episode"]) != ep
                or row["source_hdf5"] != episodes[ep]["hdf5"] or count != episodes[ep]["frames"]):
            raise ValueError(f"Source and staged split disagree at episode {ep}")
        source = Path(config["dataset_root"]) / row["source_hdf5"]
        staged = run / "train/processed_data/capstone_act_rgb" / f"{ep}.h5"
        part = {k: v[start:start + count] for k, v in labels.items()}
        part["episode"][:] = ep
        part["frame"][:] = np.arange(count)
        _prepare_episode(source, staged, count, part)
        print(f"Episode {ep} of 0–59 | handle {part['uv_valid'].sum()} | relative {part['delta_valid'].sum()}",
              flush=True)
        start += count
    if not labels["delta_valid"].any():
        raise ValueError("No reliable fingertip observations. Review cam2 before using relative supervision.")
    return labels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.suffix != ".npz" or args.output.exists():
        parser.error("Choose a new .npz path")
    cv2.setNumThreads(1)
    labels = prepare(args.base_run)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("xb") as stream:
        np.savez_compressed(stream, **labels)
    print(f"Saved {len(labels['episode'])} rows to {args.output}")


if __name__ == "__main__":
    main()
