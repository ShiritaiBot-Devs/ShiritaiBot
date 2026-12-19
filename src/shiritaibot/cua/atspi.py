"""Optional Linux helper. Runs with system Python for its native GI bindings."""

from __future__ import annotations

import json
import sys
from collections import deque
from importlib import import_module

ACTIONABLE = {
    "push-button",
    "toggle-button",
    "check-box",
    "radio-button",
    "link",
    "list-item",
    "menu",
    "menu-item",
    "page-tab",
    "combo-box",
    "tree-item",
    "entry",
    "switch",
}


def read(atspi, pid: int, title: str) -> dict:
    def children(node):
        for i in range(min(node.get_child_count(), 256)):
            child = node.get_child_at_index(i)
            if child is not None:
                yield child

    state = atspi.StateType
    atspi.set_timeout(120, 180)
    matches = [
        win
        for app in children(atspi.get_desktop(0))
        if app.get_process_id() == pid
        for win in children(app)
        if win.get_state_set().contains(state.ACTIVE) and win.get_name() == title
    ]
    if len(matches) != 1:
        return {}
    queue = deque(children(matches[0]))
    text, controls = [], []
    for _ in range(400):
        if not queue:
            break
        node = queue.popleft()
        states = node.get_state_set()
        if not states.contains(state.SHOWING) or not states.contains(state.VISIBLE):
            continue
        role = node.get_role().value_nick
        if role == "password-text":
            return {"private": True}
        if len(queue) < 400:
            queue.extend(children(node))
        if role not in ACTIONABLE and role not in {
            "label",
            "heading",
            "static",
            "text",
            "paragraph",
        }:
            continue
        bounds = node.get_extents(atspi.CoordType.SCREEN)
        if bounds.width <= 0 or bounds.height <= 0:
            continue
        name = " ".join((node.get_name() or "").split())[:220]
        if name:
            text.append(name)
        if role in {"text", "paragraph"} and "Text" in node.get_interfaces():
            value = node.get_text(0, min(node.get_character_count(), 320))
            if value and value != name:
                text.append(value[:320])
        if not name or not (role in ACTIONABLE or states.contains(state.EDITABLE)):
            continue
        controls.append(
            {
                "name": name,
                "role": role,
                "disabled": not (
                    states.contains(state.ENABLED) and states.contains(state.SENSITIVE)
                ),
                "state": {
                    key: "true"
                    for key, flag in (
                        ("checked", state.CHECKED),
                        ("selected", state.SELECTED),
                        ("pressed", state.PRESSED),
                    )
                    if states.contains(flag)
                },
                "bounds": [bounds.x, bounds.y, bounds.width, bounds.height],
            }
        )
    return {"text": text, "controls": controls, "overflow": bool(queue)}


if __name__ == "__main__":
    import_module("gi").require_version("Atspi", "2.0")
    print(json.dumps(read(import_module("gi.repository.Atspi"), **json.load(sys.stdin))))
