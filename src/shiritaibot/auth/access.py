"""会话资源的访问边界。只消费宿主解析过的 Context，不保存授权、不发起审批。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Callable

from shiritaibot.auth.guards import FileAccess
from shiritaibot.config import (
    COMPUTER_SCOPES,
    DEFAULT_CATEGORY_AUDIENCES,
    DEFAULT_TOOL_AUDIENCES,
    MANAGERS,
    ROLE_ALIASES,
    is_feishu_session,
)
from shiritaibot.core import Context, PublicError, Visibility, delegated_workspace

if TYPE_CHECKING:
    from shiritaibot.config import Settings
    from shiritaibot.core import Tool


@dataclass(frozen=True, slots=True)
class SessionAccess:
    ctx: Context

    @property
    def collaborative(self) -> bool:
        return self.ctx.collaborative

    @property
    def role(self) -> str:
        if self.ctx.owner:
            return "owner"
        tier = self.ctx.user_tier
        return ROLE_ALIASES.get(tier, tier or "guest")

    def grant_rule(self, name: str, category: str = "") -> tuple[str, str] | None:
        """User rules outrank all role rules, including more specific role rules."""
        if self.ctx.user_tier == "blocked":
            return None
        keys = (name, category, category.partition(":")[0])
        if name in COMPUTER_SCOPES:
            keys = (name, "computer_use", "computer")
        if name == "memory_forget":
            # Preserve legacy tool-wide grants below the two resource-specific keys.
            scope_key = "personal" if self.ctx.personal_memory and not self.collaborative else "team"
            keys = (f"{name}:{scope_key}", *keys)
        role_grants = {} if self.ctx.owner else self.ctx.role_grants
        for scope, rules in (("user", self.ctx.user_grants), ("role", role_grants)):
            for key in keys:
                if key and key in rules:
                    return scope, key
        return None

    def granted(self, name: str, category: str = "") -> bool:
        if rule := self.grant_rule(name, category):
            scope, key = rule
            rules = self.ctx.user_grants if scope == "user" else self.ctx.role_grants
            return rules[key] is True
        return self.builtin_granted(name, category)

    def builtin_granted(self, name: str, category: str = "") -> bool:
        ctx = self.ctx
        if ctx.user_tier == "blocked":
            return False
        audiences = DEFAULT_TOOL_AUDIENCES.get(name, DEFAULT_CATEGORY_AUDIENCES.get(category))
        if audiences is None:
            return True
        role = self.role if ctx.owner or ctx.user_tier != "owner" else "guest"
        matches = {
            "private": self.private,
            "team_manager": self.team_agent and role in MANAGERS,
            "collaborative": self.collaborative,
            "personal_memory": ctx.personal_memory and not self.collaborative,
        }
        return any(matches.get(audience, audience == role) for audience in audiences)

    def tool_builtin_granted(self, tool: Tool) -> bool:
        # All audience defaults are overridable. Resource availability is checked separately.
        if not tool.multi_user and not self.private:
            return False
        if tool.service and tool.service.default_access and not tool.service.default_access(self.ctx):
            return False
        if tool.default_access and not tool.default_access(self.ctx):
            return False
        return self.builtin_granted(tool.name, tool.category)

    def subagent_kind(self, kind: str | None) -> bool:
        return kind == "shiritaibot" or self.granted("subagent_cli")

    def tool_granted(self, tool: Tool) -> bool:
        if tool.name == "computer_use":
            # The catalog has no target yet. Dispatch checks the actual scope.
            return any(self.granted(key) for key in COMPUTER_SCOPES)
        if self.grant_rule(tool.name, tool.category):
            return self.granted(tool.name, tool.category)
        return self.tool_builtin_granted(tool)

    @property
    def team_agent(self) -> bool:
        return self.collaborative and self.ctx.mode == "agent"

    @property
    def account(self) -> bool:
        return self.ctx.owner

    @property
    def account_agent(self) -> bool:
        return self.ctx.owner and self.ctx.mode == "agent"

    @property
    def qq_account(self) -> bool:
        """Inherited chat access stays local. Explicit grants apply to this QQ action alone."""
        name = self.ctx.active_tool
        return self.account_agent or (
            self.ctx.mode == "agent" and name.startswith("qq_")
            and self.grant_rule(name, "qq") is not None and self.granted(name, "qq")
        )

    @property
    def private(self) -> bool:
        ctx = self.ctx
        return ctx.owner and not ctx.group and not ctx.session.startswith("group:")

    @property
    def foreground(self) -> bool:
        ctx = self.ctx
        return not (ctx.background or ctx.subagent_run or ctx.routine_event)

    @property
    def approval_scope(self) -> str | None:
        ctx = self.ctx
        if ctx.background or ctx.user_tier == "blocked":
            return None
        if self.private:
            return "session"
        if not ctx.user_id or not ctx.channel_ref:
            return None
        if ctx.group and ctx.channel == ctx.session and ctx.channel.startswith("group:"):
            return "group_user"
        if not ctx.group and ctx.channel.startswith("private:"):
            return "user"
        return None

    @property
    def files(self) -> FileAccess:
        return FileAccess()

    @property
    def skills(self) -> tuple[str, ...] | None:
        return self.ctx.allowed_skills

    @property
    def history(self) -> bool:
        ctx = self.ctx
        if self.collaborative:
            return not (ctx.background or ctx.interject) and ctx.memory_profile.startswith("team:")
        return ctx.mode == "agent" and not ctx.group and (ctx.owner or ctx.personal_memory)

    @property
    def dm_routine(self) -> bool:
        ctx = self.ctx
        return bool(ctx.user_id and not (ctx.owner or ctx.group or ctx.background))

    def memory(self, settings: Settings, *, write: bool = False) -> bool:
        ctx = self.ctx
        if self.collaborative:
            return not ctx.interject and settings.context_memory(ctx) == ctx.memory_profile
        if not write and (ctx.group or ctx.user_id) and not ctx.interject and settings.shared_memory(ctx.memory_profile):
            return settings.context_memory(ctx) == ctx.memory_profile
        if ctx.personal_memory and not (ctx.group or ctx.background):
            return settings.context_memory(ctx) == ctx.memory_profile
        return self.private and ctx.mode == "agent" and (
            ctx.background or settings.context_memory(ctx) == ctx.memory_profile
        )

    def library(self, settings: Settings) -> str | None:
        ctx, kb = self.ctx, settings.knowledge
        if self.collaborative:
            return settings.team_library if kb.enabled else None
        if ctx.mode != "agent" and not ctx.background and ctx.session not in kb.sessions and not kb.chat:
            return None
        return kb.library_for(ctx.session, owner=self.private)


def account_default(ctx: Context) -> bool:
    return ctx.owner


def personal_default(ctx: Context) -> bool:
    return ctx.access.private


def legacy_default(visibility: Visibility) -> Callable[[Context], bool]:
    # Compatibility for plugin API v1/v2. No visibility check at dispatch time.
    if visibility == "owner_any":
        return account_default
    if visibility == "owner_private":
        return personal_default
    if visibility == "foreground_owner":
        return lambda ctx: ctx.access.private and ctx.access.foreground
    raise ValueError("invalid tool visibility")


@dataclass(frozen=True, slots=True)
class Service:
    """内置服务声明。仅 Permissions 解释，目录查询不带参数，调用时可进一步收窄。"""

    available: Callable[[Context], bool] | None = None
    limit: Callable[[Context, dict], str | None] | None = None
    preflight: Callable | None = None
    command: bool = False
    watchable: bool = True
    unavailable_reason: str | Callable[[], str] = "unavailable"
    default_access: Callable[[Context], bool] | None = None
    # A service can demand a fresh owner decision without relaxing any configured policy.
    manual_approval: Callable[[Context, dict], bool] | None = None


def _skill(ctx: Context, args: dict) -> str | None:
    names = ctx.access.skills
    if names is not None and args.get("name") not in names:
        return "skills.notAllowed"
    return None


def _routine(ctx: Context, args: dict) -> str | None:
    if args.get("target") and (
        args.get("kind") != "reminder" or not ctx.collaborative or not ctx.access.granted("team_send", "team")
    ):
        return "tools.team.unavailable"
    if args.get("kind") == "job" and not ctx.access.granted("job", "routine"):
        return "approvals.block.job"
    return None


class Services:
    """目录和执行共用服务绑定；一个服务可以由任意数量的工具复用。"""

    clock = Service(watchable=False)
    plan = Service(available=lambda ctx: ctx.access.foreground)
    history = Service(available=lambda ctx: ctx.access.history, unavailable_reason="history")
    shell = Service(command=True)
    task_runs = Service(default_access=lambda ctx: ctx.access.private or ctx.access.team_agent)
    proactive_memory = Service(default_access=account_default)

    def __init__(self, app):
        self.app = app
        self.knowledge = Service(lambda ctx: self.library_id(ctx) is not None, unavailable_reason="knowledge")

        def shared(ctx):
            return ctx.access.private or ctx.access.team_agent

        self.knowledge_edit = replace(self.knowledge, default_access=shared)
        self.skills = Service(lambda _: app.config.value.skills.enabled, unavailable_reason="skills", default_access=account_default)
        self.skill_content = replace(
            self.skills, limit=_skill,
            default_access=lambda ctx: ctx.access.account or ctx.access.team_agent,
        )
        self.memory_read = Service(lambda ctx: ctx.access.memory(app.config.value), unavailable_reason="memory_read")
        self.memory_write = Service(lambda ctx: ctx.access.memory(app.config.value, write=True), unavailable_reason="memory_write")
        self.memory_admin = replace(self.memory_write, default_access=shared)
        self.memes = Service(lambda ctx: app.config.value.meme.enabled and not is_feishu_session(ctx.channel), unavailable_reason="meme")
        self.meme_edit = replace(self.memes, default_access=account_default)
        self.instances = Service(lambda ctx: any(
            row.enabled and ctx.access.subagent_kind(row.kind)
            for row in app.config.value.subagents
        ), limit=self._instance, default_access=shared,
            unavailable_reason=lambda: "cli" if any(row.enabled for row in app.config.value.subagents) else "instances",
        )
        self.dynamic = Service(lambda ctx: app.config.value.policy.dynamic_subagent, default_access=shared, unavailable_reason="dynamic")
        self.group_history = Service(lambda ctx: (
            ctx.session.startswith("group:") and app.config.value.group_context_enabled(ctx.session)
            and app.config.value.group_context.query_tool
        ), unavailable_reason="group_history")
        self.workspace = Service(limit=self._workspace)
        self.routines_write = Service(limit=_routine, preflight=self._routine_target)
        self.routines_edit = Service(preflight=self._routine_edit)
        self.resume = Service(default_access=shared, preflight=self._instance_send)
        self.team_send = Service(
            lambda ctx: ctx.access.team_agent, preflight=self._preflight_send, watchable=False, unavailable_reason="team",
        )
        self.feishu_files = Service(
            lambda ctx: self._feishu(ctx) is not None, unavailable_reason="feishu",
            limit=lambda ctx, args: "tools.feishu.sendPathDenied" if self._workspace(ctx, args) else None,
        )
        self.watches = Service(lambda ctx: app.config.value.watch.enabled and ctx.access.foreground, unavailable_reason="watch", default_access=account_default)

    async def _preflight_send(self, ctx, args):
        args["target"] = await self.app.team.validate(ctx, args)

    async def _routine_target(self, ctx, args):
        if args.get("target"):
            args["target"] = await self.app.team.resolve(args["target"])
            await self.app.team.route(args["target"])

    async def _routine_edit(self, ctx, args):
        await self.routine_scope(ctx, args["id"])

    async def _instance_send(self, ctx, args):
        if not ctx.access.private:
            from shiritaibot.auth.delegation import require_run
            require_run(ctx, await self.app.store.get("subagent_run", args["id"]))

    def _instance(self, ctx: Context, args: dict) -> str | None:
        if "instance" in args:
            item = next((row for row in self.app.config.value.subagents if row.id == args["instance"]), None)
            if not item or not item.enabled:
                return "approvals.block.instances"
            if not ctx.access.subagent_kind(item.kind):
                return "approvals.block.cli"
        return None

    def _workspace(self, ctx: Context, args: dict) -> str | None:
        value = args.get("path")
        if isinstance(value, str) and ctx.access.files.request_denied(ctx.files(self.app.home).workspace, value):
            return "tools.fileRead.denied"
        return None

    async def search(self) -> Service:
        from shiritaibot.tools.web_search import search_token

        ready = bool(await search_token(self.app.config.value.web_search, self.app.vault))
        return Service(lambda _: ready and self.app.config.value.web_search.enabled, unavailable_reason="search")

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
        if not ctx.collaborative and (ctx.background or not self.app.permissions.session_policy(ctx).shell_workspace_isolation):
            return workspace, command
        selected = delegated_workspace.get()
        expected = (
            selected[1]
            if selected and selected[0] == ctx.session and (ctx.session.startswith("web:") or ctx.user_id)
            else self.app.home.resolve() / "workspaces" / workspace.name
        )
        if ctx.collaborative:
            expected = self.app.home.resolve() / "workspaces" / "team"
        if workspace.resolve() != expected.absolute():
            raise PublicError("tools.workspaceRedirected")
        if not ctx.owner and any(self.app.home.resolve().is_relative_to(path) for path in SYSTEM_PATHS):
            raise PublicError("tools.shell.systemFolder")
        wrapped = await asyncio.to_thread(isolated_shell, command, expected.absolute(), network=ctx.owner)
        return workspace, wrapped

    async def history_message(self, ctx: Context, seq: int):
        from shiritaibot.memory.history import team_history_sessions
        from shiritaibot.store import MEMORY_PROFILE_FILTER, owner_memory_scope

        if ctx.memory_profile.startswith("team:"):
            import json

            sessions = await team_history_sessions(self.app.store, self.app.config.value, ctx.memory_profile)
            scope = (
                "session IN (SELECT value FROM json_each(?)) "
                "AND json_extract(data,'$.role') IN ('user','assistant') "
                "AND COALESCE(json_extract(data,'$._command'),0)=0 "
                "AND EXISTS (SELECT 1 FROM records t WHERE t.kind='turn' AND t.id=messages.turn "
                "AND t.scope=messages.session AND json_extract(t.data,'$.memory_scope')=?)"
            )
            args = (json.dumps(sorted(sessions)), owner_memory_scope(ctx.memory_profile))
        elif ctx.owner:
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
            f"SELECT seq,session,turn,data,created FROM active_messages AS messages WHERE seq=? AND {MEMORY_PROFILE_FILTER} AND {scope}",
            (seq, ctx.memory_profile, *args),
        )
        if not rows:
            raise PublicError("tools.historyMissing")
        return rows[0]

    @staticmethod
    def history_user(ctx: Context) -> str:
        return "" if ctx.owner else ctx.user_id

    async def routines(self, ctx: Context, statuses):
        if ctx.collaborative:
            return await self.app.store.with_status("routine", statuses, scope="team")
        if ctx.access.dm_routine:
            return await self.app.store.dm.user_routines(ctx.user_id, statuses)
        return await self.app.store.with_status("routine", statuses, scope=ctx.session)

    async def create_routine(self, ctx: Context, item):
        user = ctx.user_id if ctx.access.dm_routine or ctx.collaborative else ""
        quota = self.app.config.value.tier_for(ctx.user_tier).quota.max_routines if user and not ctx.owner else 0
        if ctx.collaborative:
            if item.target:
                item = item.model_copy(update={"target": await self.app.team.resolve(item.target)})
            return await self.app.routine.create(
                item, session="team", actor=ctx.actor, user_id=user or "owner", max_items=quota, origin=ctx.session,
            )
        return await self.app.routine.create(
            item, session=ctx.session, actor=ctx.actor, user_id=ctx.user_id if ctx.group else user, max_items=quota,
        )

    async def routine_scope(self, ctx: Context, key: str) -> str:
        if ctx.collaborative:
            row = await scoped_record(self.app.store, "routine", key, "team", "routine.missing")
            if row["kind"] == "job" and not ctx.access.granted("job", "routine"):
                raise PublicError("approvals.policyDenied")
            if row["kind"] == "job" and not ctx.owner and row.get("creator_id") != ctx.user_id:
                raise PublicError("approvals.policyDenied")
            return "team"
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
        from shiritaibot.auth.delegation import require_run

        require_run(ctx, await scoped_record(self.app.store, "subagent_run", key, ctx.session, "tools.subagentTaskMissing"))
        await self.app.subagents.cancel(key)


async def scoped_record(store, kind, key, session, missing, *, outside=None, profile=None):
    """按会话和记忆库解析存储引用；不要把其他会话的对象交给工具。"""
    row = await store.get(kind, key)
    if not row:
        raise PublicError(missing)
    if row["scope"] != session or (profile is not None and row.get("memory_profile", "default") != profile):
        raise PublicError(outside or missing)
    return row
