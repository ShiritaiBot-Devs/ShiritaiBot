"""A fixed model-facing tool list for a turn, with session-scoped discovery."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass

from jsonschema import Draft202012Validator

from shiritaibot.core import PublicError, Tool, canonical
from shiritaibot.i18n import t
from shiritaibot.tokens import count_text_tokens

META_NAMES = {"tool_search", "tool_call"}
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


def object_args(value) -> dict:
    try:
        value = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        raise PublicError("tools.schemaInvalidShort") from None
    if not isinstance(value, dict):
        raise PublicError("tools.schemaInvalidShort")
    return value


@dataclass(frozen=True)
class ToolBundle:
    specs: list[dict]
    catalog_prompt: str = ""
    deferred_names: frozenset[str] = frozenset()

    @classmethod
    def for_turn(cls, registry, ctx, config):
        if not hasattr(registry, "bundle"):  # Older registries expose only specs(ctx).
            return cls(registry.specs(ctx))
        return registry.bundle(
            ctx, enabled=config.deferred_tools, threshold=config.deferred_tools_threshold
        )

    def resolve(self, function, registry, ctx):
        """Unwrap before hooks and auditing, leaving the provider call and ID intact."""
        name = function["name"]
        if name not in META_NAMES:
            return function
        if name == "tool_search":
            if not self.deferred_names:
                raise PublicError("tools.missing")
            return function
        args = object_args(function["arguments"])
        target = args.get("name")
        if not isinstance(target, str) or not target.strip():
            raise PublicError("tools.schemaInvalidShort")
        if target in META_NAMES:
            raise PublicError("tools.deferred.recursion")
        tool = registry.tools.get(target)
        if tool is None:
            raise PublicError("tools.missing")
        if registry.permissions.decision(ctx, tool) == "deny":
            raise PublicError("approvals.policyDenied")
        return {"name": target, "arguments": canonical(object_args(args.get("arguments", {})))}

    async def execute(self, registry, ctx, function, hooks=None, info=None, *, history=None):
        name, args = function["name"], function["arguments"]

        def hook_args():
            try:
                return dict(object_args(args))
            except PublicError:
                return {}

        if hooks is not None and hooks.has("tool_call"):
            await hooks.call("tool_call", info, name, hook_args())
        if name == "tool_search":
            output = await registry.execute(ctx, name, args, deferred_names=self.deferred_names)
        else:
            output = await registry.execute(ctx, name, args, history)
        if hooks is not None and hooks.has("tool_result"):
            await hooks.call("tool_result", info, name, hook_args(), output)
        return output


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
