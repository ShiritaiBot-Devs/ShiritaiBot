"""Model tools for the knowledge base (docs/KNOWLEDGE.md §4)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from shiritaibot.auth.access import Services
from shiritaibot.core import PublicError, Tool
from shiritaibot.i18n import t
from shiritaibot.knowledge.core import REF_PATTERN
from shiritaibot.tools import schema
from shiritaibot.tools.qq import download_qq_file

DOCUMENT = {
    "type": "string",
    "pattern": REF_PATTERN,
    "description": "knowledge.tools.param.document",
}


def knowledge_tools(app, services=None) -> list[Tool]:
    services = services or Services(app)
    max_results = app.config.value.limits.knowledge_search_results

    async def kb_search(ctx, args):
        results = await services.library(ctx).search(
            args["query"], args.get("limit", min(5, max_results)), args.get("document", "")
        )
        return {
            "results": results,
            "note": t("knowledge.tools.note"),
        }

    async def kb_read(ctx, args):
        kb = services.library(ctx)
        ref = args["document"]
        document = await kb.get(ref)
        if document is None:
            raise PublicError("knowledge.tools.documentMissing")
        start = args.get("start", 0)
        rows = await kb.chunks(ref, start, args.get("count", 3))
        last = rows[-1]["seq"] + 1 if rows else start
        return {
            "title": document["title"],
            "total_chunks": document["chunks"],
            "chunks": rows,
            **({"next_start": last} if last < document["chunks"] else {}),
        }

    async def kb_list(ctx, args):
        result = await services.library(ctx).listing(args.get("query", ""), args.get("page", 1), 20)
        result["items"] = [
            {key: row[key] for key in ("id", "title", "filename", "format", "chunks")}
            for row in result["items"]
        ]
        return result

    async def kb_import(ctx, args):
        kb = services.library(ctx)
        given = [name for name in ("ref", "path", "content") if args.get(name)]
        if len(given) != 1:
            raise PublicError("knowledge.tools.oneSource")
        title, filename = args.get("title", ""), args.get("filename", "")
        if args.get("content"):
            if not title:
                raise PublicError("knowledge.tools.titleRequired")
            data = args["content"].encode("utf-8")
            filename, source = filename or "note.md", "agent"
        else:
            if args.get("ref"):
                found = await download_qq_file(app, ctx.session, args["ref"])
                path, filename = Path(found["path"]), filename or found["name"]
                source = "qq"
            else:
                path = await asyncio.to_thread(ctx.files(app.home).import_path, args["path"])
                filename, source = filename or path.name, "agent"
            limit = app.config.value.knowledge.max_file_mb * 1024 * 1024
            if await asyncio.to_thread(lambda: path.stat().st_size) > limit:
                raise PublicError("knowledge.tools.fileTooLarge", value=limit // 1024 // 1024)
            data = await asyncio.to_thread(path.read_bytes)
        row = await kb.add(data, filename, title=title, source=source, origin=ctx.session)
        return {key: row[key] for key in ("id", "title", "format", "chars", "chunks", "duplicate")}

    async def kb_delete(ctx, args):
        await services.library(ctx).delete(args["document"])
        return {"deleted": args["document"]}

    return [
        Tool(
            "kb_search",
            "knowledge.tools.search",
            schema(
                {
                    "query": {"type": "string", "minLength": 1, "maxLength": 500},
                    "limit": {"type": "integer", "minimum": 1, "maximum": max_results},
                    "document": {**DOCUMENT, "description": "knowledge.tools.param.onlyDocument"},
                },
                ["query"],
            ),
            kb_search,
            risk="safe",
            chat=True,
            category="knowledge",
            service=services.knowledge,
        ),
        Tool(
            "kb_read",
            "knowledge.tools.read",
            schema(
                {
                    "document": DOCUMENT,
                    "start": {"type": "integer", "minimum": 0},
                    "count": {"type": "integer", "minimum": 1, "maximum": 10},
                },
                ["document"],
            ),
            kb_read,
            risk="safe",
            chat=True,
            category="knowledge",
            service=services.knowledge,
        ),
        Tool(
            "kb_list",
            "knowledge.tools.list",
            schema(
                {
                    "query": {"type": "string", "maxLength": 200},
                    "page": {"type": "integer", "minimum": 1},
                }
            ),
            kb_list,
            risk="safe",
            chat=True,
            category="knowledge",
            service=services.knowledge,
        ),
        Tool(
            "kb_import",
            "knowledge.tools.save",
            schema(
                {
                    "ref": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
                    "path": {"type": "string", "minLength": 1, "maxLength": 2000},
                    "content": {"type": "string", "minLength": 1, "maxLength": 200000},
                    "title": {"type": "string", "maxLength": 200},
                    "filename": {"type": "string", "maxLength": 200},
                }
            ),
            kb_import,
            risk="normal",
            category="knowledge",
            service=services.knowledge_edit,
            timeout=300,
        ),
        Tool(
            "kb_delete",
            "knowledge.tools.delete",
            schema({"document": DOCUMENT}, ["document"]),
            kb_delete,
            risk="sensitive",
            category="knowledge",
            service=services.knowledge_edit,
        ),
    ]
