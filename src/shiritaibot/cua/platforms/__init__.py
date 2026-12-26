"""Small synchronous OS boundary. No listeners, clipboard, shells or background input."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Protocol

from PIL import Image

from ..plan import Halt


@dataclass(frozen=True)
class Window:
    handle: int
    pid: int
    title: str
    left: int
    top: int
    width: int
    height: int
    # Some X11 clients include asymmetric shadows in the graphics surface.
    frame_extents: tuple[int, int, int, int] | None = None

    @property
    def identity(self):
        return self.handle, self.pid

    def point(self, x: int, y: int, size: tuple[int, int]) -> tuple[int, int]:
        if not (0 <= x < size[0] and 0 <= y < size[1]):
            raise Halt("outside")
        return self.left + x * self.width // size[0], self.top + y * self.height // size[1]


class Driver(Protocol):
    def windows(self) -> list[Window]: ...
    def active(self) -> Window: ...
    def activate(self, win: Window) -> None: ...
    def capture(self, win: Window) -> Image.Image: ...
    def pointer(self) -> tuple[int, int]: ...
    def input_down(self, *, dragging: bool = False) -> bool: ...
    def hit(self, win: Window, x: int, y: int) -> bool: ...
    def move(self, x: int, y: int, dragging: bool) -> None: ...
    def button(self, right: bool, down: bool) -> None: ...
    def scroll(self, up: bool) -> None: ...
    def key(self, key: str, down: bool) -> None: ...
    def character(self, text: str) -> None: ...
    def close(self) -> None: ...


def connect() -> Driver:
    if sys.platform == "linux":
        if os.getenv("XDG_SESSION_TYPE") == "wayland":
            raise Halt("wayland")
        if not os.getenv("DISPLAY"):
            raise Halt("display")
        from .x11 import X11

        return X11()
    if sys.platform == "win32":
        from .windows import Windows

        return Windows()
    if sys.platform == "darwin":
        from .macos import Mac

        return Mac()
    raise Halt("display")
