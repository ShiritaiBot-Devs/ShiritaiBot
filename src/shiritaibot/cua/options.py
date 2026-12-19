"""Build bounded, single-use action choices from visible controls and pixels."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from shiritaibot.core.text import redact_secrets

from .plan import APPEARANCE, POINTER, Halt, Plan

RISK = re.compile(
    r"send|submit|publish|confirm|pay|buy|\border\b|cart|delete|remove|discard|erase|upload|download|"
    r"checkout|unsubscribe|sign.?out|logout|authorize|accept|allow|save|reset|transfer|cancel|install|execute|approve|"
    r"发送|提交|发布|确认|支付|付款|购买|下单|删除|清除|移除|上传|下载|退订|注销|退出|授权|同意|保存|重置|转账|取消|安装|执行|批准",  # i18n: ok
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


def candidates(plan: Plan, state: dict, back: bool) -> dict[str, Option]:
    options: dict[str, Option] = {}
    seen: dict[str, list[str]] = {}

    def add(key, action, label, index, value=""):
        confirm = plan.target.url != APPEARANCE and bool(RISK.search(label))
        options[key] = Option(action, label, index, value, confirm=confirm)
        seen.setdefault(action + ":" + label.casefold(), []).append(key)

    for index, item in enumerate(state["controls"]):
        if plan.target.window:
            if item["disabled"]:
                continue
            description = " · ".join(
                filter(None, [item["role"], item["name"], " ".join(item["state"])])
            )
            for action in plan.allow.actions:
                if action in POINTER and action != "drag" and len(options) < 180:
                    add(f"{action}{index + 1}", action, description, index)
            continue
        action = item["kind"]
        if item["disabled"] or action not in plan.allow.actions:
            continue
        if plan.target.url == APPEARANCE and not item.get("theme"):
            continue
        if item["role"] == "canvas" and plan.strategy == "dom":
            continue
        desc = " · ".join(
            filter(
                None,
                [
                    item["role"],
                    item["name"],
                    item["area"],
                    item["path"],
                    " ".join(f"{key}={value}" for key, value in item["state"].items()),
                    item.get("theme", ""),
                ],
            )
        )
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
        if plan.allow.fill:
            options["type"] = Option("fill", "type the authorized literal into the focused field")
        for i, key in enumerate(plan.allow.hotkeys):
            options[f"k{i + 1}"] = Option(
                "hotkey", key, value=key, confirm=key in {"ctrl+s", "enter"}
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


def evidence(plan: Plan, state: dict, quote="") -> str:
    if plan.verify.check == "window":
        return state["title"]
    if plan.verify.check == "observe":
        return redact_secrets(state["text"][:2800] or state["title"])
    if plan.verify.check == "quote":
        return redact_secrets(quote) if quote and quote in state.get("passages", []) else ""
    if plan.verify.check == "path":
        return state["path"] if state["path"] == plan.verify.expected else ""
    if plan.verify.check == "text":
        text = state["text"]
        pos = text.find(plan.verify.expected)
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
            return f"{item['area']} · {item['name']} · {key}={item['state'][key]}"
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
