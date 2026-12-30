"""Agent tools over long-term memory (docs/MEMORY.md §5)."""

from __future__ import annotations

from shiritaibot.auth.access import Services
from shiritaibot.core import PublicError, Tool
from shiritaibot.tools import TEXT, schema

SHORT = {"type": "string", "minLength": 1, "maxLength": 200}
NAMES = {"type": "array", "items": SHORT, "maxItems": 20}
PARTICIPANTS = {
    **NAMES,
    "description": "memory.tools.param.participants",
}
DATE = {
    "type": "string",
    "maxLength": 40,
    "description": "memory.tools.param.time",
}


def memory_tools(app, services=None) -> list[Tool]:
    services = services or Services(app)
    max_results = app.config.value.limits.memory_search_results

    async def search(ctx, args):
        return await app.memory_for(ctx.memory_profile).search(
            query=args.get("query", ""),
            entity=args.get("entity", ""),
            kind=args.get("kind", ""),
            view=args.get("view", ""),
            offset=args.get("offset", 0),
            since=args.get("since", ""),
            until=args.get("until", ""),
            include_history=args.get("include_history", False),
            limit=args.get("limit", min(10, max_results)),
        )

    async def get(ctx, args):
        return await app.memory_for(ctx.memory_profile).get(args["id"])

    async def save(ctx, args):
        memory = app.memory_for(ctx.memory_profile)
        kind = args["kind"]
        if kind == "entity":
            if not args.get("name") and not args.get("entity"):
                raise PublicError("memory.tools.entityName")
            return await memory.save_entity(
                ctx,
                args.get("name", ""),
                args.get("entity_kind", ""),
                args.get("aliases"),
                args.get("summary"),
                args.get("entity", ""),
                args.get("merge"),
                remove_aliases=args.get("remove_aliases"),
                replace_aliases=args.get("replace_aliases"),
                unbind_identities=args.get("unbind_identities"),
            )
        if not args.get("content") or not args.get("evidence"):
            raise PublicError("memory.tools.factEvidence")
        if kind == "fact":
            return await memory.save_fact(
                ctx,
                args["content"],
                args["evidence"],
                args.get("subject", ""),
                args.get("valid_from", ""),
                args.get("replaces", ""),
            )
        return await memory.save_event(
            ctx,
            args["content"],
            args["evidence"],
            args.get("time", ""),
            args.get("time_text", ""),
            args.get("phase", "happened"),
            args.get("participants"),
            args.get("replaces", ""),
        )

    async def forget(ctx, args):
        return await app.memory_for(ctx.memory_profile).forget(args["id"], args["reason"])

    async def resolve(ctx, args):
        return await app.memory_for(ctx.memory_profile).resolve_conflict(
            ctx, args["conflict"], args["decision"], args["owner_quote"], args.get("note", "")
        )

    return [
        Tool(
            "memory_search",
            "memory.tools.search",
            schema(
                {
                    "query": {"type": "string", "maxLength": 500},
                    "entity": SHORT,
                    "kind": {"type": "string", "enum": ["entity", "fact", "event", "conflict"]},
                    "view": {"type": "string", "enum": ["noisy_aliases", "candidates"],
                             "description": "memory.tools.param.view"},
                    "offset": {"type": "integer", "minimum": 0, "description": "memory.tools.param.offset"},
                    "since": DATE,
                    "until": DATE,
                    "include_history": {"type": "boolean"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": max_results},
                }
            ),
            search,
            risk="safe",
            chat=True,
            category="memory",
            service=services.memory_read,
        ),
        Tool(
            "memory_get",
            "memory.tools.get",
            schema({"id": {"type": "string", "pattern": "^[efvc][0-9]+$"}}, ["id"]),
            get,
            risk="safe",
            chat=True,
            category="memory",
            service=services.memory_read,
        ),
        Tool(
            "memory_save",
            "memory.tools.save",
            schema(
                {
                    "kind": {"type": "string", "enum": ["entity", "fact", "event"]},
                    "name": SHORT,
                    "entity": SHORT,
                    "entity_kind": {
                        "type": "string",
                        "enum": ["person", "thing"],
                        "description": "memory.tools.param.entityKind",
                    },
                    "aliases": {"type": "array", "items": {"type": "string"}},
                    **{
                        field: {"type": "array", "items": {"type": "string"},
                                "description": f"memory.tools.param.{field}"}
                        for field in ("remove_aliases", "replace_aliases", "unbind_identities")
                    },
                    "summary": {"type": "string", "maxLength": 500},
                    "merge": NAMES,
                    "subject": SHORT,
                    "content": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 1000,
                        "description": "memory.tools.param.factEventRequired",
                    },
                    "valid_from": DATE,
                    "time": DATE,
                    "time_text": {"type": "string", "maxLength": 200},
                    "phase": {"type": "string", "enum": ["happened", "planned", "cancelled"]},
                    "participants": PARTICIPANTS,
                    "evidence": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 2000,
                        "description": "memory.tools.param.factEventRequired",
                    },
                    "replaces": {"type": "string", "pattern": "^[fv][0-9]+$"},
                },
                ["kind"],
            ),
            save,
            risk="normal",
            category="memory",
            service=services.memory_write,
        ),
        Tool(
            "memory_forget",
            "memory.tools.forget",
            schema(
                {"id": {"type": "string", "pattern": "^[efv][0-9]+$"}, "reason": TEXT},
                ["id", "reason"],
            ),
            forget,
            risk="normal",
            category="memory",
            boundary="workspace",
            service=services.memory_write,
        ),
        Tool(
            "memory_resolve",
            "memory.tools.resolve",
            schema(
                {
                    "conflict": {"type": "string", "pattern": "^c[0-9]+$"},
                    "decision": {"type": "string", "maxLength": 40},
                    "owner_quote": {"type": "string", "minLength": 1, "maxLength": 2000},
                    "note": {"type": "string", "maxLength": 500},
                },
                ["conflict", "decision", "owner_quote"],
            ),
            resolve,
            risk="normal",
            category="memory",
            service=services.memory_admin,
        ),
    ]
