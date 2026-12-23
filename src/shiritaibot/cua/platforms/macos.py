"""Quartz input and per-window capture in screen points. Never request OS privileges."""

from __future__ import annotations

from importlib import import_module

from PIL import Image

from ..plan import Halt
from . import Window

KEYS = {
    "ctrl": 55,
    "shift": 56,
    "esc": 53,
    "enter": 36,
    "tab": 48,
    "space": 49,
    "home": 115,
    "end": 119,
    "pageup": 116,
    "pagedown": 121,
    "up": 126,
    "left": 123,
    "right": 124,
    "down": 125,
    "a": 0,
    "s": 1,
    "f": 3,
    "z": 6,
    "plus": 24,
    "minus": 27,
    "0": 29,
    "f5": 96,
}


class Mac:
    def __init__(self):
        self.q = import_module("Quartz")
        self.app = import_module("AppKit")
        self.flags = 0

    def _rows(self):
        q = self.q
        return (
            q.CGWindowListCopyWindowInfo(
                q.kCGWindowListOptionOnScreenOnly | q.kCGWindowListExcludeDesktopElements,
                q.kCGNullWindowID,
            )
            or []
        )

    def windows(self):
        q = self.q
        result = []
        for info in self._rows():
            if info[q.kCGWindowLayer] != 0:
                continue
            bounds = info[q.kCGWindowBounds]
            win = Window(
                int(info[q.kCGWindowNumber]),
                int(info[q.kCGWindowOwnerPID]),
                str(info.get(q.kCGWindowName) or info.get(q.kCGWindowOwnerName) or ""),
                int(bounds["X"]),
                int(bounds["Y"]),
                int(bounds["Width"]),
                int(bounds["Height"]),
            )
            if win.title and min(win.width, win.height) > 30:
                result.append(win)
        return result

    def active(self):
        pid = self.app.NSWorkspace.sharedWorkspace().frontmostApplication().processIdentifier()
        for win in self.windows():
            if win.pid == pid:
                return win
        raise Halt("focus")

    def activate(self, win: Window):
        app = self.app.NSRunningApplication.runningApplicationWithProcessIdentifier_(win.pid)
        if not app or not app.activateWithOptions_(self.app.NSApplicationActivateIgnoringOtherApps):
            raise Halt("focus")

    def capture(self, win: Window):
        q = self.q
        grab = getattr(q, "CGWindowListCreateImage", None)
        if not grab or not q.CGPreflightScreenCaptureAccess():
            raise Halt("capture")
        image = grab(
            q.CGRectNull,
            q.kCGWindowListOptionIncludingWindow,
            win.handle,
            q.kCGWindowImageBoundsIgnoreFraming | q.kCGWindowImageNominalResolution,
        )
        if not image or q.CGImageGetBitsPerPixel(image) != 32:
            raise Halt("capture")
        data = q.CGDataProviderCopyData(q.CGImageGetDataProvider(image))
        return Image.frombytes(
            "RGB",
            (q.CGImageGetWidth(image), q.CGImageGetHeight(image)),
            bytes(data),
            "raw",
            "BGRX",
            q.CGImageGetBytesPerRow(image),
            1,
        )

    def pointer(self):
        pos = self.q.CGEventGetLocation(self.q.CGEventCreate(None))
        return int(pos.x), int(pos.y)

    def input_down(self, *, dragging: bool = False) -> bool:
        source = self.q.kCGEventSourceStateCombinedSessionState
        return any(
            self.q.CGEventSourceButtonState(source, i) for i in range(int(dragging), 5)
        ) or any(self.q.CGEventSourceKeyState(source, i) for i in range(128))

    def hit(self, win: Window, x: int, y: int):
        q = self.q
        for row in self._rows():
            b = row[q.kCGWindowBounds]
            if b["X"] <= x < b["X"] + b["Width"] and b["Y"] <= y < b["Y"] + b["Height"]:
                return row[q.kCGWindowNumber] == win.handle
        return False

    def _post(self, event):
        if not self.q.CGPreflightPostEventAccess():
            raise Halt("input")
        self.q.CGEventSetFlags(event, self.flags)
        self.q.CGEventPost(self.q.kCGHIDEventTap, event)

    def move(self, x: int, y: int, dragging: bool):
        q = self.q
        kind = q.kCGEventLeftMouseDragged if dragging else q.kCGEventMouseMoved
        self._post(q.CGEventCreateMouseEvent(None, kind, (x, y), q.kCGMouseButtonLeft))

    def button(self, right: bool, down: bool):
        q = self.q
        if right:
            kind = q.kCGEventRightMouseDown if down else q.kCGEventRightMouseUp
        else:
            kind = q.kCGEventLeftMouseDown if down else q.kCGEventLeftMouseUp
        self._post(q.CGEventCreateMouseEvent(None, kind, self.pointer(), int(right)))

    def scroll(self, up: bool):
        self._post(
            self.q.CGEventCreateScrollWheelEvent(
                None, self.q.kCGScrollEventUnitLine, 1, 1 if up else -1
            )
        )

    def key(self, key: str, down: bool):
        mask = {"ctrl": self.q.kCGEventFlagMaskCommand, "shift": self.q.kCGEventFlagMaskShift}.get(
            key, 0
        )
        self.flags = self.flags | mask if down else self.flags & ~mask
        self._post(self.q.CGEventCreateKeyboardEvent(None, KEYS[key], down))

    def character(self, text: str):
        for down in (True, False):
            event = self.q.CGEventCreateKeyboardEvent(None, 0, down)
            self.q.CGEventKeyboardSetUnicodeString(event, len(text.encode("utf-16-le")) // 2, text)
            self._post(event)

    def close(self):
        pass
