"""A bounded, read-only accessibility worker. Runs in an isolated OS Python process.

Keep this file stdlib-only so Linux can use the system's PyGObject. An unresponsive
application must not block the event loop or outlive cancellation of the CUA stage.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict, deque
from importlib import import_module
from pathlib import Path
from threading import Lock, Thread
from typing import Any

MAX_NODES = 1200
MAX_DEPTH = 40


def clean(value, limit=220) -> str:
    return " ".join(str(value or "").split())[:limit]


def row_caption(parts, control):
    """Resolve a two-line label inside one anonymous, actionable list row."""
    if not 2 <= len(parts) <= 12:
        return None
    # Match inline fragments (e.g. a highlighted substring) to their own
    # baseline. Two columns or overlapping labels cannot name the same item.
    lines = []
    for x, y, w, h, text in sorted(parts, key=lambda p: (p[1] + p[3] // 2, p[0])):
        center = y + h // 2
        if not lines or abs(center - lines[-1][0]) > min(h, lines[-1][1]) // 2:
            lines.append((center, h, []))
        lines[-1][2].append((x, x + w, text))
    if len(lines) != 2:
        return None
    labels = []
    for _, height, fragments in lines:
        label, end = "", None
        for x, right, text in sorted(fragments):
            if end is not None:
                if not -1 <= x - end <= height:
                    return None
                if x - end > 2:
                    label += " "
            label += text
            end = right
        labels.append(label)
    name, detail = labels
    area = " · ".join(filter(None, (control["area"], detail)))
    if len(name) > 180 or len(area) > 120 or name == detail or "\ufffc" in name + area:
        return None
    return name, area


def row_surfaces(controls, paths, surfaces, fragments):
    """Bind a selectable row to its own anonymous click handler, never to an icon."""
    if not surfaces:
        return {}
    indices = {path: i for i, path in enumerate(paths)}
    children = defaultdict(list)
    for i, path in enumerate(paths):
        children[path[:-1]].append(i)
    bound = {}
    for i in surfaces:
        path = paths[i][:-1]
        if path not in indices or children[path] != [i]:
            continue
        parent = indices[path]
        row, child = controls[parent], controls[i]
        if (
            row["role"] != "list-item"
            or not row["name"]
            or "selected" not in row["state"]
            or row["disabled"]
            or child["disabled"]
            or child["state"]
            or child["name"]
            or row["bounds"] != child["bounds"]
            or row["id"] == child["id"]
        ):
            continue
        # A row label and its two rendered lines must independently agree.
        # Keep the child ID in the snapshot so a hover swap invalidates it.
        caption = row_caption(fragments[i], {"area": ""})
        if caption and "".join("".join(caption).split()) == "".join(row["name"].split()):
            row["surface_id"] = child["id"]
            bound[i] = parent
    return bound


def covered_indices(reader, labels: dict, lines: list[str]) -> set[int]:
    """Resolve conflicting text at coincident centers. Never guess the stacking order."""
    hidden: set[int] = set()
    budget = 32
    for (x, y), nodes in labels.items():
        if len(nodes) > budget or len({lines[i] for i, _ in nodes}) < 2:
            continue
        budget -= len(nodes)
        # Hit testing only changes the spatial reading. It cannot resolve an
        # ambiguous click or hide fields from privacy and identity checks.
        visible = {i for i, node in nodes if reader.hit(node, x, y)}
        if visible:
            hidden.update(i for i, _ in nodes if i not in visible)
    return hidden


def read(reader, window: dict, point: list[int] | None = None, spatial=False) -> dict:
    """Normalize native coordinates, labels and state inside the bound client area."""
    root = reader.root(window)
    if root is None:
        if getattr(reader, "unavailable", "") == "app_not_registered":
            return {"unavailable": "app_not_registered"}
        return {}
    left, top, width, height = (window[k] for k in ("left", "top", "width", "height"))
    queue: deque[tuple[Any, tuple[int, ...], tuple[str, ...], bool, bool, bool, bool]] = deque(
        [(root, (), (), False, False, False, False)]
    )
    controls, lines, centers = [], [], []
    control_paths, line_paths, unnamed_paths = [], [], []
    dialogs: list[tuple[int, ...]] = []
    unnamed: dict[tuple[int, ...], tuple[int, set[str]]] = {}
    fragments = defaultdict(list)
    surfaces = []
    widget_text: set[int] = set()
    live_text: set[int] = set()
    captions_only: set[int] = set()
    labels = defaultdict(list)
    overflow = False
    # The window itself may be a modal even when all its children are labels.
    modal = bool(hasattr(reader, "is_modal") and reader.is_modal(root))
    page_keys = spatial and not modal
    hits: list[tuple[int, tuple[int, ...]]] = []
    label_hits = []
    count = 0
    while queue:
        node, path, context, disabled, in_widget, live, editor = queue.popleft()
        count += 1
        item = reader.describe(node) if path else {}
        if item is None:  # Hidden subtree.
            continue
        if item.get("private"):
            return {"private": True}
        modal |= bool(item.get("modal"))
        if item.get("modal"):
            dialogs.append(path)
            # A popup starts a new accessibility context, even if the host
            # advertises the whole window or a parent pane as clickable.
            context, in_widget, live = (), False, False
        # A live region's changing content often lives on a static text
        # descendant. Preserve it for observation and explicit checks.
        live = live or item.get("role") in {"status-bar", "notification", "StatusBar"}
        if spatial and (
            item.get("modal")
            or item.get("role") in {"dialog", "alert", "AXSheet", "Window"}
            or (item.get("actionable") and item.get("state", {}).get("focused") == "true")
        ):
            page_keys = False
        editor = editor or item.get("state", {}).get("editable") == "true"
        name = clean(item.get("name"))
        disabled = disabled or item.get("disabled", False)
        # Some toolkit buttons export their caption only as a child. Recover
        # it from the same subtree, never by proximity to a neighbouring label.
        parent = None
        if unnamed and in_widget:
            for depth in range(len(path) - 1, 0, -1):
                if parent := unnamed.get(path[:depth]):
                    break
            if parent and item.get("actionable"):
                parent[1].add("")  # Nested targets cannot label their container.
        # An editor value, a button caption and the text nested inside a row
        # are useful observations. None independently identify the open item.
        in_widget = in_widget or item.get("actionable", False)
        if bounds := item.get("bounds"):
            x, y, w, h = (round(n) for n in bounds)
            # Accessible trees often contain offscreen items or window chrome.
            # Do not expose or click those, even if the framework says "visible".
            if (
                w > 0
                and h > 0
                and left <= x
                and top <= y
                and x + w <= left + width
                and y + h <= top + height
            ):
                center = [x - left + w // 2, y - top + h // 2]
                if parent and not item.get("actionable") and not item.get("group"):
                    px, py, pw, ph = controls[parent[0]]["bounds"]
                    if (
                        left + px <= x
                        and x + w <= left + px + pw
                        and top + py <= y
                        and y + h <= top + py + ph
                    ):
                        captions = {name, clean(item.get("value"))} - {""}
                        parent[1].update(captions)
                        if len(captions) == 1:
                            fragments[parent[0]].append((x, y, w, h, next(iter(captions))))
                for field in ("name", "value"):
                    # Keep visible log tails separate from the short action
                    # labels. A region may contain text but no clickable node.
                    line = clean(item.get(field), 1200)
                    if line and (
                        not lines
                        or lines[-1] != line
                        or centers[-1] != center
                        or (dialogs and line_paths[-1] != path)
                    ):
                        if spatial:
                            labels[left + center[0], top + center[1]].append((len(lines), node))
                        lines.append(line)
                        line_paths.append(path)
                        centers.append(center)
                        if not editor and (
                            live
                            or item.get("role")
                            in {
                                "static",
                                "label",
                                "text",
                                "paragraph",
                                "heading",
                                "Text",
                                "AXStaticText",
                            }
                        ):
                            captions_only.add(len(lines) - 1)
                    if line and live:
                        live_text.add(len(lines) - 1)
                    if line and in_widget:
                        widget_text.add(len(lines) - 1)
                    if (
                        point
                        and line
                        and not in_widget
                        and not disabled
                        and [left + center[0], top + center[1]] == point
                        and reader.hit(node, *point)
                    ):
                        label_hits.append(len(lines) - 1)
                state = item.get("state", {})
                if item.get("actionable"):
                    if not name and state.get("editable") != "true":
                        unnamed[path] = (len(controls), set())
                        if item.get("row_surface") and item.get("id"):
                            surfaces.append(len(controls))
                    area = " · ".join(c for c in context if c != name)[:160]
                    if (
                        point
                        and x <= point[0] < x + w
                        and y <= point[1] < y + h
                        and reader.hit(node, *point)
                    ):
                        hits.append((len(controls), path))
                    control_paths.append(path)
                    controls.append(
                        {
                            **{k: item[k] for k in ("label_source", "sender_hint") if item.get(k)},
                            "id": clean(item.get("id")) or ".".join(map(str, path)),
                            "role": item["role"],
                            "name": name,
                            "area": area,
                            "state": state,
                            **(
                                {
                                    "value": item["value"][:320]
                                    if isinstance(item.get("value"), str)
                                    else ""
                                }
                                if state.get("editable") == "true"
                                else {}
                            ),
                            "disabled": disabled,
                            "bounds": [x - left, y - top, w, h],
                        }
                    )
                if item.get("group") and name and name not in context:
                    context = (*context[-1:], name)
        for i, child in enumerate(reader.children(node)):
            if count + len(queue) >= MAX_NODES or len(path) >= MAX_DEPTH:
                overflow = True
                break
            queue.append((child, (*path, i), context, disabled, in_widget, live, editor))
    # A row and its button can both contain the point. Only the innermost
    # matching node may receive a click. Overlapping siblings stay ambiguous.
    hit = [
        index
        for index, path in hits
        if not any(other[: len(path)] == path and other != path for _, other in hits)
    ]
    if surfaces and not overflow:
        bound = row_surfaces(controls, control_paths, surfaces, fragments)
        # Only a live hit on BOTH nodes can address the row. An inner
        # button remains the innermost hit and can never bubble up.
        matched = {i for i, _ in hits}
        if any(i in bound.values() or (i in bound and bound[i] not in matched) for i in hit):
            hit = []
        else:
            hit = [bound.get(i, i) for i in hit]
    unknown = []
    unknown_hits = []
    omitted = set()
    siblings = defaultdict(list)
    for path, (index, names) in unnamed.items():
        c = controls[index]
        if (
            not overflow
            and "" not in names
            and len(names) > 1
            and c["role"] in {"section", "panel", "list-item", "table-row", "ListItem", "AXRow"}
            and c["state"].get("editable") != "true"
            and {part[-1] for part in fragments[index]} == names
        ):
            x, y, w, h = c["bounds"]
            siblings[path[:-1], c["role"], x, w, h].append((y, index))
    for rows in siblings.values():
        rows.sort()
        if len(rows) < 2 or any(
            y + controls[i]["bounds"][3] > following
            for (y, i), (following, _) in zip(rows, rows[1:])
        ):
            continue
        captions_by_row = {
            i: caption for _, i in rows if (caption := row_caption(fragments[i], controls[i]))
        }
        if len(captions_by_row) >= 2:
            for i, (primary, secondary) in captions_by_row.items():
                controls[i].update(name=primary, area=secondary, label_source="descendant")
    for index, names in unnamed.values():
        control = controls[index]
        if control["name"]:
            continue
        if not overflow and len(names) == 1 and "" not in names:
            control.update(name=next(iter(names)), label_source="descendant")
        else:
            omitted.add(index)
            unnamed_paths.append(control_paths[index])
            if index in hit:
                unknown_hits.append(len(unknown))
            unknown.append({k: control[k] for k in ("id", "role", "bounds", "disabled", "state")})
    if omitted:
        retained = {i: c for i, c in enumerate(controls) if i not in omitted}
        remap = {old: i for i, old in enumerate(retained)}
        # A hit on an unresolved child must not fall through to its parent.
        hit = [remap[i] for i in hit] if not omitted.intersection(hit) else []
        control_paths = [control_paths[i] for i in retained]
        controls = list(retained.values())
    scope = {}
    if dialogs:
        # A single nested chain has an unambiguous innermost dialog. Sibling
        # dialogs have no reliable stacking order in an accessibility tree.
        dialog = max(dialogs, key=len)
        if overflow or any(dialog[: len(p)] != p for p in dialogs):
            scope = {"ambiguous_dialog": True}
        else:

            def within(paths):
                return [i for i, p in enumerate(paths) if p[: len(dialog)] == dialog]

            scope = {
                "dialog": {
                    "text": within(line_paths),
                    "controls": within(control_paths),
                    "unlabeled": within(unnamed_paths),
                }
            }
    return {
        **scope,
        "text": lines,
        "centers": centers,
        "widget_text": sorted(widget_text),
        **({"captions": sorted(captions_only)} if captions_only else {}),
        **({"live_text": sorted(live_text)} if live_text else {}),
        **(
            {"covered": sorted(covered_indices(reader, labels, lines)), "pageKeys": page_keys}
            if spatial
            else {}
        ),
        "controls": controls,
        "unlabeled": unknown,
        **({"unlabeled_hit": unknown_hits} if point is not None else {}),
        "modal": modal,
        "overflow": overflow,
        "hit": hit,
        "label_hits": label_hits,
    }


def serve(reader):
    """A notification can wake the host but carries no text or target IDs."""
    dirty = 0
    lock = Lock()
    watching = False

    def notify(focus=False):
        nonlocal dirty
        # At most one ordinary signal and one focus escalation per read.
        level = 2 if focus else 1
        with lock:
            if dirty < level:
                dirty = level
                sys.stdout.buffer.write(b"F\n" if focus else b"!\n")
                sys.stdout.buffer.flush()

    def listen(window):
        # The platform's run loop is owned by this disposable reader process.
        # A missing event API only disables push, never the normal read path.
        try:
            reader.events(window, notify)
        except (ImportError, AttributeError, OSError, TypeError, ValueError, RuntimeError):
            return

    def respond():
        nonlocal dirty, watching
        line = sys.stdin.buffer.readline()
        if not line:
            return False
        with lock:
            dirty = 0
        request = json.loads(line)
        try:
            tree = read(reader, **request)
        except getattr(reader, "transient_errors", ()):
            # GLib discards an I/O callback on an uncaught exception. A row
            # disappearing during a walk must still complete the request.
            # Never publish a partial tree or include application error text.
            if hasattr(reader, "invalidate"):
                reader.invalidate()
            tree = {"unavailable": "changed_during_read"}
        if tree and not watching and not tree.get("private") and hasattr(reader, "events"):
            watching = True
            Thread(target=listen, args=(request["window"],), daemon=True).start()
        response = json.dumps(tree, ensure_ascii=False)
        with lock:
            sys.stdout.buffer.write((response + "\n").encode("utf-8", errors="backslashreplace"))
            sys.stdout.buffer.flush()
        return True

    if hasattr(reader, "listen"):
        reader.listen(respond, notify)
    else:
        while respond():
            pass


if __name__ == "__main__":
    module = {"linux": "atspi", "win32": "uia", "darwin": "ax"}[sys.platform]
    # -I removes the working directory and the script's own path. Load only our
    # installed sibling module. No module name or path comes from a request.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    serve(import_module(module).Reader())
