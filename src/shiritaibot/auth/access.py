"""会话资源的访问边界。只消费宿主解析过的 Context，不保存授权、不发起审批。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable

from shiritaibot.auth.guards import FileAccess
from shiritaibot.core import Context, PublicError, Visibility, delegated_workspace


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

@dataclass(frozen=True, slots=True)
class Service:
    """内置服务声明。仅 Permissions 解释，目录查询不带参数，调用时可进一步收窄。"""

    available: Callable[[Context], bool] | None = None
    limit: Callable[[Context, dict], str | None] | None = None
    command: bool = False
    watchable: bool = True
    visibility: Visibility = "any"


class Services:
    """目录和执行共用服务绑定；一个服务可以由任意数量的工具复用。"""

    shell = Service(command=True)

    def __init__(self, app):
        self.app = app
        self.workspace = Service(limit=self._workspace)

    def _workspace(self, ctx: Context, args: dict) -> str | None:
        value = args.get("path")
        if isinstance(value, str) and ctx.access.files.request_denied(ctx.files(self.app.home).workspace, value):
            return "tools.fileRead.denied"
        return None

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

    async def artifact(self, ctx: Context, key: str):
        return await scoped_record(
            self.app.store, "artifact", key, ctx.session, "tools.artifactDenied", profile=ctx.memory_profile,
        )


async def scoped_record(store, kind, key, session, missing, *, outside=None, profile=None):
    """按会话和记忆库解析存储引用；不要把其他会话的对象交给工具。"""
    row = await store.get(kind, key)
    if not row:
        raise PublicError(missing)
    if row["scope"] != session or (profile is not None and row.get("memory_profile", "default") != profile):
        raise PublicError(outside or missing)
    return row
