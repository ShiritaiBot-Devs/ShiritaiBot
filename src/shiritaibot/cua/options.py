"""Build bounded, single-use action choices from visible controls and pixels."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace

from shiritaibot.core.text import redact_secrets

from .plan import APPEARANCE, DIRECTIONS, POINTER, Halt, Plan

RISK = re.compile(
    r"send|submit|publish|confirm|pay|buy|\border\b|cart|delete|remove|discard|erase|upload|download|"
    r"checkout|unsubscribe|sign.?out|logout|authorize|accept|allow|save|reset|transfer|cancel|install|execute|approve|"
    r"forward|share|invite|reply|dispatch|"
    r"发送|转发|分享|邀请|回复|提交|发布|确认|支付|付款|购买|下单|删除|清除|移除|上传|下载|退订|注销|退出|授权|同意|保存|重置|转账|取消|安装|执行|批准",  # i18n: ok
    re.I,
)


@dataclass(frozen=True)
class Option:
    action: str
    label: str
    index: int = -1
    value: str = ""
    confirm: bool = False
    ambiguous: bool = False
    point: tuple[int, int] | None = None
    end: tuple[int, int] | None = None

    def payload(self, plan: Plan) -> dict:
        return {
            "action": self.action,
            "index": self.index,
            "value": plan.allow.fill if self.action == "fill" else self.value,
            "point": self.point,
            "end": self.end,
        }


def editable_focus(controls: list[dict]) -> dict | None:
    focused = [item for item in controls if item["state"].get("focused") == "true"]
    if (
        len(focused) == 1
        and not focused[0]["disabled"]
        and focused[0]["state"].get("editable") == "true"
        and focused[0]["state"].get("value_unavailable") != "true"
    ):
        return focused[0]
    return None


def describe(item: dict, *, states=True) -> str:
    # Do not let a transient focus/hover flag distinguish two identical targets.
    parts = [
        item["role"],
        item["name"],
        item.get("area", ""),
        item.get("path", ""),
        item.get("theme", ""),
    ]
    if states:
        parts.append(" ".join(f"{k}={v}" for k, v in item["state"].items()))
        if item["disabled"]:
            parts.append("disabled")
    return " · ".join(dict.fromkeys(p for p in parts if p))


def inventory(plan: Plan, state: dict, *, filter_labels=True) -> tuple[str, bool]:
    """Give the caller a literal control field separate from descriptive metadata."""
    lines = []
    remaining = 3600
    controls = state["controls"]
    if state.get("desktop") or state.get("reader") == "atspi":
        # Pinned chrome can exhaust the budget before web content or menus.
        query = plan.goal.casefold()
        controls = sorted(
            controls,
            key=lambda c: (
                c["role"] not in {"menu-item", "MenuItem", "AXMenuItem"},
                not (len(c["name"]) >= 2 and c["name"].casefold() in query),
                not (
                    c["role"] == "menu-item"
                    or c["state"].get("focused") == "true"
                    or c.get("label_source") == "native_text"
                    or c.get("sender_hint")
                    or c["state"].get("editable") == "true"
                    or c["name"] == state.get("conversation_title")
                ),
            ),
        )
    for item in controls:
        if item["role"] == "canvas" or (
            filter_labels and plan.verify.area.casefold() not in item.get("area", "").casefold()
        ):
            continue
        label = describe(item)
        if filter_labels and plan.verify.expected.casefold() not in label.casefold():
            continue
        line = json.dumps(
            {
                "control": item["name"],
                "role": item["role"],
                **(
                    {"empty": not bool(item["value"])}
                    if item["state"].get("editable") == "true"
                    and item["state"].get("value_unavailable") != "true"
                    and "value" in item
                    else {}
                ),
                **{
                    k: item[k]
                    for k in ("area", "state", "disabled", "path", "theme", "sender_hint", "header")
                    if item.get(k)
                },
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        remaining -= len(line) + 1
        if remaining < 0:
            return "\n".join(lines), True
        lines.append(line)
    return "\n".join(lines), False


def control_name(state: dict, requested: str) -> str:
    """Accept the exact old display label only if the current tree reproduces it."""
    if not requested or " · " not in requested or state.get("reader") == "ocr":
        return requested
    names = {
        item["name"]
        for item in state["controls"]
        if item["name"]
        and requested
        in (
            item["name"],
            describe(item),
            describe({**item, "state": {k: v for k, v in item["state"].items() if k != "focused"}}),
            describe(item, states=False),
            f"{item['role']} · {item['name']}",
        )
    }
    if len(names) > 1:
        raise Halt("ambiguous")
    return next(iter(names), requested)


def candidates(plan: Plan, state: dict, back: bool) -> dict[str, Option]:
    options: dict[str, Option] = {}
    seen: dict[str, list[str]] = {}

    def add(key, action, label, index, value=""):
        item = state["controls"][index]
        confirm = plan.target.url != APPEARANCE and bool(
            RISK.search(label)
            or item.get("label_source") == "descendant"
            or (item.get("label_source") == "native_text" and action != "right_click")
            or (state.get("reader") == "ocr" and action in POINTER)
        )
        options[key] = Option(action, label, index, value, confirm=confirm)
        target = describe(item, states=False)
        if action == "select":
            target += " → " + label.rsplit(" → ", 1)[-1]
        seen.setdefault(action + ":" + target.casefold(), []).append(key)

    for index, item in enumerate(state["controls"]):
        if plan.target.window:
            if item["disabled"]:
                continue
            description = describe(item)
            for action in plan.allow.actions:
                if action in POINTER and action != "drag":
                    add(f"{action}{index + 1}", action, description, index)
            continue
        action = item["kind"]
        if item["disabled"] or action not in plan.allow.actions:
            continue
        if plan.target.url == APPEARANCE and not item.get("theme"):
            continue
        if item["role"] == "canvas" and plan.strategy in {"native", "dom"}:
            continue
        desc = describe(item)
        if action == "select":
            for entry in item["items"]:
                key = f"s{index + 1}x{entry['index'] + 1}"
                add(key, action, f"{desc} → {entry['name']}", index, str(entry["index"]))
        else:
            add(f"t{index + 1}", action, desc, index)
    for group in seen.values():
        if len(group) > 1:
            for key in group:
                options[key] = replace(options[key], ambiguous=True)
    if plan.target.window:
        focus = editable_focus(state["controls"])
        if plan.allow.fill and (
            (focus and not focus.get("value"))
            or (state.get("reader") == "ocr" and state.get("input_ready"))
        ):
            field = describe(focus) if focus else "focused field"
            options["type"] = Option("fill", f"type the authorized literal into {field}")
    if plan.target.window or state.get("pageKeys"):
        for i, key in enumerate(plan.allow.hotkeys):
            options[key if key in DIRECTIONS else f"k{i + 1}"] = Option(
                "hotkey", key, value=key, confirm=key in {"ctrl+s", "enter", "space"}
            )
    if "scroll" in plan.allow.actions:
        for i, scroll in enumerate(state["scroll"]):
            for direction in ("up", "down"):
                if scroll[direction]:
                    options[f"{direction}{i}"] = Option(
                        "scroll",
                        f"{direction} · {scroll['area']}",
                        i,
                        direction,
                    )
    if "back" in plan.allow.actions and back:
        options["back"] = Option("back", "")
    if "wait" in plan.allow.actions:
        options["wait"] = Option("wait", "wait for content")
    if plan.verify.check == "quote":
        room = 3600
        for index, passage in enumerate(state.get("passages", [])):
            if not plan.verify.expected or plan.verify.expected.casefold() in passage.casefold():
                if len(passage) > room:
                    break
                options[f"q{index + 1}"] = Option("quote", passage, index)
                room -= len(passage)
    options.update(
        none=Option("none", "no suitable target"),
        handoff=Option("handoff", "request clarification"),
        done=Option("done", "goal already met"),
    )
    return options


def named_choice(plan: Plan, state: dict, options: dict[str, Option]) -> Option:
    """Resolve one unambiguous native label. The normal approval and hit gates still apply."""
    if state["overflow"]:
        raise Halt("overflow")
    # The caller may explicitly restrict the lookup to a region. The filtered
    # options keep their original indices, including the focused editor.
    scoped = {
        option.index
        for option in options.values()
        if option.action in {"click", "right_click", "fill"}
    }
    focus = editable_focus(state["controls"]) if "type" in options else None
    name = control_name(state, plan.allow.control)
    matches = [
        (i, item)
        for i, item in enumerate(state["controls"])
        if item["name"] == name
        and not item["disabled"]
        and (plan.region == "full" or i in scoped or item is focus)
        and (not plan.allow.area or plan.allow.area == item.get("area", ""))
    ]
    if plan.allow.fill and plan.target.window and len(matches) > 1:
        # A pane title and its editor can have the same accessible name.
        # Filter by capability before checking uniqueness. Focus, emptiness
        # and readable values must never break a tie between two editors.
        editors = [pair for pair in matches if pair[1]["state"].get("editable") == "true"]
        if editors:
            matches = editors
    if len(matches) != 1:
        raise Halt("ambiguous" if matches else "none")
    index, item = matches[0]
    action = "right_click" if plan.allow.actions == ["right_click"] else "click"
    if plan.allow.fill:
        if plan.target.window:
            if (
                item["state"].get("editable") != "true"
                or item["state"].get("value_unavailable") == "true"
                or item.get("value")
            ):
                raise Halt("editable")
            if editable_focus(state["controls"]) is item and "type" in options:
                return options["type"]
        else:
            action = "fill"
    for opt in options.values():
        if opt.index == index and opt.action == action:
            return opt
    raise Halt("none")


def content(state: dict) -> dict[str, None]:
    """Ignore transient states on buttons. Editor focus can be a useful result."""
    lines = state.get("context", state["text"]).splitlines()
    if state.get("reader") == "ocr":
        return dict.fromkeys(line for line in lines if line)
    for item in state["controls"]:
        flags = {
            k: v
            for k, v in item["state"].items()
            if k != "focused" or (item["state"].get("editable") == "true" and v == "true")
        }
        lines.append(describe({**item, "state": flags}))
    return dict.fromkeys(line for line in lines if line)


def ocr_label(text: str) -> str:
    # Recognizers insert spaces between Chinese characters. Do not relax
    # identity guards, native strings, word boundaries or line boundaries.
    return re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", text)


def matches_anchor(plan: Plan, state: dict) -> bool:
    """A title or independent label may bind an action. Never trust an editor echo."""
    anchor = plan.allow.require_text
    if not anchor:
        return True
    if not plan.allow.ordered_arrows and anchor == state["title"]:
        return True
    if state.get("reader") == "ocr":
        # A flattened OCR transcript cannot distinguish a search result from a title.
        return False
    return anchor in state.get("context", state["text"]).splitlines()


def evidence(plan: Plan, state: dict, quote="") -> str:
    if plan.verify.check == "window":
        return (
            state["title"]
            if not plan.verify.expected or state["title"] == plan.verify.expected
            else ""
        )
    if plan.verify.check == "controls":
        return inventory(plan, state)[0]
    if plan.verify.check == "observe":
        return redact_secrets(state["text"][:2800] or inventory(plan, state)[0])
    if plan.verify.check == "quote":
        return redact_secrets(quote) if quote and quote in state.get("passages", []) else ""
    if plan.verify.check == "path":
        return state["path"] if state["path"] == plan.verify.expected else ""
    if plan.verify.check == "field":
        field = editable_focus(state["controls"])
        if (
            field
            and (not plan.allow.control or field["name"] == control_name(state, plan.allow.control))
            and (not plan.allow.area or field.get("area") == plan.allow.area)
            and field.get("value") == plan.verify.expected
            and plan.verify.area in field.get("area", "")
        ):
            return describe(field) + " · " + plan.verify.expected
        return ""
    if plan.verify.check == "control":
        expected = control_name(state, plan.verify.expected)
        matches = [
            item
            for item in state["controls"]
            if not item["disabled"]
            and item["name"] == expected
            and plan.verify.area in item.get("area", "")
            and item["role"] != "canvas"
        ]
        return describe(matches[0]) if len(matches) == 1 else ""
    if plan.verify.check == "text":
        text = state["text"]
        expected = plan.verify.expected
        if set(plan.allow.actions) - {"wait"}:
            # A caption, editable query or prefix of a different result cannot
            # prove the outcome of an action. Use field for an editor's value.
            text = state.get("context", text)
            if state.get("reader") == "ocr":
                text, expected = ocr_label(text), ocr_label(expected)
            return expected if expected in text.splitlines() else ""
        if state.get("reader") == "ocr":
            text, expected = ocr_label(text), ocr_label(expected)
        pos = text.find(expected)
        return (
            redact_secrets(text[max(0, pos - 70) : pos + len(plan.verify.expected) + 110])
            if pos >= 0
            else ""
        )
    matches = [
        item
        for item in state["controls"]
        if (
            item.get("theme")
            if plan.target.url == APPEARANCE
            else item["state"].get("choice")
            if item.get("kind") == "select"
            else item["name"]
        )
        == plan.verify.expected
        and (
            not plan.verify.area
            or plan.verify.area in item["area"]
            or (item.get("kind") == "select" and plan.verify.area in item["name"])
        )
    ]
    if len(matches) != 1:
        return ""
    if plan.target.url == APPEARANCE and state["saved"] != plan.verify.expected:
        return ""
    item = matches[0]
    if item.get("kind") == "select":
        return f"{item['name']} · {item['state']['choice']}"
    for key in ("pressed", "selected", "checked", "current"):
        if item["state"].get(key) in {"true", "page", "step"}:
            return describe(item)
    return ""


def locate(
    action: str,
    point: tuple[int, int],
    state: dict,
    options: dict[str, Option],
    plan: Plan,
    end: tuple[int, int] | None = None,
) -> Option:
    """A browser point must resolve to one live control. Unknown desktop points need approval."""
    if action not in plan.allow.actions or (action == "drag") != bool(end):
        raise Halt("invalid")
    x, y = point
    if plan.target.window:
        width, height = state["size"]
        if action not in POINTER or any(
            not (0 <= a < width and 0 <= b < height) for a, b in (point, end or point)
        ):
            raise Halt("invalid")
    matches = []
    for opt in options.values():
        if opt.action != action or opt.index < 0:
            continue
        item = state["controls"][opt.index]
        left, top, w, h = item["bounds"]
        if left <= x < left + w and top <= y < top + h:
            matches.append(
                replace(
                    opt,
                    confirm=opt.confirm or item["role"] == "canvas" or opt.ambiguous,
                    ambiguous=False,
                    point=point,
                )
            )
    if len(matches) == 1:
        return matches[0]
    if plan.target.window and not matches:
        return Option(action, state["title"], point=point, end=end, confirm=True)
    raise Halt("uncertain")
