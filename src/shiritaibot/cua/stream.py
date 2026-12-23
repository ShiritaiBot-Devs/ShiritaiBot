"""Bounded, stage-local observations. Model latency must not create an input queue."""

from __future__ import annotations

import asyncio
import hashlib
import io
import time
from collections import Counter, deque
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import replace
from typing import Any

from PIL import Image

from shiritaibot.core.text import redact_secrets

from .options import Option, describe
from .plan import HEIGHT, WIDTH, Halt

REGIONS = ("top_left", "top_right", "bottom_left", "bottom_right", "center")
MAX_BATCHES = 3
MAX_BUFFERED_EVENTS = 16


def box(region: str, size: tuple[int, int]) -> tuple[int, int, int, int]:
    """Overlapping half-screen crops retain labels near a quadrant boundary."""
    w, h = size
    if region == "full":
        return 0, 0, w, h
    if region == "center":
        return w // 4, h // 4, w * 3 // 4, h * 3 // 4
    if region not in REGIONS:
        raise Halt("invalid")
    x = 0 if region.endswith("_left") else w * 2 // 5
    y = 0 if region.startswith("top_") else h * 2 // 5
    return x, y, w - w * 2 // 5 + x, h - h * 2 // 5 + y


def contains(rect, point) -> bool:
    left, top, right, bottom = rect
    x, y = point
    return left <= x < right and top <= y < bottom


def visible(item: dict, rect) -> bool:
    if not rect:
        return True
    x, y, w, h = item["bounds"]
    return contains(rect, (x + w // 2, y + h // 2))


def excerpt(value: str, match: str) -> str:
    """Preserve a literal hit or the changing tail of a long streaming line."""
    if match:
        start = max(0, value.find(match) - 20)
        return value[start : start + 220]
    return value if len(value) <= 100 else value[:19] + "…" + value[-80:]


def crop(image: bytes, region: str) -> bytes:
    if region == "full":
        return image
    with Image.open(io.BytesIO(image)) as frame:
        tile = frame.crop(box(region, frame.size))
        tile = tile.resize((tile.width * 2, tile.height * 2), Image.Resampling.LANCZOS)
        tile.thumbnail((1440, 960))
        out = io.BytesIO()
        tile.convert("RGB").save(out, "JPEG", quality=92)
        return out.getvalue()


class ScreenStream:
    """Fold changes into a short chronology. Only one observation can authorize input."""

    def __init__(self, region: str):
        self.region = region
        self.previous: dict[str, list] | None = None
        self.editors: dict[str, list] = {}
        self.recent: deque[dict] = deque(maxlen=3)
        self.start = time.monotonic()
        self.revision = self.samples = self.dropped = self.zooms = 0
        self.coalesced = 0
        self.notifications = self.fallbacks = 0
        self.batches = self.evicted = 0
        self.truncated = False
        self.last_image: tuple[str, bytes] | None = None

    def publish(self, state: dict, match="", secrets=()) -> None:
        rect = self.viewport(state)
        current: dict[str, list] = {}
        editors: dict[str, list] = {}
        for item in state["controls"]:
            if visible(item, rect):
                label = describe(item)
                current.setdefault(label, []).append(tuple(item["bounds"]))
                if "value" in item or "empty" in item:
                    # Emit only the affected control name. Never put a field's
                    # value into the event history or the model's change list.
                    signature = (
                        hashlib.sha256(item["value"].encode()).digest()
                        if isinstance(item.get("value"), str)
                        else item.get("empty")
                    )
                    editors.setdefault(label, []).append(signature)
        if "spans" in state:
            for center, line in state["spans"]:
                if line and (not rect or contains(rect, center)):
                    current.setdefault(line, []).append(tuple(center))
        elif not rect:
            lines = state.get("context", state.get("text", "")).splitlines()
            # An explicitly empty independent context means that every
            # visible string belongs to a widget, possibly an editor.
            if not lines and "context" not in state:
                lines = state.get("passages", [])
            for line in lines:
                if line:
                    current.setdefault(line, [])
        if self.previous is None or current != self.previous or editors != self.editors:
            self.revision += 1
            if self.previous is not None:
                changes = {
                    "added": [v for v in current if v not in self.previous],
                    "removed": [v for v in self.previous if v not in current],
                    "moved": [
                        v for v in current if v in self.previous and current[v] != self.previous[v]
                    ],
                    "updated": [
                        v for v in editors if v in self.editors and editors[v] != self.editors[v]
                    ],
                }
                event = {}
                for key, values in changes.items():
                    if match:
                        values = [v for v in values if match in v]
                    if values:
                        if len(values) > 4:
                            self.truncated = True
                            values = values[:2] + values[-2:]
                        excerpts = [excerpt(redact_secrets(v, secrets), match) for v in values]
                        self.truncated |= any(len(s) < len(v) for s, v in zip(excerpts, values))
                        event[key] = excerpts
                if event:
                    self.truncated |= len(self.recent) == self.recent.maxlen
                    self.recent.append(
                        {
                            "revision": self.revision,
                            "ms": int((time.monotonic() - self.start) * 1000),
                            **event,
                        }
                    )
            self.previous = current
            self.editors = editors

    def frames(self, image: bytes) -> list[bytes]:
        """Chronological pair for an explicitly enabled, image-capable Choice model."""
        frame = crop(image, self.region)
        signature = hashlib.sha256(frame).hexdigest()
        previous, self.last_image = self.last_image, (signature, frame)
        return [previous[1], frame] if previous and previous[0] != signature else [frame]

    def viewport(self, state: dict):
        return (
            box(self.region, state.get("size", (WIDTH, HEIGHT))) if self.region != "full" else None
        )

    def zoom(self, region: str):
        if region not in REGIONS or self.zooms or self.region != "full":
            raise Halt("invalid")
        self.zooms += 1
        self.region = region
        self.reset()

    def after_input(self) -> None:
        # A focused inspection should not hide the next step in another
        # part of the window. A caller-imposed region remains binding.
        if self.zooms and self.region != "full":
            self.region = "full"
            self.reset()

    def reset(self):
        self.last_image = self.previous = None
        self.editors.clear()
        self.recent.clear()
        self.truncated = False

    async def scan(
        self,
        samples: AsyncIterator[None],
        match: Callable[[list[dict]], Coroutine[Any, Any, dict | None]],
        limit: int,
    ) -> dict:
        """One in-flight read-only decision and one bounded buffer for the next batch."""
        waiting: deque[dict] = deque(maxlen=MAX_BUFFERED_EVENTS)
        request = None

        def dispatch():
            self.batches += 1
            batch = list(waiting)
            waiting.clear()
            return asyncio.create_task(match(batch))

        try:
            async for _ in samples:
                if request and request.done():
                    if result := request.result():
                        return result
                    request = None
                while self.recent:
                    if len(waiting) == waiting.maxlen:
                        self.evicted += 1
                        self.truncated = True
                    waiting.append(self.recent.popleft())
                # First change immediately, another batch halfway through,
                # and reserve one request to drain the tail after sampling.
                if (
                    waiting
                    and not request
                    and (not self.batches or (self.batches == 1 and self.samples * 2 >= limit))
                ):
                    request = dispatch()
            if request and (result := await request):
                return result
            if waiting and self.batches < MAX_BATCHES and (result := await dispatch()):
                return result
            raise Halt("unverified")
        finally:
            if request and not request.done():
                request.cancel()
            if request:
                await asyncio.gather(request, return_exceptions=True)

    def choices(self, options: dict[str, Option], state: dict, can_zoom: bool):
        rect = self.viewport(state)
        if rect:
            scoped = {
                k: v
                for k, v in options.items()
                if v.action in {"handoff", "none", "done", "wait"}
                or (
                    v.index >= 0
                    and v.action not in {"scroll", "quote"}
                    and visible(state["controls"][v.index], rect)
                )
            }
            # Two identical widgets in separate panels are distinct only
            # after an explicit crop actually excludes the other target.
            duplicates = {
                k: (
                    v.action,
                    describe(state["controls"][v.index], states=False).casefold(),
                    v.value,
                )
                for k, v in scoped.items()
                if v.ambiguous and v.index >= 0 and v.action != "select"
            }
            counts = Counter(duplicates.values())
            for key, identity in duplicates.items():
                if counts[identity] == 1:
                    scoped[key] = replace(scoped[key], ambiguous=False)
            if any(
                c["state"].get("focused") == "true" and visible(c, rect) for c in state["controls"]
            ) or state.get("input_ready"):
                scoped.update(
                    {
                        k: v
                        for k, v in options.items()
                        if v.action in {"hotkey", "fill"} and v.index < 0
                    }
                )
            return scoped
        if can_zoom and not self.zooms:
            for region in REGIONS:
                area = box(region, state.get("size", (WIDTH, HEIGHT)))
                examples = [v["name"][:24] for v in state["controls"] if visible(v, area)]
                label = f"inspect {region} closer (no input): " + ", ".join(examples[:3])
                options[f"zoom_{region}"] = Option("zoom", label, value=region)
        return options

    def metrics(self) -> dict:
        return {
            "revisions": self.revision,
            "samples": self.samples,
            "discarded_decisions": self.dropped,
            "coalesced": self.coalesced,
            "notifications": self.notifications,
            "timer_reads": self.fallbacks,
            "event_batches": self.batches,
            "evicted_events": self.evicted,
            "zooms": self.zooms,
            "region": self.region,
        }
