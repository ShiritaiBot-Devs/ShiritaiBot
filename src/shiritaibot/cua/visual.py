"""Local text layout for a window that provides no semantic widget tree."""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from dataclasses import dataclass

from PIL import Image, ImageChops

from .readers import read_text


class WindowMotion:
    """Summarize motion during a single local recognition pass."""

    def __init__(self, first: Image.Image, start: Image.Image):
        import numpy as np

        self.start = start
        self.grid = ((start.width + 15) // 16, (start.height + 15) // 16)
        self.counts = np.zeros(self.grid[::-1], dtype=np.uint8)
        self.previous = first
        self.peak = Image.new("L", start.size)
        self.samples = 0
        self.valid = True
        self.add(start)

    def add(self, frame: Image.Image) -> None:
        import numpy as np

        if frame.size != self.previous.size or self.samples >= 32:
            self.valid = False
            return
        diff = ImageChops.difference(self.previous, frame).convert("L")
        self.previous = frame
        self.samples += 1
        self.peak = ImageChops.lighter(self.peak, diff)
        tiles = np.asarray(diff.resize(self.grid, Image.Resampling.BOX))
        if np.count_nonzero(tiles >= 17) > tiles.size // 5:
            self.valid = False
        self.counts += tiles >= 4

    def stable(self, now: Image.Image, bounds: list[int]) -> bool:
        """Keep the full label and its margin stationary, including after hover."""
        import numpy as np

        if not self.valid or self.samples < 4 or now.size != self.start.size:
            return False
        x, y, width, height = bounds
        if min(width, height) < 10:
            return False
        # Avoid including a neighbouring status badge merely because this
        # control uses a very large font. Still cover the entire glyph box.
        margin = max(6, min(12, height // 4))
        region = (x - margin, y - margin, x + width + margin, y + height + margin)
        delta = ImageChops.difference(self.start, now).convert("L")
        if any(sum(d.crop(region).histogram()[27:]) > 36 for d in (self.peak, delta)):
            return False
        changed = np.asarray(delta.resize(self.grid, Image.Resampling.BOX)) >= 17
        if np.count_nonzero(changed) > changed.size // 4:
            return False
        # A single change could be a newly mounted overlay. Discount only
        # recurring motion, and reject contiguous new regions even if small.
        novel = changed & (self.counts < 2)
        if np.count_nonzero(novel) > max(4, novel.size // 200):
            return False
        return not bool((novel[:-1, :-1] & novel[1:, :-1] & novel[:-1, 1:] & novel[1:, 1:]).any())


def runs(indices, gap: int):
    import numpy as np

    if not indices.size:
        return []
    return [
        (int(part[0]), int(part[-1]) + 1)
        for part in np.split(indices, np.flatnonzero(np.diff(indices) > gap) + 1)
    ]


def compact_labels(frame: Image.Image) -> list[tuple[int, int, int, int]]:
    """Isolate text between a leading icon and a small dropdown indicator.

    These are hints only. No cropped label is added to the action set.
    """
    import numpy as np

    gray = np.asarray(frame.convert("L"), dtype=np.int16)
    edge = np.abs(np.diff(gray, axis=1)) > 32
    edge[:, edge.mean(axis=0) > 0.7] = False
    candidates = []
    for y, end in runs(np.flatnonzero(edge.sum(axis=1) >= 3), 2):
        h = end - y
        if h < 10 or h > 36:
            continue
        band = gray[y:end]
        # Use each column's background immediately above and below the band.
        background = np.median(gray[[max(y - 2, 0), min(end + 1, len(gray) - 1)]], axis=0)
        ink = abs(band - background) > 45
        groups = runs(np.flatnonzero(ink.any(axis=0)), max(2, h // 5))
        for i, (x, right) in enumerate(groups):
            w = right - x
            if i < 2 or not 4 <= w <= h:
                continue
            ys = np.flatnonzero(ink[:, x:right].any(axis=1))
            if ys.size > h * 0.52 or not 0.27 < ys.mean() / h < 0.73:
                continue
            last = groups[i - 1][1]
            if x - last > h * 0.8:
                continue
            for j in range(i - 2, max(-1, i - 7), -1):
                start, stop = groups[j]
                first = groups[j + 1][0]
                if first - stop > h * 0.8 or last - first > 200:
                    break
                if (
                    h * 0.72 <= stop - start <= h * 1.35
                    and last - first >= h * 1.5
                    and ink[:, start:stop].mean() > 0.32
                ):
                    candidates.append((stop + 1, max(0, y - 4), x - 1, min(end + 4, frame.height)))
                    break
    return candidates[:4]


async def extra_labels(frame: Image.Image, locale: str) -> list[tuple[str, list[int]]]:
    crops = await asyncio.to_thread(compact_labels, frame)
    async with asyncio.TaskGroup() as group:
        jobs = [
            group.create_task(read_text(frame.crop(area), locale, single_line=True))
            for area in crops
        ]
    labels = []
    for (left, top, _, _), job in zip(crops, jobs, strict=True):
        values = job.result()
        if len(values) == 1:
            label, coords = values[0]
            if 1 < len(label) <= 64 and re.search(r"\w", label):
                labels.append((label, [coords[0] + left, coords[1] + top, *coords[2:]]))
    return labels


def placeholder(frame: Image.Image, bounds: list[int]) -> bool:
    """Weak visual cue only. Input also needs a matching blinking caret."""
    import numpy as np

    x, y, w, h = bounds
    if w < 32 or not 9 <= h <= 42 or x < 5 or y < 2 or x + w > frame.width or y + h > frame.height:
        return False
    pixels = np.asarray(frame.crop((x, y, x + w, y + h)).convert("L"), dtype=np.int16)
    background = int(np.median(pixels))
    contrast = abs(pixels - background)
    # Reject solid controls, borders, opaque icons and high-contrast labels.
    return bool(35 <= np.percentile(contrast, 98) <= 174 and (contrast > 28).mean() < 0.42)


def caret_appeared(before: Image.Image, after: Image.Image, bounds: list[int]) -> bool:
    """A narrow, near-continuous vertical stroke at the *start* of the same hint."""
    import numpy as np

    if before.size != after.size:
        return False
    x, y, w, h = bounds
    box = (x - 5, max(0, y - 5), x + w, min(before.height, y + h + 5))
    a = np.asarray(before.crop(box).convert("L"), dtype=np.int16)
    b = np.asarray(after.crop(box).convert("L"), dtype=np.int16)
    changed = abs(a - b) > 40
    yy, xx = np.nonzero(changed)
    if yy.size < 7 or int(xx.max()) > 8 or int(np.ptp(xx)) > 2:
        return False
    height = int(np.ptp(yy)) + 1
    return (
        max(7, h * 0.48) <= height <= h * 1.6
        and int(changed.sum(axis=0).max()) >= height * 0.85
        and abs(float(yy.mean()) - (y + h / 2 - box[1])) <= h * 0.3
    )


async def read_back(frame: Image.Image, bounds: list[int], text: str, locale: str) -> bool:
    """Require the full new line at the original baseline. Never accept a substring."""
    x, y, w, h = bounds
    left, top = max(0, x - 9), max(0, y - 9)
    right = min(frame.width, x + max(w + 9, (len(text) + 1) * h))
    cropped = frame.crop((left, top, right, min(y + h + 8, frame.height)))
    lang = "en" if text.isascii() else locale
    result = await read_text(cropped, lang, single_line=True)
    return len(result) == 1 and result[0][0] == text and result[0][1][0] <= 14


def blinking_hint(before: Image.Image, after: Image.Image):
    """Find a single caret and its lower-contrast, unbroken line of hint text."""

    import numpy as np

    if before.size != after.size:
        return None
    a = np.asarray(before.convert("L"), dtype=np.int16)
    b = np.asarray(after.convert("L"), dtype=np.int16)
    # Notifications and activity indicators can repaint on another line
    # during the same blink. Only a single isolated caret is admissible.
    diff = abs(a - b) > 40
    if not 7 <= np.count_nonzero(diff) <= 900:
        return None
    found = None
    for start, end in runs(np.flatnonzero(diff.any(axis=1)), 5):
        if not 8 <= end - start <= 40:
            continue
        yy, xx = np.nonzero(diff[start:end])
        if not 7 <= len(xx) <= 120 or int(np.ptp(xx)) > 2:
            continue
        if found is not None:
            return None
        found = yy + start, xx
    if found is None:
        return None
    yy, xx = found
    x, y = int(xx.min()), int(yy.min())
    h = int(np.ptp(yy)) + 1
    if not (
        8 <= h <= 40
        and len(yy) >= h * 0.9
        and 5 < x < before.width - 40
        and 5 < y < before.height - h - 5
    ):
        return None
    bg = int(np.median(a[y : y + h, x - 4 : x]))
    first = np.median(abs(a[yy, xx] - bg))
    second = np.median(abs(b[yy, xx] - bg))
    if min(first, second) > 20 or max(first, second) < 75:
        return None
    quiet = before if first < second else after
    pixels = (a if first < second else b)[y : y + h, x:]
    contrast = abs(pixels - bg)
    groups = runs(np.flatnonzero((contrast > 30).any(axis=0)), max(7, h))
    if not groups or groups[0][0] > 4:
        return None
    w = groups[0][1]
    if (
        w < 32
        or w > 850
        or w + 5 > pixels.shape[1]
        or np.percentile(contrast[:, :w], 98) > max(first, second) * 0.78
        or not placeholder(quiet, [x, y, w, h])
    ):
        return None
    crop = quiet.crop((x - 4, y - 5, x + w + 5, y + h + 5))
    digest = hashlib.sha256(crop.tobytes() + str((x, y, w, h)).encode()).hexdigest()[:12]
    return "@caret-" + digest, [x, y, w, h], crop


def hint_id(frame: Image.Image, bounds: list[int]) -> str:
    """Identify the exact observed patch, not just its transcribed content."""
    x, y, w, h = bounds
    data = frame.crop((x, y, x + w, y + h)).tobytes()
    return "@hint-" + hashlib.sha256(data + str(bounds).encode()).hexdigest()[:12]


def activity_mark(before: Image.Image, after: Image.Image, caret: list[int]):
    """At most one already animated status marker, well away from the editor."""
    if before.size != after.size:
        return None
    diff = ImageChops.difference(before, after)
    x, y, _, h = caret
    diff.paste(0, (x, y, x + 3, y + h))
    rect = diff.getbbox()
    if not rect:
        return None
    left, top, right, bottom = rect
    if right - left > 20 or bottom - top > 20 or not (bottom + 60 < y or top > y + h + 60):
        return None
    return (
        max(0, left - 2),
        max(0, top - 2),
        min(right + 2, before.width),
        min(bottom + 2, before.height),
    )


def _field_digest(frame: Image.Image, caret: list[int] | None = None, mark=None) -> bytes:
    if caret:
        # A fresh blink and the complete placeholder hash are still required
        # before insertion. Do not retain any pixels between calls.
        x, y, _, h = caret
        frame = frame.copy()
        frame.paste(0, (x, y, x + 3, y + h))
        if mark:
            frame.paste(0, mark)
    return hashlib.sha256(frame.tobytes()).digest()


@dataclass(frozen=True)
class FieldHints:
    """One observed window, no retained pixels, OCR output or edit values."""

    expires: float
    size: tuple[int, int]
    digest: bytes
    locations: dict[str, list[int]]
    mark: tuple[int, int, int, int] | None = None

    @classmethod
    def from_observation(cls, frame: Image.Image, state: dict) -> FieldHints | None:
        if state["overflow"] or state.get("modal"):
            return None
        rows = state["controls"]
        locations = {}
        if focus := state.get("visual_focus"):
            handle, bounds = focus
            if any(
                hint.get("control") == handle and hint.get("focused_hint")
                for hint in state.get("visual_hints", [])
            ):
                mark = state.get("activity_mark")
                return cls(
                    time.monotonic() + 30,
                    frame.size,
                    _field_digest(frame, bounds, mark),
                    {handle: bounds.copy()},
                    mark,
                )
        for item in state.get("visual_hints", [])[:12]:
            name = item.get("possible_placeholder")
            if not name:
                continue
            matches = [row["bounds"] for row in rows if row["name"] == name]
            if len(matches) == 1 and hint_id(frame, matches[0]) == item.get("control"):
                locations[item["control"]] = matches[0].copy()
        if not locations:
            return None
        return cls(time.monotonic() + 30, frame.size, _field_digest(frame), locations)

    def resolve(self, frame: Image.Image, handle: str) -> list[int] | None:
        bounds = self.locations.get(handle)
        caret = handle.startswith("@caret-")
        if (
            not bounds
            or self.size != frame.size
            or time.monotonic() > self.expires
            or self.digest != _field_digest(frame, bounds if caret else None, self.mark)
            or (not caret and handle != hint_id(frame, bounds))
        ):
            return None
        return bounds.copy()


def same_editor(before: Image.Image, current: Image.Image, bounds: list[int]) -> bool:
    """A single newly typed character must invalidate an empty visual field."""
    if before.size != current.size:
        return False
    x, y, w, h = bounds
    rect = (x - 5, max(0, y - 5), x + w, min(before.height, y + h + 5))
    return before.crop(rect).tobytes() == current.crop(rect).tobytes() or caret_appeared(
        before, current, bounds
    )
