"""会话资源的访问边界。只消费宿主解析过的 Context，不保存授权、不发起审批。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from shiritaibot.auth.guards import FileAccess
from shiritaibot.core import Context, Visibility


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
