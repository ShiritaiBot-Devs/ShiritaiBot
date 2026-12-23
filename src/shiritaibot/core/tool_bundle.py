"""Model-facing tool bundle and invocation contract shared by runtimes."""

import json
from dataclasses import dataclass

from shiritaibot.core import PublicError, canonical

META_NAMES = {"tool_search", "tool_call"}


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
