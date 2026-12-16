"""Pure formatting for model review. No tool dispatch, policy checks or I/O."""

from __future__ import annotations

import json
import re
from typing import Any

from shiritaibot.core.logs import brief
from shiritaibot.core.text import redact_secrets
from shiritaibot.i18n import t

# Mask structured fields before shortening their values. Free text may also contain
# copied headers, query strings or quoted assignments.
_FIELD = r"(?:api[_-]?key|private[_-]?key|cookie|authorization|token|secret|password|passwd|passphrase|credentials?)"
_SENSITIVE = re.compile(_FIELD + r"$", re.I)
_HEADER = re.compile(
    r"""(?i)(\b(?:cookie|authorization)[ \t]*:[ \t]*)[^'"\r\n,，。；！？;&|]+"""  # i18n: ok
    r"""(?:;[ \t]*[\w.-]+=[^'"\r\n,，。；！？;&|]*)*"""  # i18n: ok
)
_ASSIGNMENT = re.compile(
    rf"""(?i)((?:{_FIELD}|[?&](?:key|sig|signature))["']?[ \t]*[=:][ \t]*)"""
    r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s'"\x60,，。；！？;&|]+)"""  # i18n: ok
)


def scrub(value: Any, secrets: tuple[str, ...] = ()) -> Any:
    """Return a redacted copy. Execution and call fingerprints use the original."""
    marker = t("markers.redacted")
    if isinstance(value, dict):
        return {
            key: marker if _SENSITIVE.search(key) else scrub(item, secrets)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [scrub(item, secrets) for item in value]
    if not isinstance(value, str):
        return value
    # Tool results commonly arrive as serialized JSON. Mask whole fields before
    # rendering them, so escaped strings and nested credential objects stay intact.
    if value.lstrip().startswith(("{", "[")) and _ASSIGNMENT.search(value):
        try:
            decoded = json.loads(value)
        except ValueError:
            pass
        else:
            return json.dumps(scrub(decoded, secrets), ensure_ascii=False, separators=(",", ":"))
    text = _HEADER.sub(lambda m: m[1] + marker, value)
    text = _ASSIGNMENT.sub(lambda m: m[1] + marker, text)
    return redact_secrets(text, secrets)


def review_message(message: dict, secrets: tuple[str, ...] = ()) -> dict:
    """Only send dialogue and bounded tool evidence, never provider metadata."""
    content = scrub(message.get("_original_content", message.get("content")) or "", secrets)
    synthetic = any(
        message.get(k) for k in ("_runtime_note", "_work_summary", "_goal_continuation")
    )
    role = "context" if synthetic else message["role"]
    # Referenced tool results have already been bounded by the Agent's own window.
    preserve = (role == "user" and message["_current_turn"]) or (
        role == "tool" and message.get("_referenced")
    )
    item = {
        "role": role,
        "current_turn": message["_current_turn"],
        "content": content if preserve else brief(str(content), 1200),
    }
    if speaker := message.get("_speaker"):
        item["speaker"] = scrub(speaker, secrets)
    if name := message.get("_tool_name"):
        item["name"] = name
    if call_id := message.get("tool_call_id"):
        item["tool_call_id"] = call_id
    if calls := message.get("tool_calls"):
        item["tool_calls"] = []
        for call in calls:
            function = call.get("function") or {}
            args = function.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            item["tool_calls"].append(
                {
                    "id": call.get("id"),
                    "name": function.get("name"),
                    "arguments": brief(scrub(args, secrets), 240),
                }
            )
    return item
