import json
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit

from shiritaibot.auth.access import Services
from shiritaibot.core import ActionAssessment, Tool
from shiritaibot.core.logs import brief
from shiritaibot.i18n import t
from shiritaibot.tools import schema
from shiritaibot.watch import WatchStageError, sandbox
from shiritaibot.watch.models import WatchItem
from shiritaibot.watch.probes import command_description
from shiritaibot.watch.query import query_watch

SHORT_CMD_LIMIT = 140


def decode_watch_objects(args, schema):
    """Accept JSON-encoded objects only in declared Watch object fields."""
    decoded = dict(args)
    for field, rule in schema.get("properties", {}).items():
        if not any(s.get("type") == "object" for s in [rule, *rule.get("anyOf", [])]):
            continue
        value = args.get(field)
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                continue
        if isinstance(value, dict):
            decoded[field] = decode_watch_objects(value, rule) if "properties" in rule else value
    return decoded


def watch_tools(app, services=None):
    definition = WatchItem.model_json_schema()
    definitions = definition.pop("$defs")

    def inline(node: Any) -> Any:
        if isinstance(node, list):
            return [inline(value) for value in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            target = definitions[node["$ref"].removeprefix("#/$defs/")]
            node = {**target, **{k: v for k, v in node.items() if k != "$ref"}}
        return {k: inline(v) for k, v in node.items()}

    definition = inline(definition)
    key = {"type": "string", "minLength": 1}
    selector = {**key, "pattern": r"\S", "maxLength": 200}
    query_schema = {
        **schema({"id": selector, "title": selector}),
        "oneOf": [{"required": ["id"]}, {"required": ["title"]}],
    }
    sample = {
        **definition,
        "required": [],
        "oneOf": [
            {"required": definition["required"], "not": {"required": ["id"]}},
            {
                "required": ["id", "use_last_observation"],
                "properties": {"use_last_observation": {"const": True}},
                "not": {
                    "anyOf": [{"required": [k]} for k in definition["properties"] if k != "script"]
                },
            },
        ],
        "properties": {
            **definition["properties"],
            "id": key,
            "use_last_observation": {"type": "boolean"},
            "state": {"type": "object"},
            "data": {"type": "object"},
            "mode": {"enum": ["live", "replay"]},
            "default_triggered": {
                "type": "boolean",
                "description": "Replay only. Native match flag from a probe observation, used when no script is set.",
            },
        },
    }
    changes = {**definition, "required": []}
    update_schema = schema(
        {"id": key, "changes": changes, "status": {"enum": ["active", "paused"]}}, ["id"]
    )

    def assess_probe(probe, args) -> ActionAssessment:
        """将 watch 探针参数转换为统一的 ActionAssessment（替代旧的 permission_target）。"""
        if not isinstance(probe, dict):
            detail = str(args.get("title") or args.get("id") or "").strip()
            summary = (
                t("approvals.menu.summary.watchItem", detail=brief(detail, 100)) if detail else ""
            )
            return ActionAssessment(action_key="watch:item", summary=summary)
        probe_type = str(probe.get("type") or "").strip()
        raw_params = probe.get("params")
        params = raw_params if isinstance(raw_params, dict) else {}
        if probe_type == "command":
            cmd = command_description(params)
            summary = (
                t("approvals.menu.summary.watch", probe=probe_type, detail=brief(cmd, 100))
                if cmd and "\n" not in cmd and "\r" not in cmd and len(cmd) <= SHORT_CMD_LIMIT
                else ""
            )
            return ActionAssessment(
                risk="dangerous",
                action_key="watch:command",
                summary=summary,
                delegate_tool="shell",
                delegate_args={"command": cmd},
                delegate_checked_by_handler=True,
            )
        if probe_type == "tool":
            tool_name = str(params.get("tool_name") or "").strip()
            target = app.registry.tools.get(tool_name) if tool_name else None
            tool_args = params.get("arguments")
            delegate_args = tool_args if isinstance(tool_args, dict) else {}
            detail = str(args.get("title") or tool_name or "").strip()
            summary = (
                t("approvals.menu.summary.watch", probe=probe_type, detail=brief(detail, 100))
                if detail
                else ""
            )
            return ActionAssessment(
                risk=target.risk if target else None,
                action_key=f"watch:tool:{tool_name}" if tool_name else "watch:tool",
                summary=summary,
                delegate_tool=tool_name or None,
                delegate_args=delegate_args,
                delegate_checked_by_handler=True,
            )
        if probe_type == "http":
            url = str(params.get("url") or "").strip()
            host = urlsplit(url).hostname or ""
            detail = str(args.get("title") or url or "").strip()
            summary = (
                t("approvals.menu.summary.watch", probe=probe_type, detail=brief(detail, 100))
                if detail
                else ""
            )
            return ActionAssessment(
                action_key=f"http:{host}" if host else "watch:http",
                summary=summary,
            )
        detail = str(args.get("title") or params.get("path") or args.get("id") or "").strip()
        summary = (
            t("approvals.menu.summary.watch", probe=probe_type, detail=brief(detail, 100))
            if detail and probe_type
            else t("approvals.menu.summary.watchItem", detail=brief(detail, 100))
            if detail
            else ""
        )
        return ActionAssessment(
            action_key=f"watch:{probe_type}" if probe_type else "watch:item",
            summary=summary,
        )

    def assess_definition(_ctx, args) -> ActionAssessment:
        return assess_probe(args.get("probe"), args)

    def assess_test(ctx, args) -> ActionAssessment:
        if args.get("mode") == "replay" or "data" in args or args.get("use_last_observation"):
            return ActionAssessment(action_key="watch:replay", risk="safe")
        return assess_definition(ctx, args)

    def assess_update(_ctx, args) -> ActionAssessment:
        raw_changes = args.get("changes")
        probe = raw_changes.get("probe") if isinstance(raw_changes, dict) else None
        return assess_probe(probe, args)

    async def probes(ctx, args):
        return app.watch.probes.describe(ctx)

    async def test(ctx, args):
        stored = None
        fields = {k: v for k, v in args.items() if k in WatchItem.model_fields}
        if "id" in args:
            stored = await app.watch.get(args["id"], ctx=ctx)
            fields = {**{k: stored[k] for k in WatchItem.model_fields if k in stored}, **fields}
        item = WatchItem.model_validate(fields)
        try:
            return await app.watch.test(
                item,
                ctx,
                args.get("state"),
                args.get("data"),
                args.get("mode"),
                args.get("default_triggered"),
                stored=stored,
                use_last_observation=args.get("use_last_observation", False),
            )
        except WatchStageError as exc:
            return {"error": str(exc), "error_type": exc.kind}

    async def lint(ctx, args):
        try:
            sandbox.parse(args["script"])
        except sandbox.ScriptError as exc:
            return {"valid": False, "error_type": "script_error", "errors": exc.diagnostics}
        return {"valid": True, "errors": []}

    async def create(ctx, args):
        return await app.watch.create(WatchItem.model_validate(args), ctx)

    async def listing(ctx, args):
        return await app.watch.list(ctx.session, ctx=ctx)

    async def query(ctx, args):
        return await query_watch(app.watch, ctx, args)

    async def update(ctx, args):
        return await app.watch.update(args["id"], args.get("changes", {}), ctx, args.get("status"))

    async def delete(ctx, args):
        return await app.watch.update(args["id"], {}, ctx, "cancelled")

    services = services or Services(app)
    entries = [
        ("probes", probes, schema({}), "safe"),
        ("list", listing, schema({}), "safe"),
        ("query", query, query_schema, "normal"),
        ("lint", lint, schema({"script": {"type": "string"}}, ["script"]), "safe"),
        ("test", test, sample, "normal"),
        ("create", create, definition, "normal"),
        ("update", update, update_schema, "normal"),
        ("delete", delete, schema({"id": key}, ["id"]), "normal"),
    ]
    return [
        Tool(
            f"watch_{name}",
            f"watch.tools.{name}",
            params,
            handler,
            risk,
            tier="deferred",
            category="watch",
            assess={
                "query": assess_definition,
                "test": assess_test,
                "create": assess_definition,
                "update": assess_update,
            }.get(name),
            timeout=None,
            read_only=name == "query",
            service=replace(services.watches, watchable=False) if name == "query" else services.watches,
            normalize=decode_watch_objects,
        )
        for name, handler, params, risk in entries
    ]
