"""X11 window discovery, in-memory window capture and XTEST input."""

from __future__ import annotations

import re
import shutil
import subprocess
from contextlib import contextmanager
from importlib import import_module

from PIL import Image

from ..plan import Halt
from . import Window

KEYS = {
    "ctrl": "Control_L",
    "shift": "Shift_L",
    "esc": "Escape",
    "enter": "Return",
    "pageup": "Prior",
    "pagedown": "Next",
    "space": "space",
    "plus": "plus",
    "minus": "minus",
}


class X11:
    def __init__(self):
        self.X = import_module("Xlib.X")
        self.xk = import_module("Xlib.XK")
        self.xtest = import_module("Xlib.ext.xtest")
        self.events = import_module("Xlib.protocol.event")
        self.display = import_module("Xlib.display").Display()
        self.root = self.display.screen().root
        self.temporary: dict[str, int] = {}
        if not self.display.has_extension("XTEST"):
            self.display.close()
            raise Halt("display")

    def _property(self, node, name):
        prop = node.get_full_property(self.display.intern_atom(name), self.X.AnyPropertyType)
        return None if prop is None else prop.value

    def _node(self, handle):
        return self.display.create_resource_object("window", int(handle))

    def _read(self, node) -> Window:
        geometry = node.get_geometry()
        pos = self.root.translate_coords(node, 0, 0)
        name = self._property(node, "_NET_WM_NAME")
        title = name.decode("utf-8", "replace") if name else node.get_wm_name() or ""
        pid = self._property(node, "_NET_WM_PID")
        border = self._property(node, "_GTK_FRAME_EXTENTS")
        extents = None
        if (
            border is not None
            and len(border) == 4
            and all(isinstance(side, int) and 0 <= side <= 512 for side in border)
        ):
            extents = (int(border[0]), int(border[1]), int(border[2]), int(border[3]))
        return Window(
            node.id,
            int(pid[0]) if pid else 0,
            title,
            pos.x,
            pos.y,
            geometry.width,
            geometry.height,
            extents,
        )

    def windows(self):
        handles = self._property(self.root, "_NET_CLIENT_LIST_STACKING")
        if handles is None:
            handles = self._property(self.root, "_NET_CLIENT_LIST")
        nodes = (
            [self._node(h) for h in handles]
            if handles is not None
            else self.root.query_tree().children
        )
        result = []
        for node in reversed(nodes):
            try:
                if node.get_attributes().map_state == self.X.IsViewable:
                    win = self._read(node)
                    if win.title and min(win.width, win.height) >= 30:
                        result.append(win)
            except import_module("Xlib.error").BadWindow:
                continue
        return result

    def active(self):
        value = self._property(self.root, "_NET_ACTIVE_WINDOW")
        focus = self.display.get_input_focus().focus
        if not hasattr(focus, "id"):
            raise Halt("focus")
        if value and value[0]:
            # Both WM state and actual keyboard focus must name the same client.
            while focus.id != value[0]:
                if focus.id == self.root.id:
                    raise Halt("focus")
                focus = focus.query_tree().parent
        else:
            while (parent := focus.query_tree().parent).id != self.root.id:
                focus = parent
        return self._read(focus)

    def activate(self, win: Window):
        node = self._node(win.handle)
        if self._read(node).identity != win.identity:
            raise Halt("focus")
        if self._property(self.root, "_NET_SUPPORTING_WM_CHECK") is None:
            node.configure(stack_mode=self.X.Above)
            node.set_input_focus(self.X.RevertToParent, self.X.CurrentTime)
        else:
            self.root.send_event(
                self.events.ClientMessage(
                    window=node,
                    client_type=self.display.intern_atom("_NET_ACTIVE_WINDOW"),
                    data=(32, [2, self.X.CurrentTime, 0, 0, 0]),
                ),
                event_mask=self.X.SubstructureRedirectMask | self.X.SubstructureNotifyMask,
            )
        self.display.sync()

    def capture(self, win: Window):
        node = self._node(win.handle)
        data = node.get_image(0, 0, win.width, win.height, self.X.ZPixmap, 0xFFFFFFFF)
        if not data or data.depth not in (24, 32) or len(data.data) != win.width * win.height * 4:
            raise Halt("capture")
        return Image.frombytes("RGB", (win.width, win.height), data.data, "raw", "BGRX")

    def pointer(self):
        pointer = self.root.query_pointer()
        return pointer.root_x, pointer.root_y

    def input_down(self, *, dragging: bool = False) -> bool:
        # Only check whether input is held. Never retain key codes or contents.
        buttons = self.X.Button2Mask | self.X.Button3Mask | self.X.Button4Mask | self.X.Button5Mask
        if not dragging:
            buttons |= self.X.Button1Mask
        return bool(self.root.query_pointer().mask & buttons) or any(self.display.query_keymap())

    def hit(self, win: Window, x: int, y: int):
        node = self.root
        for _ in range(16):
            node = node.translate_coords(self.root, x, y).child
            if not node:
                return False
            if node.id == win.handle:
                return True
        return False

    def _event(self, event, detail=0, **kwargs):
        self.xtest.fake_input(self.display, event, detail, **kwargs)
        self.display.sync()

    def move(self, x: int, y: int, dragging: bool):
        self._event(self.X.MotionNotify, x=x, y=y)

    def button(self, right: bool, down: bool):
        self._event(self.X.ButtonPress if down else self.X.ButtonRelease, 3 if right else 1)

    def scroll(self, up: bool):
        code = 4 if up else 5
        self._event(self.X.ButtonPress, code)
        self._event(self.X.ButtonRelease, code)

    def key(self, key: str, down: bool):
        name = KEYS.get(key, key if len(key) == 1 else key.capitalize())
        code = self.display.keysym_to_keycode(self.xk.string_to_keysym(name))
        if not code:
            raise Halt("key")
        self._event(self.X.KeyPress if down else self.X.KeyRelease, code)

    def _binding(self, text: str):
        symbol = ord(text) if ord(text) <= 255 else 0x01000000 | ord(text)
        return next(
            (
                (code, level)
                for code, level in self.display.keysym_to_keycodes(symbol)
                if level in (0, 1)
            ),
            None,
        )

    @contextmanager
    def literal_input(self):
        """Suspend active Fcitx composition only during a verified literal.

        Synthetic Latin keystrokes are otherwise interpreted as composition
        (e.g. Pinyin). Never toggle a different window or a user-selected IM.
        """
        remote = shutil.which("fcitx5-remote")
        if not remote:
            yield
            return

        def call(*flags):
            try:
                result = subprocess.run(
                    [remote, *flags],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=0.25,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                return ""
            return (
                result.stdout.decode("utf-8", "replace").strip() if result.returncode == 0 else ""
            )

        window = self.active()
        if call() != "2":
            yield
            return
        previous = call("-n")
        if not re.fullmatch(r"[A-Za-z0-9._:+-]{1,128}", previous) or self.active() != window:
            raise Halt("key")
        try:
            call("-c")
            if call() != "1" or self.active() != window:
                raise Halt("key")
            yield
        finally:
            if self.active() == window and call() == "1" and self.active() == window:
                call("-s", previous)
                if call("-n") != previous:
                    raise Halt("key")

    def text_chunks(self, text: str):
        """Fit long multilingual literals without overwriting an assigned key."""
        info = self.display.display.info
        first = info.min_keycode
        rows = self.display.get_keyboard_mapping(first, info.max_keycode - first + 1)
        free = sum(not any(row) for row in rows)
        start, symbols = 0, set()
        for i, char in enumerate(text):
            if self._binding(char) or char in symbols:
                continue
            if not free:
                raise Halt("key")
            if len(symbols) == free:
                yield text[start:i]
                start, symbols = i, set()
            symbols.add(char)
        yield text[start:]

    @contextmanager
    def text_keys(self, text: str):
        """Hold mappings until the client processes all keys. Never use the clipboard."""
        missing = list(dict.fromkeys(c for c in text if not self._binding(c)))
        if not missing:
            yield False
            return
        info = self.display.display.info
        first = info.min_keycode
        rows = self.display.get_keyboard_mapping(first, info.max_keycode - first + 1)
        free = [(code, tuple(row)) for code, row in enumerate(rows, first) if not any(row)]
        if len(free) < len(missing):
            raise Halt("key")
        original = {}
        try:
            for char, (code, row) in zip(missing, reversed(free)):
                symbol = ord(char) if ord(char) <= 255 else 0x01000000 | ord(char)
                # Giving XKB only one level implicitly synthesizes a case pair
                # for e.g. Ä. Bind both levels so we send the requested case.
                self.display.change_keyboard_mapping(code, [(symbol, symbol)])
                self.temporary[char] = code
                installed = tuple(self.display.get_keyboard_mapping(code, 1)[0])
                original[code] = row, installed
                if installed[0] != symbol:
                    raise Halt("key")
            self.display.sync()
            yield True
        finally:
            self.temporary.clear()
            for code, (prior, installed) in original.items():
                # Leave a concurrent user layout change alone.
                current = self.display.get_keyboard_mapping(code, 1)[0]
                if tuple(current) == installed:
                    self.display.change_keyboard_mapping(code, [prior])
            self.display.sync()

    def character(self, text: str):
        match = (self.temporary[text], 0) if text in self.temporary else self._binding(text)
        if not match:
            raise Halt("key")
        code, shift = match
        if shift:
            self.key("shift", True)
        try:
            self._event(self.X.KeyPress, code)
            self._event(self.X.KeyRelease, code)
        finally:
            if shift:
                self.key("shift", False)

    def close(self):
        self.display.close()
