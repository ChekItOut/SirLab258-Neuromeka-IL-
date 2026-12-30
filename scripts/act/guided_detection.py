"""Pixel-only recovery for IL-version1 cam2. No FK coordinates become targets."""
import cv2
import numpy as np

from .handle_labels import _handle


def recover_handle(rgb, anchor):
    """Remove isolated red bridges, then repeat the original bar and tape tests."""
    band = rgb[144:221]
    h, s, v = cv2.split(cv2.cvtColor(band, cv2.COLOR_RGB2HSV))
    red = ((h <= 10) | (h >= 168)) & (s >= 85) & (v >= 54)
    opened = cv2.morphologyEx(red.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    # Desaturating removed pixels preserves their contribution to the side brightness test.
    clean = rgb.copy()
    removed = red & (opened == 0)
    clean[144:221][removed] = band[removed].mean(axis=1, keepdims=True)
    point = _handle(clean, anchor)
    return point if point is not None and np.linalg.norm(point - anchor) <= 5 else None


def _four_tips(dark):
    """Require distinct separated tips with multi-row support and clear space above."""
    edges = np.diff(np.pad(dark.astype(np.int8), ((0, 0), (1, 1))), axis=1)
    rows, left = np.nonzero(edges == 1)
    right = np.nonzero(edges == -1)[1]
    good = (right - left >= 4) & (right - left <= 16)
    rows = rows[good]
    mids = (left[good] + right[good] - 1) // 2
    candidates = []
    for k in np.flatnonzero(rows[3:] == rows[:-3]):
        y, xs = rows[k], mids[k:k+4]
        gaps = np.diff(xs)
        if not np.all((gaps >= 10) & (gaps <= 23)):
            continue
        strips = np.stack([dark[:y+1, x-1:x+2].sum(1) >= 2 for x in xs], axis=1)
        top = strips.argmax(0)
        if top.min() <= 1 or top.max() > y - 1 or np.ptp(top) > 16 or (y - top).max() > 24:
            continue
        if any(strips[start:y+1, col].mean() < .90 for col, start in enumerate(top)):
            continue
        candidates.append((xs.mean(), top.mean()))
    if len(candidates) < 2 or np.ptp(candidates, axis=0).max() > 7:
        return None
    return np.median(candidates, axis=0)


def silhouettes(rgb, handle, lower):
    """Return a visual point and threshold-consensus count. A negative count denotes disagreement."""
    if lower:
        x0, x1, y0, y1 = 275, 426, 350, 480
        thresholds = (80, 84, 86)
    else:
        u, v = np.rint(handle).astype(int)
        x0, x1, y0, y1 = max(0, u-76), min(640, u+77), v-54, v-7
        thresholds = (95, 100, 105)
    gray = cv2.cvtColor(rgb[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
    points = [p for t in thresholds if (p := _four_tips(gray < t)) is not None]
    if not points:
        return None, 0
    if np.ptp(points, axis=0).max() > 3:
        return None, -1
    return np.median(points, axis=0) + (x0, y0), len(points)
