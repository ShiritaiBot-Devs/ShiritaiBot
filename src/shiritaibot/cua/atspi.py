"""Read a single active Linux application with the system's AT-SPI bindings."""

from __future__ import annotations

import re
import sys
from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING or __package__:
    from .atspi_batch import Batch, Item
else:  # The isolated system interpreter imports siblings by name.
    from atspi_batch import Batch, Item

ACTIONS = {
    "push-button",
    "toggle-button",
    "check-box",
    "radio-button",
    "link",
    "list-item",
    "menu",
    "menu-item",
    "check-menu-item",
    "radio-menu-item",
    "page-tab",
    "combo-box",
    "tree-item",
    "entry",
    "switch",
    "push-button-menu",
    "table-cell",
}
GROUPS = {"panel", "tool-bar", "list-item", "table-row", "section", "grouping", "menu", "dialog"}


class Reference:
    """Use the verified cache path until a live AT-SPI interface is needed."""

    __slots__ = ("reader", "parent", "index", "path")

    def __init__(self, reader, parent, index, path):
        self.reader, self.parent, self.index, self.path = reader, parent, index, path

    def live(self):
        reader = self.reader
        if self.path not in reader.refs:
            node = self.parent.get_child_at_index(self.index)
            if node is None or node.path != self.path or node.app.bus_name != reader.owner:
                raise ValueError("accessibility object replaced")
            reader.refs[self.path] = node
        return reader.refs[self.path]

    def __getattr__(self, name):
        return getattr(self.live(), name)


class Reader:
    actions = ACTIONS

    def __init__(self):
        import_module("gi").require_version("Atspi", "2.0")
        self.api = import_module("gi.repository.Atspi")
        self.api.set_timeout(450, 650)
        self.screen = self.api.CoordType.SCREEN
        self.context = import_module("gi.repository.GLib").MainContext.default()
        self.api_error = import_module("gi.repository.GLib").Error
        self.transient_errors = (self.api_error, ValueError)
        self.batch: Batch | None = None
        self.items: dict[str, Item] = {}
        self.refs: dict = {}
        self.owner = ""
        self.walking = False
        self.notify = self.listener = None
        self.watched_bus = ""

    def listen(self, respond, notify):
        # Keep AT-SPI's main context alive between requests, including while the
        # model is running. All output remains serialized on this one thread.
        glib = import_module("gi.repository.GLib")
        loop = glib.MainLoop()
        self.notify = notify

        def receive(*_):
            if not respond():
                loop.quit()
                return False
            return True

        glib.io_add_watch(
            sys.stdin.fileno(), glib.PRIORITY_DEFAULT, glib.IO_IN | glib.IO_HUP, receive
        )
        loop.run()

    def watch(self, app):
        if not self.notify or self.listener is not None:
            return
        self.watched_bus = app.app.bus_name

        # Listen for invalidations only. Decoding source Accessible objects
        # in libatspi callbacks can crash when Chromium removes a live row.
        try:
            if not self.batch:
                self.batch = Batch()
            self.listener = self.batch.subscribe(self.watched_bus, self.notify)
        except (AttributeError, ImportError, TypeError, self.api_error):
            return

    def children(self, node):
        item = self.items.get(node.path)
        if item and item.live_children:
            count = node.get_child_count()
            if count != item.live_children:
                raise ValueError("accessibility list changed")
            for i in range(count):
                child = node.get_child_at_index(i)
                if child is None or child.app.bus_name != self.owner or child.path in self.items:
                    raise ValueError("inconsistent accessibility list")
                yield child
            return
        if item:
            for i, path in enumerate(item.children):
                yield self.refs.get(path) or Reference(self, node, i, path)
            return
        for i in range(node.get_child_count()):
            child = node.get_child_at_index(i)
            if child is not None:
                if self.walking and len(self.refs) < 1200 and child.app.bus_name == self.owner:
                    self.refs[child.path] = child
                yield child

    def root(self, window):
        # Drain change notifications while the worker was idle. Re-query the
        # target application even if its toolkit failed to emit a state change.
        for _ in range(64):
            if not self.context.pending():
                break
            self.context.iteration(False)
        self.walking = False
        self.items = {}
        self.unavailable = "app_not_registered"
        matches = []
        for app in self.children(self.api.get_desktop(0)):
            try:
                pid = app.get_process_id()
            except self.api_error:
                continue
            if pid != window["pid"]:
                continue
            self.unavailable = "window_not_matched"
            app.clear_cache()
            windows = list(self.children(app))
            for win in windows:
                if win.get_name() != window["title"]:
                    continue
                flags = win.get_state_set()
                if not flags.contains(self.api.StateType.ACTIVE):
                    if not window.get("background") or not flags.contains(
                        self.api.StateType.VISIBLE
                    ):
                        continue
                    # Electron can have several same-title frames in one PID.
                    # A passive read must identify a single visible X11 client
                    # without asking the WM to raise it or grant it input.
                    rect = win.get_extents(self.api.CoordType.SCREEN)
                    bounds = tuple(window[k] for k in ("left", "top", "width", "height"))
                    if (rect.x, rect.y, rect.width, rect.height) != bounds:
                        continue
                matches.append((win, len(windows)))
        if len(matches) == 1:
            self.window, count = matches[0]
            app = self.window.get_application()
            self.watch(app)
            toolkit = (app.get_toolkit_name() or "").lower()
            self.chromium = toolkit == "chromium"
            self.gtk4 = toolkit == "gtk" and (app.get_toolkit_version() or "").startswith("4.")
            self.dx = self.dy = 0
            self.screen = self.api.CoordType.SCREEN
            if self.gtk4:
                # GTK 4.8 reports window-local bounds even for SCREEN on
                # X11. The larger asymmetric client-side shadows are only
                # admissible when both client dimensions agree with X11.
                self.screen = self.api.CoordType.WINDOW
                frame = self.window.get_extents(self.screen)
                dw, dh = window["width"] - frame.width, window["height"] - frame.height
                border = window.get("frame_extents")
                if border and (dw or dh):
                    left, right, top, bottom = border
                    if left + right != dw or top + bottom != dh:
                        return None
                elif 0 <= dw <= 32 and 0 <= dh <= 32:
                    left, top = dw // 2, dh // 2
                else:
                    return None
                self.dx = window["left"] + left - frame.x
                self.dy = window["top"] + top - frame.y
            if self.chromium or (self.gtk4 and count == 1):
                self.refresh(window)
            return self.window
        return None

    def invalidate(self):
        # A disappearing descendant can leave the parent proxy stale even
        # when the next inventory uses the same bus and renderer process.
        self.refs.clear()
        self.items.clear()

    def refresh(self, window):
        # Only reuse opaque object references on the same bus connection.
        # A fresh GetItems reply supplies the current order and properties.
        # Branches absent from the cache are walked live, without cached IDs.
        self.walking = True
        if self.owner != self.window.app.bus_name:
            self.owner = self.window.app.bus_name
            self.refs.clear()
        if not self.chromium and len(self.refs) < 24:
            return
        try:
            if self.batch is None:
                self.batch = Batch()
            self.items = self.batch.read(
                self, self.window, window["pid"], background=window.get("background", False)
            )
        except (
            self.api_error,
            ImportError,
            AttributeError,
            OSError,
            TypeError,
            ValueError,
            OverflowError,
        ):
            self.batch = None
        self.refs = {k: node for k, node in self.refs.items() if k in self.items}

    def is_modal(self, window):
        return window.get_state_set().contains(self.api.StateType.MODAL) or (
            window.get_role().value_nick in {"dialog", "alert", "file-chooser"}
        )

    def label(self, node):
        for relation in node.get_relation_set() or ():
            if relation.get_relation_type() == self.api.RelationType.LABELLED_BY:
                return " ".join(
                    relation.get_target(i).get_name() or ""
                    for i in range(min(3, relation.get_n_targets()))
                )
        return node.get_description() or ""

    def _message_direction(self, node):
        # Only export a categorical cue from an explicit ancestor marker.
        # Alignment, avatar location and arbitrary class strings aren't proof.
        for _ in range(7):
            node = node.get_parent()
            if not node or node == self.window:
                break
            classes = node.get_attributes().get("class", "").split()
            if any(
                re.fullmatch(
                    r"(?:message|bubble|chat|msg)(?:[-_]\w+)*[-_]+(?:self|outgoing)", token, re.I
                )
                for token in classes
            ):
                return "self"
        return ""

    def _empty_block(self, node) -> bool:
        # Chromium represents an empty contenteditable <div><br></div>
        # as a multiline block with one static newline. Never strip actual
        # whitespace, embedded objects, plain text areas or unreadable text.
        if node.get_child_count() != 1 or node.get_attributes().get("tag") != "div":
            return False
        child = node.get_child_at_index(0)
        return bool(
            child
            and child.get_role().value_nick == "static"
            and child.get_child_count() == 0
            and child.get_state_set().contains(self.api.StateType.EDITABLE)
            and "Text" in child.get_interfaces()
            and child.get_character_count() == 1
            and child.get_text(0, 1) == "\n"
        )

    def _single_paragraph(self, node) -> str:
        # An embedded paragraph is represented by U+FFFC on the focused
        # container. Only accept a complete literal echoed by its sole text
        # leaf. Images, attachments, mixed markup and truncation are unknown.
        if node.get_child_count() != 1 or node.get_attributes().get("tag") != "div":
            return ""
        line = node.get_child_at_index(0)
        if (
            not line
            or line.get_role().value_nick != "paragraph"
            or line.get_child_count() != 1
            or "Text" not in line.get_interfaces()
            or not line.get_state_set().contains(self.api.StateType.EDITABLE)
        ):
            return ""
        count = line.get_character_count()
        if not 0 < count <= 320:
            return ""
        leaf = line.get_child_at_index(0)
        text = line.get_text(0, count)
        if (
            not text
            or "\ufffc" in text
            or not leaf
            or leaf.get_role().value_nick != "static"
            or leaf.get_child_count()
            or "Text" not in leaf.get_interfaces()
            or leaf.get_character_count() != count
            or leaf.get_text(0, count) != text
        ):
            return ""
        return text

    def describe(self, node):
        flag = self.api.StateType
        item = self.items.get(node.path)
        has = item.has if item else node.get_state_set().contains
        # GTK4 omits SHOWING and ENABLED for visible, sensitive children.
        # Keep the established checks for other AT-SPI implementations.
        if (not self.gtk4 and not has(flag.SHOWING)) or not has(flag.VISIBLE) or has(flag.DEFUNCT):
            return None
        role = item.role if item else node.get_role().value_nick
        # GTK 4.8 exposes a tooltip as an ordinary filler with a child
        # label, using coordinates relative to the transient popup.
        if role == "tool-tip" or (
            self.gtk4
            and role == "filler"
            and (item.name if item else node.get_name()) == "GtkTooltipWindow"
        ):
            return None
        if role == "password-text":
            return {"private": True}
        modal = has(flag.MODAL) or role in {"dialog", "alert"}
        interfaces = item.interfaces if item else node.get_interfaces()
        if "Component" not in interfaces:
            return {"modal": modal}
        editable = has(flag.EDITABLE) and not has(flag.READ_ONLY)
        actionable = editable or role in ACTIONS
        row_surface = False
        if not actionable and "Action" in interfaces:
            actions = item.actions if item else None
            if actions is None:
                # Some GTK widgets still advertise actions while disabled,
                # then reject GetName(0). Do not infer a click from that.
                try:
                    actions = [node.get_action_name(i) for i in range(min(node.get_n_actions(), 8))]
                except self.api_error:
                    actions = []
            actionable = any(
                (action or "").casefold() in {"click", "press", "activate", "toggle"}
                for action in actions
            )
            # Chromium lists can separate a selectable row from the full-row
            # click handler. Reject controls with their own keyboard semantics.
            row_surface = (
                self.chromium
                and role in {"section", "panel"}
                and not modal
                and "click" in actions
                and set(actions) <= {"click", "showContextMenu"}
                and not any(has(f) for f in (flag.FOCUSABLE, flag.CHECKABLE, flag.SELECTABLE))
            )
        if not actionable and role not in GROUPS | {
            "label",
            "heading",
            "static",
            "text",
            "paragraph",
            "status-bar",
            "notification",
            "alert",
        }:
            return {"modal": modal}
        if item and item.bounds is not None:
            x, y, width, height = item.bounds
        else:
            bounds = node.get_extents(self.screen)
            x, y, width, height = bounds.x, bounds.y, bounds.width, bounds.height
        name = (item.name if item else node.get_name()) or ""
        if not name and actionable:
            name = (
                item.fallback_name if item and item.fallback_name is not None else self.label(node)
            )
        if self.gtk4 and role == "push-button" and name:
            if item:
                label = self.items[item.children[0]].name if len(item.children) == 1 else ""
            else:
                child = node.get_child_at_index(0) if node.get_child_count() == 1 else None
                label = child.get_name() if child else ""
            if label and name == f"{label} {label}":
                name = label
        value = ""
        value_known = not editable
        if not editable and item and item.static_text is not None:
            value = item.static_text
        elif "Text" in interfaces and (
            editable or role in {"text", "paragraph", "entry", "static"}
        ):
            # Chromium rich editors may be sections or panels, not entries.
            # A failed read must never look like a verified empty editor.
            count = node.get_character_count()
            if count >= 0:
                value = node.get_text(0, min(count, 320 if editable else 1200)) if count else ""
                value_known = isinstance(value, str) and (count == 0 or bool(value))
                if (
                    editable
                    and self.chromium
                    and role in {"section", "panel"}
                    and value in ("\n", "\ufffc")
                    and count == 1
                    and has(flag.MULTI_LINE)
                    and has(flag.FOCUSABLE)
                ):
                    if value == "\n" and self._empty_block(node):
                        value = ""
                    elif value == "\ufffc" and has(flag.FOCUSED):
                        value = self._single_paragraph(node) or value
        hints = {}
        if row_surface and not name and not value:
            hints["row_surface"] = True
        if (
            self.chromium
            and actionable
            and not editable
            and role in {"paragraph", "text"}
            and not name
            and value
            and 0 < len(value.strip()) <= 180
            and "\ufffc" not in value
        ):
            # Use the paragraph's own accessible text. Wrapped lines appear
            # as separate static children and can repeat elsewhere on screen.
            name = value
            hints["label_source"] = "native_text"
            if direction := self._message_direction(node):
                hints["sender_hint"] = direction
        state = {}
        for key, condition, supported in (
            ("focused", flag.FOCUSED, False),
            (
                "checked",
                flag.CHECKED,
                has(flag.CHECKABLE) or role in {"check-box", "radio-button", "switch"},
            ),
            ("selected", flag.SELECTED, has(flag.SELECTABLE)),
            ("expanded", flag.EXPANDED, has(flag.EXPANDABLE)),
            ("pressed", flag.PRESSED, role == "toggle-button"),
        ):
            if supported or has(condition):
                state[key] = str(has(condition)).lower()
        if has(flag.INDETERMINATE):
            state["checked"] = "mixed"
        if editable:
            state["editable"] = "true"
            if not value_known:
                state["value_unavailable"] = "true"
        return {
            **hints,
            "id": node.path,
            "modal": modal,
            "role": role,
            "name": name,
            "value": value,
            "state": state,
            "disabled": actionable
            and not ((self.gtk4 or has(flag.ENABLED)) and has(flag.SENSITIVE)),
            "actionable": actionable,
            "group": role in GROUPS,
            "bounds": [x + self.dx, y + self.dy, width, height],
        }

    def hit(self, node, x, y):
        if isinstance(node, Reference):
            node = node.live()
        # GTK may return a child label, or the first container in the path.
        current = self.window
        for _ in range(40):
            child = current.get_accessible_at_point(x - self.dx, y - self.dy, self.screen)
            if not child or child == current:
                break
            if child == node:
                return True
            current = child
        if self.chromium and current and current != self.window:
            # Chromium Views can put an empty, full-client native View above
            # the renderer. Only the renderer knows which DOM node is under it.
            renderer_hit = self._renderer_hit(current, x, y)
            if renderer_hit:
                current = renderer_hit
        for _ in range(40):
            if current == self.window or not current:
                break
            if current == node:
                return True
            current = current.get_parent()
        return False

    def _renderer_hit(self, view, x, y):
        flag = self.api.StateType

        def bounds(node):
            rect = node.get_extents(self.screen)
            return rect.x, rect.y, rect.width, rect.height

        def empty_view(node):
            return (
                node.get_role().value_nick == "panel"
                and node.get_attributes().get("class") == "View"
                and not node.get_name()
                and not node.get_description()
                and not any(
                    node.get_state_set().contains(f)
                    for f in (flag.FOCUSABLE, flag.FOCUSED, flag.MODAL, flag.EDITABLE)
                )
                and bounds(node) == bounds(self.window)
            )

        if (
            view.get_role().value_nick != "panel"
            or view.get_child_count() != 0
            or not empty_view(view)
            or view.get_character_count() != 0
            or view.get_n_actions() > 2
            or any(
                view.get_action_name(i) not in {"doDefault", "showContextMenu"}
                for i in range(view.get_n_actions())
            )
        ):
            return None
        parent = view.get_parent()
        if not parent or parent.get_child_count() != 2 or not empty_view(parent):
            return None
        host, overlay = parent.get_child_at_index(0), parent.get_child_at_index(1)
        if overlay != view or not host or not empty_view(host):
            return None
        # Require two live hit tests at the same point to agree inside one
        # document. Never synthesize a hit from geometry or a known label.
        hit = host.get_accessible_at_point(x, y, self.screen)
        current = hit
        for _ in range(40):
            if not current or current == host:
                break
            if current.get_role().value_nick == "document-web":
                if (
                    current.get_parent() == host
                    and current.get_state_set().contains(flag.SHOWING)
                    and current.get_state_set().contains(flag.VISIBLE)
                    and current.get_accessible_at_point(x, y, self.screen) == hit
                ):
                    return hit
                break
            current = current.get_parent()
        return None
