from __future__ import annotations

import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from shiritaibot.agent.plan import PLAN_SCHEMA, update_plan
from shiritaibot.auth.guards import command_touches_sensitive
from shiritaibot.auth.shell_safety import scan_shell_command
from shiritaibot.core import (
    ActionAssessment,
    PublicError,
    Tool,
    delegated_workspace,
    now,
    session_dir,
)
from shiritaibot.core.logs import brief
from shiritaibot.core.process import run_process
from shiritaibot.i18n import Text, t
from shiritaibot.knowledge.tools import knowledge_tools
from shiritaibot.meme.tools import meme_tools
from shiritaibot.memory.history import HistoryIndex, message_text, query_words, snippet
from shiritaibot.memory.times import minute
from shiritaibot.memory.tools import memory_tools
from shiritaibot.routine import FINISHED, KEEP_FINISHED, RoutineItem
from shiritaibot.skill.tools import skill_tools
from shiritaibot.store import MEMORY_PROFILE_FILTER, owner_memory_scope
from shiritaibot.tools import TEXT, schema
from shiritaibot.tools.feishu import feishu_file_tool
from shiritaibot.tools.file_read import file_read_tool
from shiritaibot.tools.qq import qq_tools
from shiritaibot.tools.shell_diff import file_diffs, snapshot
from shiritaibot.tools.shell_workspace import isolated_shell
from shiritaibot.tools.web_search import search_token, search_web
from shiritaibot.watch.tools import watch_tools


async def register_builtin(app) -> None:
    registry = app.registry
    registry.remove_plugin("builtin")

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
        workspace = session_dir(app.home, "workspaces", ctx.session)
        isolate = (
            not ctx.full_access and not ctx.background
            and registry.permissions.session_policy(ctx).shell_workspace_isolation
        )
        if not (ctx.owner or ctx.full_access) and (ctx.group or not isolate):
            raise PublicError("commands.ownerPrivateOnly")
        command = [
            *app.config.value.policy.shell_command,
            app.plugins.filter_shell(args["command"], ctx),
        ]
        if isolate:
            selected = delegated_workspace.get()
            expected = (
                selected[1]
                if selected and selected[0] == ctx.session and (ctx.session.startswith("web:") or ctx.user_id)
                else app.home.resolve() / "workspaces" / workspace.name
            )
            if workspace.resolve() != expected.absolute():
                raise PublicError("tools.workspaceRedirected")
            if not ctx.owner:
                from shiritaibot.tools.shell_workspace import SYSTEM_PATHS

                if any(app.home.resolve().is_relative_to(path) for path in SYSTEM_PATHS):
                    raise PublicError("tools.shell.systemFolder")
            command = await asyncio.to_thread(isolated_shell, command, expected.absolute(), network=ctx.owner)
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

    def can_query_history(ctx):
        return ctx.full_access or (ctx.mode == "agent" and not ctx.group and (ctx.owner or ctx.personal_memory))

    def history_time(stamp):
        return minute(stamp, ZoneInfo(app.config.value.proactive.timezone))

    async def history_read(ctx, seq, offset):
        if ctx.owner:
            scope = (
                "(session=? OR ((session GLOB 'private:*' OR session GLOB 'web:*' OR session GLOB 'sess:*') "
                "AND EXISTS (SELECT 1 FROM records t WHERE t.kind='turn' AND t.id=messages.turn "
                "AND json_extract(t.data,'$.memory_scope')=?)))"
            )
            args = (ctx.session, owner_memory_scope(ctx.memory_profile))
        else:
            scope = "EXISTS (SELECT 1 FROM chat_sessions s WHERE s.id=messages.session AND s.user_id=? AND s.deleted=0)"
            args = (ctx.user_id,)
        rows = await app.store.query(
            f"SELECT seq,session,turn,data,created FROM messages WHERE seq=? AND {MEMORY_PROFILE_FILTER} AND {scope}",
            (seq, ctx.memory_profile, *args),
        )
        if not rows:
            raise PublicError("tools.historyMissing")
        row = rows[0]
        message = json.loads(row["data"])
        content = message_text(message) or message.get("content", "")
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        end = offset + READ_CHARS
        nearby = await app.store.query(
            "SELECT * FROM (SELECT seq,data,created FROM messages WHERE session=? AND seq<? "
            f"AND {MEMORY_PROFILE_FILTER} AND json_extract(data,'$.role') IN ('user','assistant') "
            "ORDER BY seq DESC LIMIT ?) UNION ALL SELECT * FROM (SELECT seq,data,created FROM messages "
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
        if not can_query_history(ctx):
            raise PublicError("tools.historyOwnerOnly")
        if args.get("message_seq"):
            return await history_read(ctx, args["message_seq"], args.get("offset", 0))
        query = args.get("query", "").strip()
        limit = args.get("limit", 5)
        before = args.get("before_seq", 0)
        if not query:
            # Browse the current chat backwards, newest first page.
            rows = await app.store.query(
                f"SELECT seq,data,created FROM messages WHERE session=? AND {MEMORY_PROFILE_FILTER} "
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
                    user_id="" if ctx.owner else ctx.user_id,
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

    def group_context_available(ctx):
        settings = app.config.value
        return (
            settings.group_context_enabled(ctx.session)
            and settings.group_context.query_tool
            and ctx.session.startswith("group:")
        )

    async def group_context_query(ctx, args):
        # Session is derived from the caller; one group cannot read another.
        if not group_context_available(ctx):
            raise PublicError("tools.groupContextOff")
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

    def dm_routine(ctx):
        return ctx.user_id and not ctx.owner and not ctx.group and not ctx.background

    async def routine_list(ctx, args):
        statuses = ("open", "scheduled") + (FINISHED if args.get("include_finished") else ())
        if dm_routine(ctx):
            return await app.store.dm.user_routines(ctx.user_id, statuses)
        return await app.store.with_status("routine", statuses, scope=ctx.session)

    async def routine_create(ctx, args):
        item = RoutineItem.model_validate(args)
        if not ctx.full_access and dm_routine(ctx) and item.kind == "job":
            raise PublicError("commands.ownerPrivateOnly")
        return await app.routine.create(
            item, session=ctx.session, actor=ctx.actor,
            user_id=ctx.user_id if dm_routine(ctx) else "",
            max_items=app.config.value.tier_for(ctx.user_tier).quota.max_routines if dm_routine(ctx) else 0,
        )

    async def routine_scope(ctx, key):
        if not dm_routine(ctx):
            return ctx.session
        row = await app.store.get("routine", key)
        session = await app.store.dm.session(row["scope"]) if row else {}
        if session.get("user_id") != ctx.user_id or session.get("bound_user") != ctx.user_id:
            raise PublicError("routine.missing")
        return row["scope"]

    async def routine_update(ctx, args):
        changes = {k: v for k, v in args.items() if k not in {"id", "status"}}
        return await app.routine.update(
            args["id"], changes, session=await routine_scope(ctx, args["id"]), status=args.get("status")
        )

    async def routine_delete(ctx, args):
        return await app.routine.delete(args["id"], session=await routine_scope(ctx, args["id"]))

    async def subagent_instances(ctx, args):
        return app.subagents.instances()

    def has_instances(ctx):
        return any(instance.enabled for instance in app.config.value.subagents)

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
        return await app.store.list("subagent_run", scope=ctx.session)

    async def subagent_cancel(ctx, args):
        row = await app.store.get("subagent_run", args["id"])
        if not row or row["scope"] != ctx.session:
            raise PublicError("tools.subagentTaskMissing")
        await app.subagents.cancel(args["id"])
        return {"cancelled": True}

    async def artifact_read(ctx, args):
        row = await app.store.get("artifact", args["id"])
        if (
            not row
            or row["scope"] != ctx.session
            or row.get("memory_profile", "default") != ctx.memory_profile
        ):
            raise PublicError("tools.artifactDenied")
        offset = args.get("offset", 0)
        # JSON escaping can grow the page, so leave room under the inline limit.
        size = max(1000, app.config.value.context.tool_inline_chars * 3 // 4)
        return {
            "text": row["content"][offset : offset + size],
            "offset": offset,
            "total": len(row["content"]),
        }

    def assess_shell(_ctx, args) -> ActionAssessment:
        cmd = str(args.get("command", "")).strip()
        guard = command_touches_sensitive(cmd)
        scan = scan_shell_command(cmd)
        summary = (
            t("approvals.menu.summary.shell", command=brief(cmd, 120))
            if cmd and "\n" not in cmd and "\r" not in cmd and len(cmd) <= 140
            else ""
        )
        return ActionAssessment(
            action_key=scan.action_key,
            summary=summary,
            sensitive_guard=guard,
            destructive_guard=scan.destructive_guard,
            safe_for_rule_grant=scan.safe_for_rule_grant and not guard and not scan.destructive_guard,
        )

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
            available=lambda ctx: ctx.full_access or not (ctx.background or ctx.subagent_run or ctx.routine_event),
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
            available=can_query_history,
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
            available=group_context_available,
        ),
        Tool(
            "current_time",
            "tools.current_time.description",
            schema({}),
            current_time,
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
            risk="dangerous",
            timeout=130,
            category="shell",
            assess=assess_shell,
            boundary="workspace",
        ),
        Tool(
            "proactive_recall",
            "tools.proactive_recall.description",
            schema(
                {
                    "query": {"type": "string", "maxLength": 200},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                }
            ),
            proactive_recall,
            risk="safe",
            category="memory",
            visibility="owner_private",
        ),
        Tool(
            "routine_list",
            Text("tools.routine_list.description", value=KEEP_FINISHED // 86400),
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
            visibility="owner_private",
            available=has_instances,
        ),
        Tool(
            "subagent_start",
            "tools.subagent_start.description",
            schema({"instance": TEXT, "prompt": TEXT}, ["instance", "prompt"]),
            subagent_start,
            risk="dangerous",
            category="subagent",
            visibility="owner_private",
            available=has_instances,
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
            visibility="owner_private",
            timeout=None,
            available=lambda _ctx: app.config.value.policy.dynamic_subagent,
        ),
        Tool(
            "subagent_send",
            "tools.subagent_send.description",
            schema({"id": TEXT, "message": TEXT}, ["id", "message"]),
            subagent_send,
            risk="dangerous",
            category="subagent",
            visibility="owner_private",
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
            visibility="owner_private",
        ),
        Tool(
            "subagent_cancel",
            "tools.subagent_cancel.description",
            schema({"id": TEXT}, ["id"]),
            subagent_cancel,
            risk="normal",
            category="subagent",
            visibility="owner_private",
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
        feishu_file_tool(app),
        file_read_tool(app),
    ]
    entries += watch_tools(app)
    entries += memory_tools(app)
    entries += qq_tools(app)
    entries += meme_tools(app)
    entries += knowledge_tools(app)
    if app.config.value.skills.enabled:
        entries += skill_tools(app)
    if await search_token(app.config.value.web_search, app.vault):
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
