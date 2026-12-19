"""A fixed model-facing tool list for a turn, with session-scoped discovery."""

from __future__ import annotations

import re
from collections import defaultdict

from jsonschema import Draft202012Validator

from shiritaibot.core import PublicError, Tool
from shiritaibot.core.tool_bundle import META_NAMES as META_NAMES
from shiritaibot.core.tool_bundle import ToolBundle as ToolBundle
from shiritaibot.core.tool_bundle import object_args
from shiritaibot.i18n import t
from shiritaibot.tokens import count_text_tokens

SEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string"},
        "category": {"type": "string"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 10},
    },
}
CALL_SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}, "arguments": {"type": "object"}},
    "required": ["name", "arguments"],
}


def meta_specs():
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": t(f"tools.deferred.{name}"),
                "parameters": schema,
            },
        }
        for name, schema in (("tool_search", SEARCH_SCHEMA), ("tool_call", CALL_SCHEMA))
    ]


def catalog(tools: list[Tool]) -> str:
    groups = defaultdict(list)
    for tool in tools:
        groups[tool.category or "other"].append(tool.name)

    def render(lines):
        return (
            "\n\n<deferred_tools>\n"
            + t("tools.deferred.catalog")
            + "\n"
            + "\n".join(lines)
            + "\n</deferred_tools>"
        )

    lines = {}
    for category, names in sorted(groups.items()):
        line = f"- {category}: {', '.join(names)}"
        if category.startswith("mcp:") and len(names) > 15 and count_text_tokens(line) > 240:
            line = f"- {category} ({len(names)})"
        lines[category] = line
    if count_text_tokens(render(lines.values())) > 1200:
        for category, names in groups.items():
            if len(names) > 15:
                lines[category] = f"- {category} ({len(names)})"
        # Many small servers can also exhaust the catalog budget. Keyword search
        # still covers all visible tools when even the group names no longer fit.
        if count_text_tokens(render(lines.values())) > 1200:
            return render([t("tools.deferred.searchAll")])
    return render(lines.values())


def search(tools, arguments) -> dict:
    args = object_args(arguments)
    if not Draft202012Validator(SEARCH_SCHEMA).is_valid(args):
        raise PublicError("tools.schemaInvalidShort")
    category = args.get("category", "").casefold().strip()
    terms = set(re.findall(r"[^\s,，]+", args.get("query", "").casefold()))  # i18n: ok
    words = {word for term in terms for word in term.split("_") if word}
    ranked = []
    for tool in tools:
        group = (tool.category or "other").casefold()
        if category and not group.startswith(category):
            continue
        name = tool.name.casefold()
        description = " ".join(
            t(field, locale=lang)
            for field in (tool.brief, tool.description)
            for lang in ("en", "zh-CN")
        ).casefold()
        score = 40 if any(term in name for term in terms) else 0
        score += 25 if any(w in group for w in words) else 0
        score += sum(10 for w in words if w in description or w in name)
        if score or not terms:
            ranked.append((name not in terms, -score, tool.name, tool))
    ranked.sort(key=lambda item: item[:3])
    return {
        "matches": [
            {**tool.spec()["function"], "category": tool.category or "other", "risk": tool.risk}
            for _, _, _, tool in ranked[: args.get("limit", 5)]
        ],
        "total_matches": len(ranked),
        "hint": t("tools.deferred.hint"),
    }
