"""Shared wire contract for proactive turns and their report tool."""

import json
import re

from pydantic import Field

from shiritaibot.core import Model
from shiritaibot.i18n import localize, t

BACKGROUND_SESSION = "background:"
PREPARE_SESSION = BACKGROUND_SESSION + "proactive:"


def is_background_session(session: str) -> bool:
    return session.startswith(BACKGROUND_SESSION)


class LoopResult(Model):
    notify: bool
    message: str = Field(min_length=1, max_length=4000)
    reason: str = Field(min_length=1, max_length=2000)


_LOOP_KEYS = ("notify", "message", "reason")
_DECODER = json.JSONDecoder(strict=False)


def _loop_fields(data) -> dict | None:
    if not isinstance(data, dict) or not isinstance(data.get("notify"), bool):
        return None
    fields = {k: data[k] for k in _LOOP_KEYS if k in data}
    fields.setdefault("reason", t("proactive.notStated"))
    return fields


def _loose_fields(text: str) -> dict | None:
    """Key-anchored extraction for near-JSON with unescaped quotes inside strings."""
    notify = re.search(r'"notify"\s*:\s*(true|false)', text)
    if not notify:
        return None
    fields: dict = {"notify": notify.group(1) == "true"}
    keys = "|".join(re.escape(k) for k in (*_LOOP_KEYS, "additionalProperties"))
    for key in ("message", "reason"):
        match = re.search(
            rf'"{key}"\s*:\s*"(.*?)"\s*(?=,\s*"(?:{keys})"\s*:|}}\s*(?:```)?\s*$)', text, re.S
        )
        if match:
            raw = match.group(1)
            try:
                fields[key] = _DECODER.decode(f'"{raw}"')
            except ValueError:
                fields[key] = raw.replace("\\n", "\n").replace('\\"', '"')
    fields.setdefault("reason", t("proactive.notStated"))
    return fields


def parse_loop_result(text: str) -> LoopResult:
    """Parse the Loop's final reply, tolerating prose, raw newlines and stray keys."""
    for start in reversed([m.start() for m in re.finditer(r"\{", text)]):
        try:
            data, _ = _DECODER.raw_decode(text, start)
        except ValueError:
            continue
        if (fields := _loop_fields(data)) is not None:
            return LoopResult.model_validate(fields)
    if (fields := _loose_fields(text)) is not None:
        return LoopResult.model_validate(fields)
    raise ValueError("no LoopResult JSON found")


def first_object(text: str) -> dict:
    """First JSON object in a reply, tolerating code fences and surrounding prose."""
    for match in re.finditer(r"\{", text):
        try:
            data, _ = _DECODER.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    raise ValueError("no JSON object found")


REPORT_TOOL = "proactive_report"
REPORT_SPEC = {
    "type": "function",
    "function": {
        "name": REPORT_TOOL,
        "description": "proactive.report.description",
        "parameters": {
            "type": "object",
            "properties": {
                "notify": {"type": "boolean", "description": "proactive.report.notify"},
                "message": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 4000,
                    "description": "proactive.report.message",
                },
                "reason": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 2000,
                    "description": "proactive.report.reason",
                },
            },
            "required": ["notify", "message", "reason"],
            "additionalProperties": False,
        },
    },
}

# Catalog keys, translated when read.


def report_spec() -> dict:
    """REPORT_SPEC for the model, with its descriptions in the active language."""
    return localize(REPORT_SPEC)
