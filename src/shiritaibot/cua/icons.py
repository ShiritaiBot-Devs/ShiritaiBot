"""Conservative shape hints for unlabelled edges of a local, painted window."""

from __future__ import annotations

from functools import lru_cache
from importlib import import_module

import numpy as np
from PIL import Image

# Unit strokes, never templates of an application or a captured screen.
_STROKES = {
    "check": (((0, 14), (10, 26), (30, 0)),),
    "cross": (((0, 0), (30, 30)), ((0, 30), (30, 0))),
    "left": (((15, 0), (0, 15), (15, 30)),),
    "back": (((15, 0), (0, 15), (15, 30)), ((0, 15), (36, 15))),
}


@lru_cache(maxsize=1)
def _patterns():
    cv = import_module("cv2")
    names, masks = [], []
    for name, strokes in _STROKES.items():
        for size in (3, 5, 7, 9):
            mask = np.zeros((50, 52), dtype=np.uint8)
            for path in strokes:
                cv.polylines(mask, [np.array(path, dtype=np.int32) + 6], False, 1, size)
            x, y, w, h = cv.boundingRect(mask)
            names.append(name)
            masks.append(
                cv.resize(mask[y : y + h, x : x + w], (32, 32), interpolation=cv.INTER_NEAREST)
            )
    patterns = np.array(masks)
    return names, patterns, patterns.sum(axis=(1, 2))


def shapes(frame: Image.Image, lines: list) -> list[tuple[str, list[int]]]:
    """Return distinct symbols only. A checkmark conveys no permission or meaning."""
    try:
        cv = import_module("cv2")
        names, patterns, areas = _patterns()
    except (ImportError, OSError, AttributeError):
        return []
    gray = np.asarray(frame.convert("L"))
    proposals = []
    for level in (36, 64, 91, 120, 185, 228):
        for pixels in (gray > level, gray < level):
            _, labels, stats, _ = cv.connectedComponentsWithStats(pixels.astype(np.uint8))
            x, y, width, height, area = stats.T
            # Isolated strokes near the edges of the window. Discard glyphs
            # within recognized text and avoid enumerating cluttered surfaces.
            selected = (
                (width >= 14)
                & (width <= 85)
                & (height >= 14)
                & (height <= 70)
                & (area > width * height * 0.15)
                & (area < width * height * 0.62)
                & ((y < frame.height * 0.20) | (y + height > frame.height * 0.80))
            )
            ids = np.flatnonzero(selected)
            if len(ids) > 128:
                continue
            for i in ids:
                left, top, w, h, _ = stats[i].tolist()
                cx, cy = left + w // 2, top + h // 2
                if any(
                    a - 2 <= cx <= a + b + 2 and c - 2 <= cy <= c + d + 2
                    for _, (a, c, b, d) in lines
                ):
                    continue
                mask = (labels[top : top + h, left : left + w] == i).astype(np.uint8)
                patch = cv.resize(mask, (32, 32), interpolation=cv.INTER_NEAREST)
                score = 2 * (patterns & patch).sum(axis=(1, 2)) / (areas + patch.sum())
                winner = int(np.argmax(score))
                name = names[winner]
                if score[winner] < 0.84:
                    continue
                if name in {"left", "back"} and (
                    cx > frame.width * 0.25 or cy > frame.height * 0.20
                ):
                    continue
                if name == "cross" and cy > frame.height * 0.2:
                    continue
                if name == "left" and not 0.35 <= w / h <= 0.85:
                    continue
                if name in {"check", "back"} and not 0.95 <= w / h <= 2.1:
                    continue
                if name == "cross" and not 0.8 <= w / h <= 1.25:
                    continue
                proposals.append((float(score[winner]), name, cx, cy, [left, top, w, h]))
    output = []
    centers = []
    for _, name, cx, cy, bounds in sorted(proposals, reverse=True):
        if not any(abs(cx - u) < 6 and abs(cy - v) < 6 for u, v in centers):
            output.append(("@icon-" + name, bounds))
            centers.append((cx, cy))
    return output if len(output) <= 8 else []
