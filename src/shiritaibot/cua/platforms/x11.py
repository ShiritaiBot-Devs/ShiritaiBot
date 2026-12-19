"""X11 window discovery, in-memory window capture and XTEST input."""

from __future__ import annotations

import ctypes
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
        self.xdo = None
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
        return Window(
            node.id, int(pid[0]) if pid else 0, title, pos.x, pos.y, geometry.width, geometry.height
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

    def character(self, text: str):
        # Prefer the existing layout. libxdo can temporarily map a missing Unicode
        # keysym without touching the user's clipboard or passing text in argv.
        match = next(((c, i) for c, i in self.display.keysym_to_keycodes(ord(text)) if i < 2), None)
        if match:
            code, shift = match
            if shift:
                self.key("shift", True)
            try:
                self._event(self.X.KeyPress, code)
                self._event(self.X.KeyRelease, code)
            finally:
                if shift:
                    self.key("shift", False)
            return
        if not self.xdo:
            try:
                lib = ctypes.CDLL("libxdo.so.3")
            except OSError as exc:
                raise Halt("key") from exc
            lib.xdo_new.restype = ctypes.c_void_p
            lib.xdo_enter_text_window.argtypes = [
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.c_char_p,
                ctypes.c_uint,
            ]
            lib.xdo_free.argtypes = [ctypes.c_void_p]
            obj = lib.xdo_new(None)
            if not obj:
                raise Halt("key")
            self.xdo = lib, obj
        lib, obj = self.xdo
        if lib.xdo_enter_text_window(obj, 0, text.encode(), 1500):
            raise Halt("key")

    def close(self):
        if self.xdo:
            self.xdo[0].xdo_free(self.xdo[1])
        self.display.close()
