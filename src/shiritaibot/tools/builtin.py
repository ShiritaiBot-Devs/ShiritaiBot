from __future__ import annotations

import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from shiritaibot.agent.plan import PLAN_SCHEMA, update_plan
from shiritaibot.auth.access import Services
from shiritaibot.core import (
    ActionAssessment,
    PublicError,
    Tool,
    now,
)
from shiritaibot.core.logs import brief
from shiritaibot.core.process import run_process
from shiritaibot.i18n import Text, t
from shiritaibot.knowledge.tools import knowledge_tools
from shiritaibot.meme.tools import meme_tools
from shiritaibot.memory.history import HistoryIndex, message_text, query_words, snippet
from shiritaibot.memory.times import minute
from shiritaibot.memory.tools import memory_tools
from shiritaibot.routine import FINISHED, RoutineItem
from shiritaibot.skill.tools import skill_tools
from shiritaibot.store import MEMORY_PROFILE_FILTER
from shiritaibot.tools import TEXT, schema
from shiritaibot.tools.feishu import feishu_file_tool
from shiritaibot.tools.file_read import file_read_tool
from shiritaibot.tools.qq import qq_tools
from shiritaibot.tools.shell_diff import file_diffs, snapshot
from shiritaibot.tools.web_search import search_web
from shiritaibot.watch.tools import watch_tools


async def register_builtin(app) -> None:
    registry = app.registry
    limits = app.config.value.limits
    services = Services(app)
    registry.remove_plugin("builtin")

    async def user_identity_lookup(ctx, args):
        return await app.store.dm.lookup_ids(
            str(args["id"]), adapter=args.get("adapter", ""),
            source_session=args.get("source_session", ""), offset=args.get("offset", 0),
        )

    registry.add(Tool(
        "user_identity_lookup", "identity.lookup",
        schema({
            "id": {"anyOf": [{"type": "string", "minLength": 1, "maxLength": 256},
                             {"type": "integer", "minimum": 1}], "description": "identity.lookupId"},
            "adapter": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$", "description": "identity.lookupAdapter"},
            "source_session": {"type": "string", "minLength": 1, "maxLength": 512,
                               "description": "identity.lookupSession"},
            "offset": {"type": "integer", "minimum": 0, "maximum": 1000000},
        }, ["id"]),
        user_identity_lookup, "safe", read_only=True, category="identity", tier="deferred",
        available=lambda ctx: ctx.mode == "agent",
    ))

    async def identity_link_request(ctx, args):
        if not ctx.channel_ref or not await app.permissions.context_valid(ctx):
            raise PublicError("identity.unavailable")
        destination = await app.store.dm.request_link(ctx.user_id, args["user_id"])
        try:
            await app.adapters.identity_notice(
                destination["active_session"],
                t("identity.confirm", channel=ctx.channel, actor=ctx.actor, user=ctx.user_id),
                receipt=destination["receipt"],
            )
        except BaseException:
            await app.store.execute(
                "DELETE FROM identity_link_requests WHERE receipt=?", (destination["receipt"],),
            )
            raise
        return {"status": "pending"}

    registry.add(Tool(
        "identity_link_request", "identity.tool",
        schema({"user_id": {"type": "string", "minLength": 1, "maxLength": 64}}, ["user_id"]),
        identity_link_request, "normal", chat=True, category="identity", tier="deferred",
        available=lambda ctx: bool(ctx.user_id and not ctx.owner and not ctx.background and not ctx.subagent_run
                                   and not ctx.interject and ctx.channel.startswith(("private:", "group:"))),
    ))

    async def current_time(ctx, args):
        zone = app.config.value.proactive.timezone
        local = now().astimezone(ZoneInfo(zone))
        return {
            "local_time": local.isoformat(timespec="seconds"),
            "weekday": t(f"tools.weekdays.{local.weekday()}"),
            "timezone": zone,
        }

    async def search(ctx, args):
        return await search_web(app.config.value.web_search, app.vault, args)

    async def shell(ctx, args):
        workspace, command = await services.shell_command(ctx, args["command"])
        await asyncio.to_thread(workspace.mkdir, parents=True, exist_ok=True)
        before = (
            await asyncio.to_thread(snapshot, workspace)
            if ctx.tool_call_id and ctx.session.startswith("web:")
            else None
        )
        try:
            return await run_process(
                command,
                workspace,
                timeout=args.get("timeout", 60),
                env=app.plugins.child_env(ctx),
            )
        finally:
            if before is not None:
                after = await asyncio.to_thread(snapshot, workspace)
                if after is not None:
                    changes = await asyncio.to_thread(file_diffs, before, after, registry.secrets)
                    if changes:
                        await app.store.put(
                            "tool_diff",
                            f"{ctx.turn}:{ctx.tool_call_id}",
                            {"files": changes},
                            ctx.session,
                        )

    history_indexes = [getattr(app, "history", None)]

    def history_index() -> HistoryIndex:
        if history_indexes[0] is None:
            history_indexes[0] = HistoryIndex(app.store)
        return history_indexes[0]

    READ_CHARS = 3000
    NEIGHBORS = 3

    def history_names(ctx, role):
        cfg = app.config.value
        return {"assistant": cfg.assistant_name, "user": cfg.owner_name if ctx.owner else ctx.actor_name or ctx.actor}.get(role, role)

    def history_time(stamp):
        return minute(stamp, ZoneInfo(app.config.value.proactive.timezone))

    async def history_read(ctx, seq, offset):
        row = await services.history_message(ctx, seq)
        message = json.loads(row["data"])
        content = message_text(message)
        if not content and ctx.collaborative:
            raise PublicError("tools.historyMissing")
        content = content or message.get("content", "")
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        end = offset + READ_CHARS
        nearby = await app.store.query(
            "SELECT * FROM (SELECT seq,data,created FROM active_messages WHERE session=? AND seq<? "
            f"AND {MEMORY_PROFILE_FILTER} AND json_extract(data,'$.role') IN ('user','assistant') "
            "ORDER BY seq DESC LIMIT ?) UNION ALL SELECT * FROM (SELECT seq,data,created FROM active_messages "
            f"WHERE session=? AND seq>? AND {MEMORY_PROFILE_FILTER} "
            "AND json_extract(data,'$.role') IN ('user','assistant') ORDER BY seq LIMIT ?)",
            (
                row["session"], seq, ctx.memory_profile, NEIGHBORS * 4,
                row["session"], seq, ctx.memory_profile, NEIGHBORS * 4,
            ),
        )
        before, after = [], []
        for item in sorted(nearby, key=lambda item: item["seq"]):
            data = json.loads(item["data"])
            text = message_text(data)
            if text:
                (before if item["seq"] < seq else after).append(
                    {
                        "seq": item["seq"],
                        "time": history_time(item["created"]),
                        "speaker": data.get("_speaker") or history_names(ctx, data["role"]),
                        "text": snippet(text, [], 300),
                    }
                )
        return {
            "seq": row["seq"],
            "session": row["session"],
            "time": history_time(row["created"]),
            "role": message["role"],
            "speaker": message.get("_speaker") or history_names(ctx, message["role"]),
            "content": content[offset:end],
            "total_chars": len(content),
            "next_offset": end if len(content) > end else None,
            "before": before[-NEIGHBORS:],
            "after": after[:NEIGHBORS],
        }

    async def history_query(ctx, args):
        # Original records, ignoring context epochs and compression. Sessions are derived
        # from the caller: the current chat and the owner's other chats on the same profile.
        if args.get("message_seq"):
            return await history_read(ctx, args["message_seq"], args.get("offset", 0))
        query = args.get("query", "").strip()
        limit = args.get("limit", 5)
        before = args.get("before_seq", 0)
        if not query:
            # Browse the current chat backwards, newest first page.
            rows = await app.store.query(
                f"SELECT seq,data,created FROM active_messages WHERE session=? AND {MEMORY_PROFILE_FILTER} "
                "AND (?=0 OR seq<?) AND json_extract(data,'$.role') IN ('user','assistant') "
                "AND COALESCE(json_extract(data,'$._command'),0)=0 ORDER BY seq DESC LIMIT ?",
                (ctx.session, ctx.memory_profile, before, before, limit * 4),
            )
            hits = []
            for row in rows:
                message = json.loads(row["data"])
                text = message_text(message)
                if text:
                    hits.append(
                        {
                            "seq": row["seq"],
                            "session": ctx.session,
                            "created": row["created"],
                            "role": message["role"],
                            "speaker": message.get("_speaker", ""),
                            "text": text,
                        }
                    )
                if len(hits) > limit:
                    break
            words = []
            page = hits[:limit]
            more = len(hits) > limit or len(rows) == limit * 4
            next_seq = min((row["seq"] for row in rows), default=None)
            if len(hits) > limit:
                next_seq = page[-1]["seq"]
        else:
            history = history_index()
            await history.sync()
            words = await query_words(query)
            # Prefer messages with two of the keywords; settle for one, then for the
            # literal query as a substring, when nothing better matches.
            hits = []
            needs = list(dict.fromkeys([min(2, len(words)), 1]))
            for need in needs:
                hits = await history.search(
                    ctx.session,
                    ctx.memory_profile,
                    words,
                    need=need,
                    limit=limit + 1,
                    before_seq=before,
                    phrase=query if need == needs[-1] else "",
                    newest_first=True,
                    user_id=services.history_user(ctx),
                    settings=app.config.value,
                )
                if hits:
                    break
            page = hits[:limit]
            more = len(hits) > limit
            next_seq = page[-1]["seq"] if page else None
        return {
            "messages": [
                {
                    "seq": hit["seq"],
                    **({"session": hit["session"]} if hit["session"] != ctx.session else {}),
                    "time": history_time(hit["created"]),
                    "speaker": hit["speaker"] or history_names(ctx, hit["role"]),
                    "text": snippet(hit["text"], words, 200),
                    "total_chars": len(hit["text"]),
                }
                for hit in sorted(page, key=lambda hit: hit["seq"])
            ],
            "next_before_seq": next_seq if more else None,
            "note": t("tools.note.historyMaterial"),
        }

    async def group_context_query(ctx, args):
        # Session is derived from the caller; one group cannot read another.
        limit = args.get("limit", 20)
        rows = await app.store.group_messages(
            ctx.session,
            limit + 1,
            before_seq=args.get("before_seq", 0),
            query=args.get("query", ""),
            memory_profile=ctx.memory_profile,
        )
        page = rows[-limit:]
        return {
            "messages": [
                {
                    "seq": row["seq"],
                    "time": datetime.fromtimestamp(
                        row["created"], ZoneInfo(app.config.value.proactive.timezone)
                    ).isoformat(timespec="minutes"),
                    "sender": row["sender"],
                    "name": row["name"],
                    "text": row["text"],
                    "mentioned_bot": bool(row["triggered"]),
                }
                for row in page
            ],
            "next_before_seq": page[0]["seq"] if len(rows) > limit else None,
            "note": t("tools.note.groupMaterial"),
        }

    async def proactive_recall(ctx, args):
        return await app.short_term.recent(
            args.get("query", ""), args.get("limit", 10), memory_profile=ctx.memory_profile
        )

    async def team_send(ctx, args):
        return await app.team.send(ctx, args)

    async def routine_list(ctx, args):
        statuses = ("open", "scheduled") + (FINISHED if args.get("include_finished") else ())
        return await services.routines(ctx, statuses)

    async def routine_create(ctx, args):
        return await services.create_routine(ctx, RoutineItem.model_validate(args))

    async def routine_update(ctx, args):
        changes = {k: v for k, v in args.items() if k not in {"id", "status"}}
        return await app.routine.update(
            args["id"], changes, session=await services.routine_scope(ctx, args["id"]), status=args.get("status")
        )

    async def routine_delete(ctx, args):
        return await app.routine.delete(args["id"], session=await services.routine_scope(ctx, args["id"]))

    async def subagent_instances(ctx, args):
        return [item for item in app.subagents.instances()
                if ctx.access.granted("subagent_cli") or item["kind"] == "shiritaibot"]

    async def subagent_start(ctx, args):
        row = await app.subagents.start(ctx, args["instance"], args["prompt"])
        return {
            "id": row["id"],
            "instance": row["instance"],
            "status": row["status"],
            # The result comes back as a high-priority Proactive turn; Main must not wait.
            "note": t("tools.note.subagentStarted"),
        }

    async def subagent_spawn(ctx, args):
        row = await app.subagents.spawn(
            ctx,
            args["prompt"],
            role=args.get("role", ""),
            instructions=args.get("instructions", ""),
            tools=args.get("tools"),
            skills=args.get("skills"),
            read_only=args.get("read_only", False),
            model=args.get("model", ""),
        )
        return {
            "id": row["id"],
            "instance": row["instance"],
            "status": row["status"],
            "note": t("tools.note.dynamicStarted"),
        }

    async def subagent_send(ctx, args):
        row = await app.subagents.send(ctx, args["id"], args["message"])
        return {
            "id": row["id"],
            "status": row["status"],
            "round": row["round"],
            "note": t("tools.note.subagentResumed"),
        }

    async def subagent_list(ctx, args):
        rows = await app.store.list("subagent_run", scope=ctx.session)
        return [row for row in rows if ctx.access.private or (
            (row.get("kind") == "shiritaibot" or ctx.access.granted("subagent_cli"))
            and ctx.user_id and row.get("origin", {}).get("user_id") == ctx.user_id
            and row.get("origin", {}).get("memory_profile") == ctx.memory_profile
        )]

    async def subagent_cancel(ctx, args):
        await services.cancel_subagent(ctx, args["id"])
        return {"cancelled": True}

    async def artifact_read(ctx, args):
        row = await services.artifact(ctx, args["id"])
        offset = args.get("offset", 0)
        # JSON escaping can grow the page, so leave room under the inline limit.
        size = max(1000, app.config.value.context.tool_inline_chars * 3 // 4)
        return {
            "text": row["content"][offset : offset + size],
            "offset": offset,
            "total": len(row["content"]),
        }

    def assess_routine(_ctx, args) -> ActionAssessment:
        detail = str(args.get("title") or args.get("id") or "").strip()
        summary = (
            t("approvals.menu.summary.routine", detail=brief(detail, 100)) if detail else ""
        )
        return ActionAssessment(summary=summary)

    entries = [
        Tool(
            "update_plan",
            "tools.update_plan.description",
            schema({"steps": PLAN_SCHEMA}, ["steps"]),
            lambda ctx, args: update_plan(app.store, ctx, args["steps"]),
            risk="safe",
            category="core",
            service=services.plan,
        ),
        Tool(
            "history_query",
            "tools.history_query.description",
            schema(
                {
                    "query": {"type": "string", "maxLength": 200},
                    "before_seq": {"type": "integer", "minimum": 0},
                    "message_seq": {"type": "integer", "minimum": 1},
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                }
            ),
            history_query,
            risk="safe",
            read_only=True,
            category="core",
            service=services.history,
        ),
        Tool(
            "group_context_query",
            "tools.group_context_query.description",
            schema(
                {
                    "query": {"type": "string", "maxLength": 200},
                    "before_seq": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                }
            ),
            group_context_query,
            risk="safe",
            chat=True,
            category="core",
            service=services.group_history,
        ),
        Tool(
            "current_time",
            "tools.current_time.description",
            schema({}),
            current_time,
            service=services.clock,
            risk="safe",
            chat=True,
            read_only=True,
            category="core",
        ),
        Tool(
            "shell",
            "tools.shell.description",
            schema(
                {"command": TEXT, "timeout": {"type": "integer", "minimum": 1, "maximum": 120}},
                ["command"],
            ),
            shell,
            service=services.shell,
            risk="dangerous",
            timeout=130,
            category="shell",
            boundary="workspace",
        ),
        Tool(
            "proactive_recall",
            Text("tools.proactive_recall.description", value=limits.short_term_days),
            schema(
                {
                    "query": {"type": "string", "maxLength": 200},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                }
            ),
            proactive_recall,
            risk="safe",
            category="memory",
            service=services.proactive_memory,
        ),
        Tool(
            "routine_list",
            Text("tools.routine_list.description", value=limits.routine_retention_days),
            schema({"include_finished": {"type": "boolean"}}),
            routine_list,
            risk="safe",
            read_only=True,
            category="routine",
        ),
        Tool(
            "routine_create",
            "tools.routine_create.description",
            RoutineItem.model_json_schema(),
            routine_create,
            service=services.routines_write,
            risk="normal",
            category="routine",
            assess=assess_routine,
            boundary="workspace",
        ),
        Tool(
            "routine_update",
            "tools.routine_update.description",
            schema(
                {
                    "id": TEXT,
                    "title": {"type": "string", "minLength": 1, "maxLength": 2000},
                    "due": {"type": ["string", "null"], "format": "date-time"},
                    "end": {"type": ["string", "null"], "format": "date-time"},
                    "cron": {"type": "string", "maxLength": 200},
                    "timezone": {"type": "string", "maxLength": 64},
                    "status": {"type": "string", "enum": ["completed", "cancelled"]},
                },
                ["id"],
            ),
            routine_update,
            service=services.routines_edit,
            risk="normal",
            category="routine",
            assess=assess_routine,
            boundary="workspace",
        ),
        Tool(
            "routine_delete",
            "tools.routine_delete.description",
            schema({"id": TEXT}, ["id"]),
            routine_delete,
            service=services.routines_edit,
            risk="dangerous",
            category="routine",
            assess=assess_routine,
            boundary="workspace",
        ),
        Tool(
            "subagent_instances",
            "tools.subagent_instances.description",
            schema({}),
            subagent_instances,
            risk="safe",
            category="subagent",
            service=services.instances,
        ),
        Tool(
            "subagent_start",
            "tools.subagent_start.description",
            schema({"instance": TEXT, "prompt": TEXT}, ["instance", "prompt"]),
            subagent_start,
            risk="dangerous",
            category="subagent",
            service=services.instances,
            timeout=None,
        ),
        Tool(
            "subagent_spawn",
            "tools.subagent_spawn.description",
            schema(
                {
                    "prompt": TEXT,
                    "role": {"type": "string", "minLength": 1, "maxLength": 80},
                    "instructions": {"type": "string", "maxLength": 16000},
                    "tools": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 100},
                        "maxItems": 100,
                    },
                    "skills": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 100},
                        "maxItems": 100,
                    },
                    "read_only": {"type": "boolean"},
                    "model": {"type": "string", "minLength": 1, "maxLength": 100},
                },
                ["prompt"],
            ),
            subagent_spawn,
            risk="normal",
            category="subagent",
            service=services.dynamic,
            timeout=None,
        ),
        Tool(
            "subagent_send",
            "tools.subagent_send.description",
            schema({"id": TEXT, "message": TEXT}, ["id", "message"]),
            subagent_send,
            risk="dangerous",
            category="subagent",
            service=services.resume,
            timeout=None,
        ),
        Tool(
            "subagent_list",
            "tools.subagent_list.description",
            schema({}),
            subagent_list,
            risk="safe",
            read_only=True,
            category="subagent",
            service=services.task_runs,
        ),
        Tool(
            "subagent_cancel",
            "tools.subagent_cancel.description",
            schema({"id": TEXT}, ["id"]),
            subagent_cancel,
            risk="normal",
            category="subagent",
            service=services.task_runs,
        ),
        Tool(
            "artifact_read",
            "tools.artifact_read.description",
            schema({"id": TEXT, "offset": {"type": "integer", "minimum": 0}}, ["id"]),
            artifact_read,
            risk="safe",
            read_only=True,
            chat=True,
            category="core",
        ),
        Tool(
            "team_send", "tools.team.description",
            schema({
                "target": {"type": "string", "minLength": 1, "maxLength": 256},
                "message": {"type": "string", "minLength": 1, "maxLength": 4000},
                "path": {"type": "string", "minLength": 1, "maxLength": 1024},
            }, ["target", "message"]),
            team_send, risk="sensitive", category="team", service=services.team_send,
        ),
        feishu_file_tool(app, services),
        file_read_tool(app, services),
    ]
    entries += watch_tools(app, services)
    entries += memory_tools(app, services)
    entries += qq_tools(app)
    entries += meme_tools(app, services)
    entries += knowledge_tools(app, services)
    entries += skill_tools(app, services)
    entries.append(
        Tool(
            "web_search",
            "tools.web_search.description",
            schema(
                {
                    "query": {"type": "string", "minLength": 1, "maxLength": 128},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 10},
                },
                ["query"],
            ),
            search,
            risk="safe",
            read_only=True,
            chat=True,
            category="web",
            service=await services.search(),
        )
    )
    deferred_categories = {"qq", "knowledge", "meme", "routine", "skills", "memory", "subagent"}
    core_keep = {"skill_read", "memory_save", "memory_search", "subagent_spawn"}
    for tool in entries:
        if not tool.category:
            tool.category = "core"
        if tool.category in deferred_categories and tool.name not in core_keep:
            tool.tier = "deferred"
        registry.add(tool)
