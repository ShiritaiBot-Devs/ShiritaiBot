"""会话资源的访问边界。只消费宿主解析过的 Context，不保存授权、不发起审批。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from shiritaibot.auth.guards import FileAccess
from shiritaibot.config import is_feishu_session
from shiritaibot.core import Context, PublicError, Visibility, delegated_workspace

if TYPE_CHECKING:
    from shiritaibot.config import Settings


@dataclass(frozen=True, slots=True)
class SessionAccess:
    ctx: Context

    def allows(self, condition: bool) -> bool:
        """普通策略下的操作约束。不能用于身份校验、数据有效性或平台能力检查。"""
        return self.ctx.full_access or condition

    @property
    def account(self) -> bool:
        return self.allows(self.ctx.owner)

    @property
    def account_agent(self) -> bool:
        return self.allows(self.ctx.owner and self.ctx.mode == "agent")

    @property
    def private(self) -> bool:
        ctx = self.ctx
        return self.allows(ctx.owner and not ctx.group and not ctx.session.startswith("group:"))

    @property
    def foreground(self) -> bool:
        ctx = self.ctx
        return self.allows(not (ctx.background or ctx.subagent_run or ctx.routine_event))

    def visible(self, visibility: Visibility) -> bool:
        match visibility:
            case "any":
                return True
            case "owner_any":
                return self.account
            case "owner_private":
                return self.private
            case "foreground_owner":
                return self.private and self.foreground
            case _:
                return False

    @property
    def files(self) -> FileAccess:
        return FileAccess(self.ctx.full_access)

    @property
    def skills(self) -> tuple[str, ...] | None:
        return None if self.ctx.full_access else self.ctx.allowed_skills

    @property
    def history(self) -> bool:
        ctx = self.ctx
        return self.allows(ctx.mode == "agent" and not ctx.group and (ctx.owner or ctx.personal_memory))

    @property
    def dm_routine(self) -> bool:
        ctx = self.ctx
        return bool(ctx.user_id and not (ctx.owner or ctx.group or ctx.background))

    def memory(self, settings: Settings, *, write: bool = False) -> bool:
        ctx = self.ctx
        if ctx.full_access:
            return True
        if not write and (ctx.group or ctx.user_id) and not ctx.interject and settings.shared_memory(ctx.memory_profile):
            return settings.context_memory(ctx) == ctx.memory_profile
        if ctx.personal_memory and not (ctx.group or ctx.background):
            return settings.context_memory(ctx) == ctx.memory_profile
        return self.private and ctx.mode == "agent" and (
            ctx.background or settings.context_memory(ctx) == ctx.memory_profile
        )

    def library(self, settings: Settings) -> str | None:
        ctx, kb = self.ctx, settings.knowledge
        if ctx.mode != "agent" and not ctx.background and ctx.session not in kb.sessions and not kb.chat:
            return None
        return kb.library_for(ctx.session, owner=self.private)


@dataclass(frozen=True, slots=True)
class Service:
    """内置服务声明。仅 Permissions 解释，目录查询不带参数，调用时可进一步收窄。"""

    available: Callable[[Context], bool] | None = None
    limit: Callable[[Context, dict], str | None] | None = None
    command: bool = False
    watchable: bool = True
    visibility: Visibility = "any"


def _skill(ctx: Context, args: dict) -> str | None:
    names = ctx.access.skills
    if names is not None and args.get("name") not in names:
        return "skills.notAllowed"
    return None


def _routine(ctx: Context, args: dict) -> str | None:
    if ctx.access.dm_routine and args.get("kind") == "job":
        return "commands.ownerPrivateOnly"
    return None


class Services:
    """目录和执行共用服务绑定；一个服务可以由任意数量的工具复用。"""

    clock = Service(watchable=False)
    plan = Service(available=lambda ctx: ctx.access.foreground)
    history = Service(available=lambda ctx: ctx.access.history)
    shell = Service(command=True)
    routines_write = Service(limit=_routine)
    task_runs = Service(visibility="owner_private")
    proactive_memory = Service(visibility="owner_private")

    def __init__(self, app):
        self.app = app
        self.knowledge = Service(lambda ctx: self.library_id(ctx) is not None)
        self.knowledge_edit = Service(self.knowledge.available, visibility="owner_private")
        self.skills = Service(lambda _: app.config.value.skills.enabled, visibility="owner_private")
        self.skill_content = Service(self.skills.available, limit=_skill, visibility="owner_private")
        self.memory_read = Service(lambda ctx: ctx.access.memory(app.config.value))
        self.memory_write = Service(lambda ctx: ctx.access.memory(app.config.value, write=True))
        self.memory_admin = Service(self.memory_write.available, visibility="owner_private")
        self.memes = Service(lambda ctx: app.config.value.meme.enabled and not is_feishu_session(ctx.channel))
        self.meme_edit = Service(self.memes.available, visibility="owner_private")
        self.instances = Service(lambda _: any(row.enabled for row in app.config.value.subagents), visibility="owner_private")
        self.dynamic = Service(lambda _: app.config.value.policy.dynamic_subagent, visibility="owner_private")
        self.group_history = Service(lambda ctx: (
            ctx.session.startswith("group:") and app.config.value.group_context_enabled(ctx.session)
            and app.config.value.group_context.query_tool
        ))
        self.workspace = Service(limit=self._workspace)
        self.feishu_files = Service(
            lambda ctx: self._feishu(ctx) is not None,
            limit=lambda ctx, args: "tools.feishu.sendPathDenied" if self._workspace(ctx, args) else None,
        )
        self.watches = Service(lambda ctx: app.config.value.watch.enabled and ctx.access.foreground, visibility="owner_any")

    def _workspace(self, ctx: Context, args: dict) -> str | None:
        value = args.get("path")
        if isinstance(value, str) and ctx.access.files.request_denied(ctx.files(self.app.home).workspace, value):
            return "tools.fileRead.denied"
        return None

    async def search(self) -> Service:
        from shiritaibot.tools.web_search import search_token

        ready = bool(await search_token(self.app.config.value.web_search, self.app.vault))
        return Service(lambda _: ready and self.app.config.value.web_search.enabled)

    def library_id(self, ctx: Context) -> str | None:
        return ctx.access.library(self.app.config.value)

    def library(self, ctx: Context):
        library = self.library_id(ctx)
        if library is None:
            raise PublicError("knowledge.tools.disabled")
        return self.app.knowledge_for(library)

    def skill_rows(self, ctx: Context, rows):
        allowed = ctx.access.skills
        if allowed is None:
            return rows
        return [row for row in rows if row["enabled"] and row["name"] in allowed]

    def _feishu(self, ctx: Context):
        from shiritaibot.adapters.feishu import Feishu

        if ctx.mode != "agent" or ctx.group or ctx.background or not ctx.channel.startswith("private:"):
            return None
        adapter = self.app.config.value.active_feishu_session(ctx.channel)
        if adapter is None or adapter.session(ctx.actor) != ctx.channel:
            return None
        bot = self.app.adapters.instances.get(adapter.id)
        if isinstance(bot, Feishu) and bot.status == "connected" and bot.can_deliver("private", ctx.channel.split(":", 2)[2]):
            return bot
        return None

    def feishu(self, ctx: Context):
        bot = self._feishu(ctx)
        if bot is None:
            raise PublicError("tools.feishu.unavailable")
        return bot

    async def shell_command(self, ctx: Context, text: str):
        from shiritaibot.tools.shell_workspace import SYSTEM_PATHS, isolated_shell

        workspace = ctx.files(self.app.home).workspace
        command = [
            *self.app.config.value.policy.shell_command,
            self.app.plugins.filter_shell(text, ctx),
        ]
        if ctx.background or not self.app.permissions.session_policy(ctx).shell_workspace_isolation:
            return workspace, command
        selected = delegated_workspace.get()
        expected = (
            selected[1]
            if selected and selected[0] == ctx.session and (ctx.session.startswith("web:") or ctx.user_id)
            else self.app.home.resolve() / "workspaces" / workspace.name
        )
        if workspace.resolve() != expected.absolute():
            raise PublicError("tools.workspaceRedirected")
        if not ctx.owner and any(self.app.home.resolve().is_relative_to(path) for path in SYSTEM_PATHS):
            raise PublicError("tools.shell.systemFolder")
        wrapped = await asyncio.to_thread(isolated_shell, command, expected.absolute(), network=ctx.owner)
        return workspace, wrapped

    async def history_message(self, ctx: Context, seq: int):
        from shiritaibot.store import MEMORY_PROFILE_FILTER, owner_memory_scope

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
        rows = await self.app.store.query(
            f"SELECT seq,session,turn,data,created FROM messages WHERE seq=? AND {MEMORY_PROFILE_FILTER} AND {scope}",
            (seq, ctx.memory_profile, *args),
        )
        if not rows:
            raise PublicError("tools.historyMissing")
        return rows[0]

    @staticmethod
    def history_user(ctx: Context) -> str:
        return "" if ctx.owner else ctx.user_id

    async def routines(self, ctx: Context, statuses):
        if ctx.access.dm_routine:
            return await self.app.store.dm.user_routines(ctx.user_id, statuses)
        return await self.app.store.with_status("routine", statuses, scope=ctx.session)

    async def create_routine(self, ctx: Context, item):
        user = ctx.user_id if ctx.access.dm_routine else ""
        quota = self.app.config.value.tier_for(ctx.user_tier).quota.max_routines if user else 0
        return await self.app.routine.create(
            item, session=ctx.session, actor=ctx.actor, user_id=user, max_items=quota,
        )

    async def routine_scope(self, ctx: Context, key: str) -> str:
        if not ctx.access.dm_routine:
            return ctx.session
        row = await self.app.store.get("routine", key)
        session = await self.app.store.dm.session(row["scope"]) if row else {}
        if not row or session.get("user_id") != ctx.user_id or session.get("bound_user") != ctx.user_id:
            raise PublicError("routine.missing")
        return row["scope"]

    async def artifact(self, ctx: Context, key: str):
        return await scoped_record(
            self.app.store, "artifact", key, ctx.session, "tools.artifactDenied", profile=ctx.memory_profile,
        )

    async def cancel_subagent(self, ctx: Context, key: str):
        await scoped_record(self.app.store, "subagent_run", key, ctx.session, "tools.subagentTaskMissing")
        await self.app.subagents.cancel(key)


async def scoped_record(store, kind, key, session, missing, *, outside=None, profile=None):
    """按会话和记忆库解析存储引用；不要把其他会话的对象交给工具。"""
    row = await store.get(kind, key)
    if not row:
        raise PublicError(missing)
    if row["scope"] != session or (profile is not None and row.get("memory_profile", "default") != profile):
        raise PublicError(outside or missing)
    return row
