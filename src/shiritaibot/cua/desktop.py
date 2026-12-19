"""One selected application window. Read first, validate again at the OS input boundary."""

from __future__ import annotations

import asyncio
import io
import re
from contextlib import asynccontextmanager

from PIL import Image, ImageChops

from shiritaibot.core.text import redact_secrets

from .plan import MAX_CONTROLS, POINTER, Halt, Plan, Refresh, Stale
from .platforms import Driver, Window, connect
from .readers import accessible, read_text

PRIVATE = re.compile(
    r"password|passcode|one.time code|api[ _-]?key|secret key|security code|"
    r"密码|验证码|私钥|密钥|支付口令|恢复短语",  # i18n: ok
    re.I,
)


def encode(frame: Image.Image) -> tuple[Image.Image, bytes]:
    image = frame.convert("RGB")
    image.thumbnail((1440, 960), Image.Resampling.LANCZOS)
    data = io.BytesIO()
    image.save(data, format="JPEG", quality=88)
    return image, data.getvalue()


def changed(previous: Image.Image, current: Image.Image, point: tuple[int, int] | None) -> bool:
    if previous.size != current.size:
        return True
    # Ignore a small blinking caret. A changed target or major screen change invalidates
    # the decision even if the OS recycled the same title and window handle.
    diff = ImageChops.difference(previous, current).convert("L")
    if point:
        x, y = point
        if sum(diff.crop((x - 45, y - 20, x + 45, y + 20)).histogram()[28:]) > 44:
            return True
    return sum(diff.histogram()[28:]) > max(60, previous.width * previous.height // 1000)


def target(windows: list[Window], title: str) -> Window:
    name = title.casefold()
    matches = [w for w in windows if w.title.casefold() == name]
    if not matches:
        matches = [w for w in windows if name in w.title.casefold()]
    if not matches:
        raise Halt("window")
    if len(matches) > 1:
        raise Halt("ambiguous")
    return matches[0]


class Desktop:
    can_go_back = False

    def __init__(self, plan: Plan, locale: str, driver: Driver):
        self.plan, self.locale, self.driver = plan, locale, driver
        self.bound: Window | None = None
        self.frame: Image.Image | None = None
        self.cursor: tuple[int, int] | None = None
        self.controls: list[dict] = []

    def takeover(self, *, dragging: bool = False) -> None:
        if self.cursor is not None and (
            self.cursor != self.driver.pointer() or self.driver.input_down(dragging=dragging)
        ):
            raise Halt("takeover")

    def check(self) -> Window:
        win = self.driver.active()
        if not self.bound or win.identity != self.bound.identity:
            raise Halt("focus")
        if min(win.width, win.height) < 30 or win.width * win.height > 24_000_000:
            raise Halt("capture")
        if PRIVATE.search(win.title) or redact_secrets(win.title) != win.title:
            raise Halt("private")
        return win

    async def prepare(self, guard):
        guard()
        if self.plan.target.window == "list":
            return
        if self.plan.allow.actions:
            self.cursor = self.driver.pointer()
            self.takeover()
        win = (
            self.driver.active()
            if self.plan.target.window == "active"
            else target(self.driver.windows(), self.plan.target.window)
        )
        if PRIVATE.search(win.title):
            raise Halt("private")
        self.bound = win
        if self.plan.target.window != "active":
            try:
                current = self.driver.active()
            except Halt:
                current = None
            if not current or win.identity != current.identity:
                guard()
                self.driver.activate(win)
                await asyncio.sleep(0.28)
        self.takeover()
        self.check()

    async def observe(self) -> tuple[dict, bytes]:
        state = {
            "desktop": True,
            "title": "",
            "text": "",
            "path": "",
            "controls": [],
            "overflow": False,
            "scroll": [],
            "passages": [],
        }
        if self.plan.target.window == "list":
            names = [w.title[:180] for w in self.driver.windows() if not PRIVATE.search(w.title)]
            if not names:
                raise Halt("window")
            state.update(text="\n".join(names[:40]), overflow=len(names) > 40)
            return state, b""
        self.bound = win = self.check()
        state["title"] = win.title[:180]
        if self.plan.verify.check == "window":
            return state, b""
        self.takeover()
        capture = self.driver.capture(win)
        self.frame, image = await asyncio.to_thread(encode, capture)
        tree = await accessible(win, self.frame.size)
        if tree.get("text") and (
            tree.get("controls") or not (POINTER & set(self.plan.allow.actions))
        ):
            passages = tree["text"]
            controls = tree["controls"]
            reader = "atspi"
        else:
            lines = await read_text(image, self.locale)
            passages = [s for s, _ in lines]
            controls = [
                {"name": name, "role": "text", "bounds": bounds, "disabled": False, "state": {}}
                for name, bounds in lines
            ]
            reader = "ocr"
        self.takeover()
        if win != self.check():
            raise Stale
        content = "\n".join(passages)
        if PRIVATE.search(content) or redact_secrets(content) != content:
            raise Halt("private")
        self.controls = controls[:MAX_CONTROLS]
        state.update(
            reader=reader,
            text=content[:14000],
            passages=passages[:40],
            controls=self.controls,
            size=self.frame.size,
            overflow=len(controls) > MAX_CONTROLS or bool(tree.get("overflow")),
            scroll=[{"up": True, "down": True, "area": "window"}],
        )
        return state, image

    def _position(self, win: Window, point: tuple[int, int], size: tuple[int, int]):
        coords = win.point(*point, size)
        if not self.driver.hit(win, *coords):
            raise Halt("occluded")
        return coords

    async def perform(self, action: dict, guard) -> None:
        if self.frame is None:
            raise Stale
        before, self.frame = self.frame, None
        guard()
        win = self.check()
        if win != self.bound:
            raise Stale
        name = action["action"]
        if name not in self.plan.allow.actions:
            raise Halt("invalid")
        if name == "wait":
            await asyncio.sleep(0.55)
            return
        point = action.get("point")
        if name in POINTER and not point:
            index = action["index"]
            if not 0 <= index < len(self.controls):
                raise Halt("invalid")
            x, y, width, height = self.controls[index]["bounds"]
            point = x + width // 2, y + height // 2
        if name == "scroll":
            point = before.width // 2, before.height // 2
        new_image = self.driver.capture(win)
        current, _ = await asyncio.to_thread(encode, new_image)
        if changed(before, current, point) or (
            name == "drag" and changed(before, current, action["end"])
        ):
            raise Stale
        sent = False

        def gate(*, dragging=False):
            try:
                guard()
            except Refresh:
                if sent:
                    raise Halt("interrupted") from None
                raise
            self.takeover(dragging=dragging)
            current = self.check()
            if (current.left, current.top, current.width, current.height) != (
                win.left,
                win.top,
                win.width,
                win.height,
            ):
                raise Halt("focus")

        gate()
        if name == "fill":
            if not self.plan.allow.fill or action["value"] != self.plan.allow.fill:
                raise Halt("invalid")
            for char in self.plan.allow.fill:
                gate()
                self.driver.character(char)
                sent = True
                await asyncio.sleep(0.012)
        elif name == "hotkey":
            if action["value"] not in self.plan.allow.hotkeys:
                raise Halt("invalid")
            pressed = []
            try:
                for key in action["value"].split("+"):
                    # A modifier already pressed by this chord counts as held input.
                    guard()
                    self.driver.key(key, True)
                    pressed.append(key)
            finally:
                for key in reversed(pressed):
                    self.driver.key(key, False)
        elif point and name in POINTER | {"scroll"}:
            x, y = self._position(win, point, before.size)
            end = self._position(win, action["end"], before.size) if name == "drag" else None
            gate()
            self.driver.move(x, y, False)
            self.cursor = x, y
            await asyncio.sleep(0.045)
            gate()
            if self.driver.pointer() != (x, y) or not self.driver.hit(win, x, y):
                raise Halt("takeover")
            if name == "scroll":
                for _ in range(3):
                    gate()
                    self.driver.scroll(action["value"] == "up")
                    sent = True
                    await asyncio.sleep(0.02)
            else:
                for attempt in range(2 if name == "double_click" else 1):
                    if attempt:
                        await asyncio.sleep(0.055)
                    gate()
                    if not self.driver.hit(win, x, y) or self.driver.pointer() != (x, y):
                        raise Halt("takeover")
                    right = name == "right_click"
                    self.driver.button(right, True)
                    sent = True
                    try:
                        if end:
                            for i in range(1, 17):
                                await asyncio.sleep(0.014)
                                gate(dragging=True)
                                dx, dy = x + (end[0] - x) * i // 16, y + (end[1] - y) * i // 16
                                if not self.driver.hit(win, dx, dy):
                                    raise Halt("takeover")
                                self.driver.move(dx, dy, True)
                                self.cursor = dx, dy
                    finally:
                        # Even on cancellation, release an already-held button.
                        self.driver.button(right, False)
        else:
            raise Halt("invalid")
        await asyncio.sleep(0.26)


@asynccontextmanager
async def open_desktop(plan: Plan, locale: str):
    try:
        driver = connect()
    except Halt:
        raise
    except Exception as exc:
        raise Halt("display") from exc
    try:
        yield Desktop(plan, locale, driver)
    finally:
        driver.close()
