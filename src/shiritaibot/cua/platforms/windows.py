"""Win32 desktop. Use the interactive user's session and physical pixels throughout."""

from __future__ import annotations

import ctypes
from importlib import import_module

from PIL import ImageGrab

from ..plan import Halt
from . import Window

KEYS = {
    "ctrl": 0x11,
    "shift": 0x10,
    "esc": 0x1B,
    "enter": 0x0D,
    "tab": 9,
    "pageup": 0x21,
    "pagedown": 0x22,
    "space": 32,
    "home": 0x24,
    "end": 0x23,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "f5": 0x74,
    "plus": 0xBB,
    "minus": 0xBD,
}


class Keyboard(ctypes.Structure):
    _fields_ = [
        ("key", ctypes.c_ushort),
        ("scan", ctypes.c_ushort),
        ("flags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("extra", ctypes.c_size_t),
    ]


class Payload(ctypes.Union):
    _fields_ = [
        ("keyboard", Keyboard),
        ("mouse", ctypes.c_byte * (32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 24)),
    ]


class Input(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_uint32), ("payload", Payload)]


class Windows:
    def __init__(self):
        self.gui = import_module("win32gui")
        self.api = import_module("win32api")
        self.proc = import_module("win32process")
        self.user = getattr(ctypes, "WinDLL")("user32", use_last_error=True)
        self.user.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        self.user.GetAncestor.restype = ctypes.c_void_p

    def _pixels(self):
        # Keep the awareness change local to the very short OS call.
        return self.user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))

    def _read(self, hwnd: int) -> Window:
        if not hwnd or self.gui.IsIconic(hwnd) or not self.gui.IsWindowVisible(hwnd):
            raise Halt("focus")
        old = self._pixels()
        try:
            left, top = self.gui.ClientToScreen(hwnd, (0, 0))
            _, _, width, height = self.gui.GetClientRect(hwnd)
            _, pid = self.proc.GetWindowThreadProcessId(hwnd)
            return Window(hwnd, pid, self.gui.GetWindowText(hwnd), left, top, width, height)
        finally:
            if old:
                self.user.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))

    def windows(self):
        result: list[Window] = []

        def collect(hwnd, _):
            if (
                self.gui.IsWindowVisible(hwnd)
                and not self.gui.IsIconic(hwnd)
                and self.gui.GetWindowText(hwnd)
            ):
                win = self._read(hwnd)
                if min(win.width, win.height) > 30:
                    result.append(win)
            return True

        self.gui.EnumWindows(collect, None)
        return result

    def active(self):
        return self._read(self.gui.GetForegroundWindow())

    def activate(self, win: Window):
        if self._read(win.handle).identity != win.identity:
            raise Halt("focus")
        self.gui.SetForegroundWindow(win.handle)

    def capture(self, win: Window):
        old = self._pixels()
        try:
            image = ImageGrab.grab(window=win.handle)
            if image.size != (win.width, win.height):
                # Some versions of Pillow include the non-client area.
                x, y, right, bottom = self.gui.GetWindowRect(win.handle)
                if image.size != (right - x, bottom - y):
                    raise Halt("capture")
                dx, dy = win.left - x, win.top - y
                image = image.crop((dx, dy, dx + win.width, dy + win.height))
            return image
        finally:
            if old:
                self.user.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))

    def pointer(self):
        old = self._pixels()
        try:
            return self.api.GetCursorPos()
        finally:
            if old:
                self.user.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))

    def input_down(self, *, dragging: bool = False) -> bool:
        return any(
            self.api.GetAsyncKeyState(code) & 0x8000 for code in range(2 if dragging else 1, 255)
        )

    def hit(self, win: Window, x: int, y: int):
        old = self._pixels()
        try:
            child = self.gui.WindowFromPoint((x, y))
            return self.user.GetAncestor(ctypes.c_void_p(child), 2) == win.handle
        finally:
            if old:
                self.user.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))

    def move(self, x: int, y: int, dragging: bool):
        old = self._pixels()
        try:
            self.api.SetCursorPos((x, y))
        finally:
            if old:
                self.user.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))

    def button(self, right: bool, down: bool):
        self.api.mouse_event((8 if down else 16) if right else (2 if down else 4), 0, 0, 0, 0)

    def scroll(self, up: bool):
        self.api.mouse_event(0x0800, 0, 0, 120 if up else -120, 0)

    def key(self, key: str, down: bool):
        code = ord(key.upper()) if len(key) == 1 else KEYS[key]
        self.api.keybd_event(code, 0, (1 if 0x21 <= code <= 0x28 else 0) | (0 if down else 2), 0)

    def character(self, text: str):
        raw = text.encode("utf-16-le")
        events = [
            Input(
                1,
                Payload(
                    keyboard=Keyboard(0, int.from_bytes(raw[i : i + 2], "little"), flags, 0, 0)
                ),
            )
            for i in range(0, len(raw), 2)
            for flags in (4, 6)
        ]
        data = (Input * len(events))(*events)
        if self.user.SendInput(len(data), data, ctypes.sizeof(Input)) != len(data):
            raise Halt("key")

    def close(self):
        pass
