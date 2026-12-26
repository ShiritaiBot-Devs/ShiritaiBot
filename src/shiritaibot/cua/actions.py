"""One proposal for one observation. The model never gets a callable OS handle."""

from __future__ import annotations

import json
import math

from jsonschema import Draft202012Validator

from shiritaibot.core import Reply

from .options import Option, locate
from .plan import HEIGHT, WIDTH, Halt, Plan
from .stream import box

CLICK = {"click": ("left", 1), "double_click": ("left", 2), "right_click": ("right", 1)}


def fields(**properties: dict) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def proposal(plan: Plan, choices: dict[str, str]) -> dict:
    """A restricted subset of DeskDive's desktop_act plus a closed Choice alternative."""
    axis = {"type": "number", "minimum": 0, "maximum": 1}
    target = fields(point=fields(x=axis, y=axis))
    variants = {"choice": {"type": "string", "enum": list(choices)}}
    allowed = plan.allow.actions
    clicks = [CLICK[name] for name in allowed if name in CLICK]
    if clicks:
        variants["click"] = fields(
            target=target,
            button={"type": "string", "enum": sorted({button for button, _ in clicks})},
            count={"type": "integer", "enum": sorted({count for _, count in clicks})},
        )
    if "drag" in allowed:
        variants["drag"] = fields(**{"from": target, "to": target})
    if "fill" in allowed and plan.target.url:
        variants["fill"] = fields(target=target)
    action = {
        "type": "object",
        "properties": variants,
        "minProperties": 1,
        "maxProperties": 1,
        "additionalProperties": False,
    }
    return {
        "type": "function",
        "function": {
            "name": "desktop_act",
            "description": (
                "Propose exactly one action on this image. Use choice for a listed ID. "
                "Coordinates are fractions in [0,1] from the image's top left. "
                "Only use visible targets. Never supply text or keys."
            ),
            "parameters": fields(action=action),
        },
    }


def unique(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise Halt("invalid")
    return obj


def resolve(
    reply: Reply,
    tool: dict,
    state: dict,
    options: dict[str, Option],
    plan: Plan,
    *,
    region: str = "full",
) -> Option:
    """Validate the whole response before looking up a control in the current observation."""
    try:
        if reply.calls:
            if len(reply.calls) != 1:
                raise Halt("invalid")
            call = reply.calls[0]["function"]
            if call["name"] != tool["function"]["name"]:
                raise Halt("invalid")
            raw = call["arguments"]
        else:
            # Some providers emit function arguments as JSON in the text channel.
            raw = reply.text
        args = json.loads(raw, object_pairs_hook=unique) if isinstance(raw, str) else raw
        if not Draft202012Validator(tool["function"]["parameters"]).is_valid(args):
            raise Halt("invalid")
        action, value = next(iter(args["action"].items()))
        if action == "choice":
            return options[value]

        def point(target: dict) -> tuple[int, int]:
            x, y = target["point"]["x"], target["point"]["y"]
            if not math.isfinite(x) or not math.isfinite(y):
                raise Halt("invalid")
            left, top, right, bottom = box(region, state.get("size", (WIDTH, HEIGHT)))
            return (
                min(right - 1, left + int(x * (right - left))),
                min(bottom - 1, top + int(y * (bottom - top))),
            )

        if action == "drag":
            return locate(action, point(value["from"]), state, options, plan, point(value["to"]))
        if action == "click":
            spec = value["button"], value["count"]
            action = next((name for name in plan.allow.actions if CLICK.get(name) == spec), "")
        return locate(action, point(value["target"]), state, options, plan)
    except (TypeError, KeyError, ValueError, OverflowError, RecursionError) as exc:
        raise Halt("invalid") from exc
