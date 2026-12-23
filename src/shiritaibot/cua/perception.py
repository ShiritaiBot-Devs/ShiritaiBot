"""Project a bound native window onto the objects required for one decision.

The full observation stays local for safety checks. No projection is an input
capability. In particular a label, a screen position or a tree index is not a
stable object identity.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .options import RISK, describe, editable_focus
from .plan import MAX_CONTROLS, Halt, Plan
from .stream import contains, visible

MENUS = {"menu-item", "check-menu-item", "radio-menu-item", "MenuItem", "AXMenuItem"}
ROWS = {"list-item", "tree-item", "ListItem", "TreeItem", "AXRow"}
EDITORS = {"panel", "section", "AXTextArea", "Edit"}
BUTTONS = {"push-button", "Button", "AXButton"}
TRACKABLE = (
    BUTTONS
    | ROWS
    | {
        "entry",
        "toggle-button",
        "page-tab",
        "Edit",
        "TabItem",
        "AXTextField",
        "AXRadioButton",
    }
)


def search_key(value: str) -> str:
    """For finding possible rows only. Never use this as a control identifier."""
    return "".join(unicodedata.normalize("NFKC", value).casefold().split())


def query_echo(item: dict, value: str) -> bool:
    return bool(
        value
        and item["role"] in ROWS
        and not item.get("area")
        and search_key(item["name"]) == search_key(value)
    )


@dataclass(frozen=True)
class ResultRows:
    """Only new selectable rows matching a locally verified field are eligible."""

    query: str
    editor: str
    previous: frozenset[tuple[str, str]]
    category: str = ""

    def has_badge(self, item: dict) -> bool:
        """A planner-specified literal category, separate from the query."""
        badge = self.category.casefold()
        if not badge or search_key(badge) in search_key(self.query):
            return False
        name = item["name"].strip().casefold()
        return item.get("area", "").strip().casefold() == badge or (
            name.endswith(" " + badge) and len(name) > len(badge) + 1
        )

    def confirmed_title(self, previous: dict, current: dict, label: str) -> str:
        """A reopened pane can retain its title through the whole search.

        A title alone, disappearing row alone, or an input echo is insufficient.
        Require the chosen object to match a separately corroborated title and
        the query editor to clear when the result list is dismissed.
        """
        title = current.get("conversation_title", "")
        if (
            not title
            or current.get("modal")
            or current.get("overflow")
            or not search_key(title).startswith(search_key(self.query))
        ):
            return ""
        rows = [
            item for item in previous["controls"] if item["name"] == label and self.matches(item)
        ]
        if len(rows) != 1 or not rows[0].get("id"):
            return ""
        # The native name can have a separate count or type badge. Never
        # accept a common prefix shared with a different longer name.
        caption = label
        if self.category:
            caption = caption.removesuffix(" " + self.category)
        caption = re.sub(r"\s*[（(]\d+[^()（）\d]{0,8}[）)]$", "", caption)  # i18n: ok
        if search_key(title) != search_key(caption):
            return ""
        for view, value in ((previous, self.query), (current, "")):
            fields = [
                c
                for c in view["controls"]
                if c.get("id") == self.editor
                and c["state"].get("editable") == "true"
                and c["state"].get("value_unavailable") != "true"
                and c.get("value") == value
            ]
            if len(fields) != 1:
                return ""
        if any(c.get("id") == rows[0]["id"] or self.matches(c) for c in current["controls"]):
            return ""
        return title

    def matches(self, item: dict) -> bool:
        name = item["name"]
        key = search_key(self.query)
        if (
            item["role"] not in ROWS
            or item["disabled"]
            or item.get("label_source")
            or item["state"].get("editable") == "true"
            or item["state"].get("selected") == "true"
            or not 2 <= len(key) <= 180
            or not 0 < len(name) <= 180
            or (item.get("id", ""), name) in self.previous
            or not search_key(name).startswith(key)
            or query_echo(item, self.query)
            or RISK.search(describe(item))
        ):
            return False
        # Entries that offer to switch search providers are commands. They
        # can include the query and may themselves expose a list-item role.
        return not re.search(
            r"\b(?:web search|search (?:the )?(?:web|internet)|open in browser)\b"
            r"|(?:全网|联网|网络|网页|综合)搜索|在浏览器中打开",  # i18n: ok
            describe(item),
            re.I,
        )


def foreground_view(tree: dict) -> dict:
    """Apply the reader's subtree membership after whole-window privacy checks."""
    if tree.get("ambiguous_dialog"):
        raise Halt("ambiguous")
    if not (scope := tree.get("dialog")):
        return tree
    result = {**tree, "pageKeys": False}
    for name, fields, indices in (
        (
            "text",
            ("text", "centers"),
            ("widget_text", "live_text", "captions", "label_hits", "covered"),
        ),
        ("controls", ("controls",), ("hit",)),
        ("unlabeled", ("unlabeled",), ("unlabeled_hit",)),
    ):
        order = scope[name]
        remap = {old: new for new, old in enumerate(order)}
        for field in fields:
            result[field] = [tree[field][i] for i in order]
        for field in indices:
            if field in tree:
                result[field] = [remap[i] for i in tree[field] if i in remap]
    # The indices above only refer to this sample. A subsequent comparison
    # must not depend on the number of widgets behind the dialog.
    del result["dialog"]
    result["dialog_scoped"] = True
    return result


def view_title(tree: dict) -> str:
    """Two independent controls must identify the same pane, never an input value."""
    if tree.get("modal", True) or tree.get("overflow", True):
        return ""
    editors = [
        c
        for c in tree["controls"]
        if c["role"] in EDITORS
        and c["state"].get("editable") == "true"
        and c["state"].get("value_unavailable") != "true"
        and not c["disabled"]
    ]
    if len(editors) != 1:
        return ""
    editor = editors[0]
    title = editor["name"]
    if not title or title == editor.get("value") or not editor.get("id"):
        return ""
    ex, ey, ew, eh = editor["bounds"]
    # A single line query and its result cannot name a view. Require an
    # independent title-sized control above the same multiline content pane.
    if eh < 40 or ew < 100:
        return ""
    matches = []
    for item in tree["controls"]:
        if (
            item["role"] not in BUTTONS
            or item["name"] != title
            or not item.get("id")
            or item["id"] == editor["id"]
            or item["disabled"]
            or item.get("label_source")
            or item.get("area")
        ):
            continue
        x, y, w, h = item["bounds"]
        if ex <= x + w // 2 < ex + ew and y + h < ey and y <= ey // 3:
            matches.append(item)
    return title if len(matches) == 1 else ""


def has_identity(reader: str, control: dict) -> bool:
    uid = control.get("id", "")
    if reader == "atspi":
        return bool(
            re.fullmatch(
                r"/(?:org/a11y/atspi/accessible/[0-9]+|(?:[A-Za-z0-9_]+/)+a11y/"
                r"[a-f0-9]{8}(?:_[a-f0-9]{4}){3}_[a-f0-9]{12})",
                uid,
            )
        )
    if reader == "uia":
        return bool(re.fullmatch(r"\[-?\d+(?:, -?\d+)+\]", uid))
    # AXIdentifier is optional. A synthesized walk path cannot follow a row.
    return reader == "ax" and bool(uid) and not re.fullmatch(r"\d+(?:\.\d+)*", uid)


def key_surface(state: dict) -> tuple[dict, dict[str, str]] | None:
    """Recognize a native on-screen keyboard bound to one readable focused field."""
    reader = state.get("reader", "")
    if state.get("modal") or state.get("overflow") or reader not in {"atspi", "uia", "ax"}:
        return None
    editor = editable_focus(state["controls"])
    if not editor or not has_identity(reader, editor) or not isinstance(editor.get("value"), str):
        return None
    buttons = {}
    for c in state["controls"]:
        name = c["name"]
        if (
            c["role"] in BUTTONS
            and not c["disabled"]
            and len(name) == 1
            and not c.get("label_source")
            and has_identity(reader, c)
        ):
            if name in buttons:
                return None
            buttons[name] = c["id"]
    if sum(key.isalnum() for key in buttons) < 6 or len(set(buttons.values())) != len(buttons):
        return None
    return editor, buttons


def key_change(previous: dict, current: dict, control: str) -> str:
    """Read a new editor value, even if exactly the same string labels a key."""
    if len(control) != 1:
        return ""
    prior, fresh = key_surface(previous), key_surface(current)
    if (
        not prior
        or not fresh
        or prior[0]["id"] != fresh[0]["id"]
        or control not in prior[1]
        or prior[1] != fresh[1]
        or prior[0]["value"] == fresh[0]["value"]
    ):
        return ""
    return fresh[0]["value"]


def overlaps(a, b) -> bool:
    x, y, w, h = a
    i, j, u, v = b
    return i < x + w and i + u > x and j < y + h and j + v > y


@dataclass(frozen=True)
class Attention:
    labels: frozenset[str]
    area: str = ""
    rect: tuple[int, int, int, int] | None = None
    results: ResultRows | None = None

    def matches(self, item: dict) -> bool:
        return (
            item["name"] in self.labels
            and (not self.area or self.area == item.get("area", ""))
            and visible(item, self.rect)
        )

    def project(self, tree: dict, plan: Plan, *, follow=False) -> tuple | None:
        """Return the exact dependencies of a low-risk named input, or require a full check."""
        if (
            tree.get("modal", True)
            or tree.get("overflow", True)
            or len(tree["controls"]) > MAX_CONTROLS
            or "widget_text" not in tree
            or plan.target.window in {"active", "list"}
            or plan.allow.click_label
            or plan.allow.hotkeys
            or plan.can_capture
        ):
            return None
        targets = [c for c in tree["controls"] if self.matches(c)]
        if plan.allow.fill:
            targets = [c for c in targets if c["state"].get("editable") == "true"]
        if self.results:
            # Reject a new alternative or an edited query, even when the
            # model's chosen row is still present at the same location.
            candidates = [
                c for c in tree["controls"] if visible(c, self.rect) and self.results.matches(c)
            ]
            if targets != candidates or not any(
                c.get("id") == self.results.editor
                and c["state"].get("focused") == "true"
                and c["state"].get("editable") == "true"
                and c.get("value") == self.results.query
                for c in tree["controls"]
            ):
                return None
        if not targets or len(targets) != len({c["name"] for c in targets}):
            return None
        ids = [c.get("id") for c in tree["controls"]]
        for item in targets:
            context_click = (
                plan.allow.actions == ["right_click"]
                and item.get("label_source") == "native_text"
                and item["role"] in {"text", "paragraph"}
            )
            if (
                not has_identity(tree["reader"], item)
                or ids.count(item["id"]) != 1
                or item["disabled"]
                or RISK.search(describe(item))
                or (
                    not context_click
                    and (
                        item.get("label_source")
                        or (
                            item["role"] not in TRACKABLE
                            and not (plan.allow.fill and item["role"] in EDITORS)
                        )
                    )
                )
                or (plan.allow.fill and item["state"].get("editable") != "true")
            ):
                return None
        regions = [c["bounds"] for c in targets]
        protected = []
        for c in [*tree["controls"], *tree.get("unlabeled", [])]:
            if c in targets:
                continue
            if (
                c["role"] in MENUS
                or c.get("header")
                or c.get("state", {}).get("focused") == "true"
                or c.get("state", {}).get("selected") == "true"
                or any(overlaps(c["bounds"], b) for b in regions)
            ):
                protected.append(c)
        # Keep independent context labels by default. Only explicitly marked
        # live regions outside the target can be omitted from this check.
        anchor = plan.allow.require_text
        expected = plan.verify.expected
        covered = set(tree["widget_text"]) | set(tree.get("covered", ()))
        updates = set(tree.get("live_text", ()))
        centers = tree.get("centers", [])
        context = []
        for i, line in enumerate(tree["text"]):
            if i in covered:
                continue
            if i in updates and i < len(centers) and line not in {anchor, expected}:
                x, y = centers[i]
                if not any(overlaps(b, (x, y, 1, 1)) for b in regions):
                    continue
            context.append(line)
        title = view_title(tree)
        if anchor and anchor not in {plan.target.window, title, *context}:
            return None

        def key(c):
            if follow and c["role"] in ROWS and c["state"].get("focused") != "true":
                # Only the position may move, never the identity or size.
                return {**c, "bounds": c["bounds"][2:]}
            return c

        return (
            tree["reader"],
            title,
            context,
            protected,
            sorted((c["id"], key(c)) for c in targets),
        )


def local_text(state: dict, rect) -> str:
    if not rect:
        return state["text"]
    return "\n".join(line for center, line in state.get("spans", ()) if contains(rect, center))


def view_excerpt(previous: dict, current: dict) -> str:
    """Short post-action reading for the planner. Never used to verify an input."""
    if current.get("overflow"):
        return ""
    # Returning to the original pane after closing a dialog can expose
    # old messages. Only pass new live hints in that case.
    pane = current.get("conversation_title")
    changed = current.get("dialog_scoped") or (
        pane and not previous.get("dialog_scoped") and pane != previous.get("conversation_title")
    )
    known = set(previous["text"].splitlines())
    live = set(current.get("live_labels", ()))
    captions = dict.fromkeys(
        line
        for line in current.get("captions", ())
        if line not in known and (changed or line in live) and 0 < len(line) <= 220
    )
    lines = []
    remaining = 640
    for line in sorted(captions, key=lambda text: text not in live):
        if len(line) + 1 <= remaining:
            lines.append(line)
            remaining -= len(line) + 1
    return "\n".join(lines)


def focused_view(state: dict, labels: frozenset[str], rect) -> dict:
    """Send only the closed shortlist to the selector. Preserve original index keys."""
    items = [c for c in state["controls"] if c["name"] in labels and visible(c, rect)]
    text = "\n".join(describe(item) for item in items)
    return {
        "title": state["title"],
        "path": state["path"],
        "reader": state.get("reader", "dom"),
        "size": state.get("size"),
        "text": text,
        "context": text,
        "controls": state["controls"],
        "overflow": state["overflow"],
        "shortlist": True,
    }


def similar_groups(controls: list[dict], goal: str) -> list[list[str]]:
    """Surface possible collisions. Never merge items or infer who owns them."""
    # Use a short inverted index, not a quadratic edit-distance pass. Ignore
    # punctuation and casing for this hint only. Raw names remain the selectors.
    buckets: dict[tuple, list[str]] = {}
    by_name: dict[tuple[str, str], list[str]] = {}
    goal = goal.casefold()
    for item in controls:
        name = item["name"]
        if not name or len(name) > 180 or item["state"].get("editable") == "true":
            continue
        if area := item.get("area"):
            by_name.setdefault((item["role"], name), []).append(area)
        key = "".join(c for c in name.casefold() if c.isalnum())
        if not key:
            continue
        if len(key) < 10:
            if name.casefold() not in goal:
                continue
            fragments = {key}
        else:
            fragments = {key[i : i + 10] for i in range(len(key) - 9)}
        for fragment in fragments:
            bucket = buckets.setdefault((item["role"], item.get("area", ""), fragment), [])
            bucket.append(name)
    groups = {tuple(names) for names in buckets.values() if 2 <= len(names) <= 6}
    # Same caption, different parents or row subtitles. Include their exact
    # distinguishing metadata even when the query is short or unspecified.
    for (_, name), areas in by_name.items():
        if 2 <= len(areas) <= 6 and len(set(areas)) > 1:
            groups.add(tuple(f"{name} · {a}" for a in areas))
    result = []
    used = set()
    for names in sorted(groups, key=lambda g: (-len(g), g)):
        if not used.isdisjoint(names):
            continue
        result.append(list(names))
        used.update(names)
        if len(result) == 3:
            break
    return result
