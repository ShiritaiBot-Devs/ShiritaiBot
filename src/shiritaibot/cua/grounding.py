"""Exact, source-aware label resolution. Hints do not become native controls."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .options import RISK, Option, control_name, describe, ocr_label
from .plan import MAX_CONTROLS, Halt
from .stream import REGIONS, box, contains, visible

# Only exact navigation labels. Other label clicks and arbitrary points
# undergo a separate assessment under the caller's action policy.
NAVIGATION = re.compile(
    r"(?:[Q🔍🔎]\s+)?(?:search|find|搜索|查找)|contacts|messages|联系人|消息",  # i18n: ok
    re.IGNORECASE,
)


def coverage(tree: dict, size: tuple[int, int], region: str) -> dict:
    """Describe what the native reader exported, without adding text or pixel targets."""
    rect = box(region, size)
    controls = [c for c in tree["controls"] if visible(c, rect)]
    widgets = [c for c in controls if c["role"] != "canvas"]
    named = [c for c in widgets if c["name"]]
    unnamed = len(widgets) - len(named) + sum(visible(c, rect) for c in tree.get("unlabeled", ()))
    counts = {
        "region": region,
        "named": len(named),
        "disabled_named": sum(bool(c["disabled"]) for c in named),
        "derived_names": sum(c.get("label_source") == "descendant" for c in named),
        "unnamed": unnamed,
        "canvas": len(controls) - len(widgets),
        "incomplete": bool(tree["overflow"] or len(tree["controls"]) > MAX_CONTROLS),
    }
    if region == "full" and named:
        counts["named_by_region"] = {
            key: sum(visible(c, box(key, size)) for c in named) for key in REGIONS
        }
    return counts


@dataclass(frozen=True)
class Match:
    source: str
    label: str
    point: tuple[int, int] | None = None
    line: int = -1

    def propose(self, *, navigation=False) -> Option:
        if not self.point:
            raise Halt("none")
        simple = (
            navigation
            and self.source in {"ocr_label", "native_label"}
            and NAVIGATION.fullmatch(self.label)
            and not RISK.search(self.label)
        )
        return Option(
            "click", f"{self.source} · {self.label}", point=self.point, confirm=not simple
        )


def unique(matches: list[Match]) -> Match | None:
    if len(matches) > 1:
        raise Halt("ambiguous")
    return matches[0] if matches else None


def widget(state: dict, name: str, area: str, rect) -> Match | None:
    if state["overflow"]:
        raise Halt("overflow")
    if state.get("reader") == "ocr":
        return None
    name = control_name(state, name)
    return unique(
        [
            Match(c.get("label_source", "control"), describe(c))
            for c in state["controls"]
            if c["name"] == name
            and c["role"] != "canvas"
            and (not area or c.get("area", "") == area)
            and visible(c, rect)
        ]
    )


def static_label(tree: dict, name: str, rect) -> Match | None:
    inside = set(tree.get("widget_text", ())) | set(tree.get("covered", ()))
    return unique(
        [
            Match("native_label", name, (x, y), i)
            for i, (x, y) in enumerate(tree.get("centers", []))
            if i not in inside and tree["text"][i] == name and (not rect or contains(rect, (x, y)))
        ]
    )


def pixel_label(lines, name, size, frame_size, rect) -> Match | None:
    matches = []
    for label, (x, y, w, h) in lines:
        if ocr_label(name) != label:
            continue
        point = ((x + w // 2) * size[0] // frame_size[0], (y + h // 2) * size[1] // frame_size[1])
        if not rect or contains(rect, point):
            matches.append(Match("ocr_label", name, point))
    return unique(matches)


def check_overlap(tree: dict, point: tuple[int, int]):
    # Text rendered over a disabled field or a differently named accessible
    # button cannot create a second route to click through that widget.
    def overlaps(item):
        x, y, w, h = item["bounds"]
        return x <= point[0] < x + w and y <= point[1] < y + h

    if any(overlaps(c) for c in tree.get("controls", [])):
        raise Halt("occluded")
    # A single unnamed button may have a painted caption. Its native hit
    # test must agree on dispatch, and a sibling must never share that point.
    covered = [i for i, c in enumerate(tree.get("unlabeled", [])) if overlaps(c)]
    if len(covered) > 1:
        raise Halt("ambiguous")
    if covered:
        target = tree["unlabeled"][covered[0]]
        if (
            target.get("disabled")
            or target.get("state")
            or tree.get("unlabeled_hit", covered) != covered
        ):
            raise Halt("occluded")
