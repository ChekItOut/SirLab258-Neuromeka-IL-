"""v8-a: select one pinned training route once per episode, using Home RGB only.

Coordinates are pixels in the same resized shelf image used by ACT. A route
index identifies a conditioning example, never a command to execute. Missing
or ambiguous handles give no route. A different or unknown Home silhouette
disables the absolute-pose cue independently of relative motion.
"""
from pathlib import Path

import cv2
import numpy as np


DIM = 3  # handle u, v; tip signature (0 unknown, 1 high, 2 low)
CAMERA = "observation.images.rgb.cam2"


def _image(rgb):
    image = np.asarray(rgb)
    if image.shape != (224, 224, 3) or image.dtype != np.uint8:
        raise ValueError("v8 requires the first resized cam2 RGB uint8 image")
    return image


def _handle(rgb):
    # Scale the STEP 0 tape detector to 224. A small opening removes red
    # bridges to adjacent edges on the right without using a later frame.
    band = rgb[67:103]
    h, s, v = cv2.split(cv2.cvtColor(band, cv2.COLOR_RGB2HSV))
    red = ((h <= 10) | (h >= 168)) & (s >= 85) & (v >= 54)
    mask = cv2.morphologyEx(red.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    _, _, boxes, centers = cv2.connectedComponentsWithStats(mask)
    points = []
    for (_, _, width, height, area), (u, y) in zip(boxes[1:], centers[1:]):
        if not (3 <= width <= 10 and 4 <= height <= 12 and 12 <= area <= 78
                and area >= .5 * width * height and 9 <= u <= 215 and 3 <= y <= 32):
            continue
        x, row = round(u), round(y)
        if all(band[row-1:row+2, x+dx:x+dx+4].mean() < 110 for dx in (-8, 5)):
            points.append((float(u), float(y+67)))
    return points[0] if len(points) == 1 else None


def _tip(rgb):
    # At Home, the highest visible fingertip in the lower margin differs
    # between the two recordings. This is a compatibility cue, not calibration.
    patch = cv2.cvtColor(rgb[211:, 119:133], cv2.COLOR_RGB2GRAY)
    floor = np.median(patch[:4], axis=0)
    mask = (patch[5:] < floor-16).astype(np.uint8)
    _, _, boxes, centers = cv2.connectedComponentsWithStats(mask)
    hits = []
    for (_, top, width, height, area), (x, _) in zip(boxes[1:], centers[1:]):
        if 2 <= width <= 6 and height >= 2 and top+height == 8 and area >= 5:
            hits.append((int(top), x+119))
    if not hits:
        return 0
    top, col = min(hits)
    if sum(y == top for y, _ in hits) != 1:
        return 0
    if top <= 2 and 121 <= col <= 126:
        return 1
    if top >= 4 and 126 <= col <= 129:
        return 2
    return 0


def same_layout(rgb, key):
    """Only grant the absolute cue on an unambiguous signature match."""
    signature = _tip(_image(rgb))
    return bool(signature and signature == key[2])


def build_keys(snapshot, train_ids):
    """Read the first RGB frame of each training episode in the supplied order."""
    import h5py

    keys = []
    for ep in train_ids:
        with h5py.File(Path(snapshot) / "processed" / f"{ep}.h5", "r") as file:
            rgb = _image(file[CAMERA][0])
        point = _handle(rgb)
        if point is None:
            raise ValueError(f"Missing unique Home handle in training episode {ep}")
        keys.append((*point, _tip(rgb)))
    return np.asarray(keys, dtype=np.float32).reshape(-1, DIM)


def select(rgb, bank_keys, exclude=-1):
    """Return one row of the training bank, or -1 if no compatible handle.

    Exclude the query's own row before any neighbor calculation. Among up
    to five horizontally close observations choose an actual image medoid.
    No episode, zone, labels or future frames are used to choose the route.
    """
    rgb = _image(rgb)
    keys = np.asarray(bank_keys)
    if keys.ndim != 2 or keys.shape[1] != DIM or not -1 <= exclude < len(keys):
        raise ValueError("Invalid v8 route index or key shape")
    point = _handle(rgb)
    if point is None:
        return -1
    dx, dy = np.abs(keys[:, :2] - point).T
    rows = np.flatnonzero((np.arange(len(keys)) != exclude) & (dx <= 4) & (dy <= 5))
    if not len(rows):
        return -1
    rows = rows[np.argsort(dx[rows], kind="stable")[:5]]
    # A point between two distinct bands should not select an arbitrary route.
    if np.ptp(keys[rows, 0]) > 5:
        return -1
    layout = _tip(rgb)
    if layout and np.any(keys[rows, 2] == layout):
        rows = rows[keys[rows, 2] == layout]
    points = keys[rows, :2]
    distances = np.linalg.norm(points[:, None] - points[None, :], axis=2)
    return int(rows[distances.sum(axis=1).argmin()])
