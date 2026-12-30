"""One-shot helper for /usr/bin/python3 -I. Only sends AT-SPI interface calls."""

from __future__ import annotations

import json
import time
from collections import Counter
from importlib import import_module

CLICK_ROLES = {"push-button", "check-box", "toggle-button", "radio-button"}
EDIT_ROLES = {"entry", "text"}
MAX_NODES = 600
MAX_ROWS = 80


class Stop(Exception):
    pass


def send(data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


def children(node):
    for i in range(node.get_child_count()):
        child = node.get_child_at_index(i)
        if child is None:
            raise Stop("stale")
        yield child


def rect(node, coords):
    box = node.get_extents(coords)
    return box.x, box.y, box.width, box.height


class Desktop:
    def __init__(self, title):
        import_module("gi").require_version("Atspi", "2.0")
        self.api = import_module("gi.repository.Atspi")
        # Older AT-SPI calls the same role PUSH_BUTTON. Compare enum values, not nicknames.
        self.button = getattr(self.api.Role, "BUTTON", None) or self.api.Role.PUSH_BUTTON
        self.api.set_timeout(400, 600)
        self.glib_error = import_module("gi.repository.GLib").Error
        self.coord = self.api.CoordType.WINDOW
        import_module("Xlib.ext.screensaver")
        self.display = import_module("Xlib.display").Display()
        self.root = self.display.screen().root
        self.title = title
        self.window = self.active()
        self.input_time = self.last_input()
        self.frame = self.find_frame()
        toolkit = self.frame.get_application().get_toolkit_name() or ""
        self.gtk4 = (
            toolkit.lower() == "gtk"
            and self.frame.get_application().get_toolkit_version().startswith("4.")
        )

    def prop(self, window, key):
        data = window.get_full_property(self.display.intern_atom(key), 0)
        return data.value if data else None

    def active(self):
        active = self.prop(self.root, "_NET_ACTIVE_WINDOW")
        if not active or not active[0]:
            raise Stop("focus")
        win = self.display.get_input_focus().focus
        while getattr(win, "id", None) != active[0]:
            if not getattr(win, "id", None) or win.id == self.root.id:
                raise Stop("focus")
            win = win.query_tree().parent
        title = self.prop(win, "_NET_WM_NAME")
        pid = self.prop(win, "_NET_WM_PID")
        if not pid or not pid[0] or not title or title.decode() != self.title:
            raise Stop("focus")
        pos = self.root.translate_coords(win, 0, 0)
        size = win.get_geometry()
        gtk = self.prop(win, "_GTK_FRAME_EXTENTS")
        wm = self.prop(win, "_NET_FRAME_EXTENTS")
        return (
            win.id,
            int(pid[0]),
            pos.x,
            pos.y,
            size.width,
            size.height,
            tuple(gtk or ()),
            tuple(wm or ()),
        )

    def last_input(self):
        if self.root.query_pointer().mask & (31 << 8) or any(self.display.query_keymap()):
            raise Stop("takeover")
        return round(time.monotonic() * 1000) - self.root.screensaver_query_info().idle

    def check(self):
        if self.active() != self.window:
            raise Stop("focus")
        if abs(self.last_input() - self.input_time) > 35:
            raise Stop("takeover")

    def find_frame(self):
        frames = []
        for app in children(self.api.get_desktop(0)):
            try:
                pid = app.get_process_id()
            except self.glib_error:
                continue
            if pid == self.window[1]:
                for frame in children(app):
                    if frame.get_name() == self.title and frame.get_state_set().contains(
                        self.api.StateType.ACTIVE
                    ):
                        frames.append(frame)
        if len(frames) != 1:
            raise Stop("unavailable")
        return frames[0]

    def read_text(self, node, item):
        # Accessible.get_text() can also be the deprecated interface getter.
        value = self.api.Text.get_text(node, 0, 257)
        item["value"] = value[:256]
        if len(value) > 256 or node.get_character_count() != len(value):
            item["clipped"] = True

    def inspect(self, node):
        node.clear_cache()
        native_role = node.get_role()
        role = "push-button" if native_role == self.button else native_role.value_nick
        states = {state.value_nick for state in node.get_state_set().get_states()}
        if role == "password-text" or "protected" in states:
            return None, False
        if "visible" not in states or "defunct" in states:
            return None, False
        if role not in CLICK_ROLES | EDIT_ROLES | {"label", "heading", "static"}:
            return None, True
        if not self.gtk4 and "showing" not in states:
            return None, False
        bounds = rect(node, self.coord)
        x, y, w, h = bounds
        if not (w > 0 and h > 0 and 0 <= x + w // 2 < self.width and 0 <= y + h // 2 < self.height):
            return None, False
        if role in EDIT_ROLES:
            attrs = node.get_attributes()
            if attrs.get("type", "").lower() in {"password", "hidden"}:
                return None, False
        name = node.get_name() or ""
        if len(name) > 160:
            return {
                "key": [node.path, *bounds],
                "role": role,
                "name": name[:160],
                "clipped": True,
            }, False
        item = {"key": [node.path, *bounds], "role": role, "name": name}
        enabled = "sensitive" in states and ("enabled" in states or self.gtk4)
        if role in EDIT_ROLES:
            interfaces = node.get_interfaces()
            if "Text" not in interfaces:
                return None, False
            self.read_text(node, item)
            if (
                enabled
                and {"editable", "focused"} <= states
                and not item.get("clipped")
                and not item["value"]
                and "EditableText" in interfaces
            ):
                item["action"] = "fill"
        elif role in CLICK_ROLES:
            if enabled and name and "Action" in node.get_interfaces():
                actions = [node.get_action_name(i) for i in range(node.get_n_actions())]
                if actions.count("click") == 1:
                    item["action"] = "click"
            if "indeterminate" in states:
                item["indeterminate"] = True
            elif role != "push-button":
                item["checked"] = "checked" in states or "pressed" in states
        elif "Text" in node.get_interfaces():
            # A visible label's body may change while its accessible name stays fixed.
            self.read_text(node, item)
        elif not name:
            return None, False
        return item, False

    def snapshot(self):
        self.check()
        self.frame.clear_cache()
        if not self.frame.get_state_set().contains(self.api.StateType.ACTIVE):
            raise Stop("focus")
        # Resolve client-side (GTK4) or WM (GTK3) decorations without guessing offsets.
        self.width, self.height = self.window[4:6]
        rows, refs = [], {}
        stack = [iter(children(self.frame))]
        count = 0
        while stack and count < MAX_NODES and len(rows) < MAX_ROWS:
            node = next(stack[-1], None)
            if node is None:
                stack.pop()
                continue
            count += 1
            item, descend = self.inspect(node)
            if descend:
                stack.append(iter(children(node)))
            if item:
                refs[node.path] = node
                rows.append(item)
        self.check()
        if not rows:
            raise Stop("unavailable")
        # A disabled twin still makes the user's choice ambiguous.
        names = Counter(
            (row["role"] in EDIT_ROLES, row["name"])
            for row in rows
            if row["role"] in CLICK_ROLES | EDIT_ROLES
        )
        truncated = bool(stack) or any(row.get("clipped") for row in rows)
        for row in rows:
            if truncated or names[row["role"] in EDIT_ROLES, row["name"]] > 1:
                row.pop("action", None)
        return {
            "window": [*self.window, self.frame.app.bus_name, self.frame.path],
            "input": self.input_time,
            "rows": rows,
            "truncated": truncated,
        }, refs

    def hit(self, node, bounds):
        x, y, width, height = bounds
        x, y = x + width // 2, y + height // 2
        hit = self.frame.get_accessible_at_point(x, y, self.coord)
        # Some toolkits return the first child, others the deepest label.
        for _ in range(20):
            if hit is None or hit == node:
                break
            nested = hit.get_accessible_at_point(x, y, self.coord)
            if nested is None or nested == hit:
                break
            hit = nested
        for _ in range(20):
            if hit is None:
                raise Stop("occluded")
            if hit == node:
                break
            hit = hit.get_parent()
        else:
            raise Stop("occluded")
        xid, _, left, top, width, height, gtk, wm = self.window
        frame = rect(self.frame, self.coord)
        if len(gtk) == 4 and frame == (0, 0, width - gtk[0] - gtk[1], height - gtk[2] - gtk[3]):
            left += gtk[0]
            top += gtk[2]
        elif frame != (0, 0, width, height) and not (
            len(wm) == 4
            and frame == (-wm[0], -wm[2], width + wm[0] + wm[1], height + wm[2] + wm[3])
        ):
            raise Stop("occluded")
        window = self.root
        for _ in range(16):
            window = window.translate_coords(self.root, left + x, top + y).child
            if not window:
                break
            if window.id == xid:
                return
        raise Stop("occluded")

    def perform(self, args, before, refs):
        matches = [
            i
            for i in before["rows"]
            if i.get("action") == args["action"] and i["name"] == args["name"]
        ]
        if len(matches) != 1 or before["truncated"]:
            raise Stop("stale")
        row = matches[0]
        node = refs[row["key"][0]]
        self.hit(node, row["key"][1:])
        if self.inspect(node)[0] != row:
            raise Stop("stale")
        if args["action"] == "click":
            actions = [node.get_action_name(i) for i in range(node.get_n_actions())]
            self.check()
            accepted = node.do_action(actions.index("click"))
        else:
            self.check()
            accepted = self.api.EditableText.insert_text(
                node, 0, args["text"], len(args["text"].encode())
            )
        if not accepted:
            raise Stop("unknown")


def main():
    args = json.loads(input())
    desktop = Desktop(args["window"])
    before, _ = desktop.snapshot()
    send(before)
    if args["action"] != "observe" and input() == "go":
        try:
            # The application can still change while the parent rechecks permissions.
            current, refs = desktop.snapshot()
            if current != before:
                raise Stop("stale")
            desktop.perform(args, before, refs)
        except Stop as exc:
            if str(exc) != "unknown":
                send({"blocked": str(exc)})
                return
            raise
        # Native click handlers can apply asynchronously. Observe only. Never repeat input.
        for delay in (0.18 if args["action"] == "click" else 0.04, 0.18):
            time.sleep(delay)
            after, _ = desktop.snapshot()
            if after["rows"] != before["rows"]:
                break
        send(after)


if __name__ == "__main__":
    try:
        main()
    except Stop as exc:
        send({"error": str(exc)})
    except Exception:
        send({"error": "unavailable"})
