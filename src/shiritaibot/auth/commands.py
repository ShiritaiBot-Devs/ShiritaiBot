"""命令菜单与实际分发共用同一组会话、角色及工具权限。"""

from __future__ import annotations

from shiritaibot.core import Context, PublicError
from shiritaibot.i18n import t

OPERATION_GRANTS = {"job": "routine", "subagent": "subagent", "subagent_cli": ""}
DM_COMMANDS = {"sessions", "switch", "rename", "archive", "delete"}
PRIVATE_COMMANDS = {"tasks", "memory", "grants"}
CONTEXT_COMMANDS = {"new", "clear", "compact"}
COMMAND_TOOLS = {"memory": "memory_search", "tasks": "subagent_list"}


def can_manage_context(ctx: Context) -> bool:
    return not ctx.background and (ctx.access.account or (not ctx.group and ctx.channel.startswith("private:")))


def can_manage_dm(ctx: Context) -> bool:
    return bool(ctx.user_id and not ctx.group and not ctx.background and ctx.channel.startswith("private:"))


def permitted_command(ctx: Context, name: str, settings) -> bool:
    # 会话管理命令需要实际存在的私聊线程，其余命令复用工具授权。
    owner_private = ctx.owner and not ctx.group and not ctx.background
    if name == "access":
        return ctx.access.foreground and (ctx.owner or bool(ctx.user_id and ctx.channel_ref and ctx.user_tier == "admin"))
    if name == "permissions":
        return not ctx.background and (ctx.owner or bool(ctx.user_id))
    if name in PRIVATE_COMMANDS | {"mode"}:
        return owner_private
    if name in {"approve", "deny"}:
        return owner_private or can_manage_dm(ctx)
    if name in DM_COMMANDS:
        return can_manage_dm(ctx)
    tier = settings.tier_for(ctx.user_tier)
    if name in {"model", "models"}:
        return ctx.owner and not ctx.background or can_manage_dm(ctx) and bool(tier.allowed_models)
    if name in {"persona", "personas"}:
        return ctx.owner and not ctx.background or can_manage_dm(ctx) and bool(settings.public_personas)
    if name == "goal":
        return ctx.mode == "agent" and (owner_private or can_manage_dm(ctx) and tier.allow_goal)
    return True


def command_error(ctx, name, settings, argument=""):
    if not permitted_command(ctx, name, settings):
        if name == "access":
            return "commands.access.adminOnly"
        return "commands.dm.unavailable" if name in DM_COMMANDS else "commands.ownerPrivateOnly"
    if not can_manage_context(ctx):
        if name == "lang" and argument:
            return "commands.lang.owner_only"
        if name in CONTEXT_COMMANDS:
            return "commands.compact.unavailable" if name == "compact" else "commands.new.unavailable"
    return None


def visible(ctx, name, settings, registry):
    if command_error(ctx, name, settings):
        return False
    if target := COMMAND_TOOLS.get(name):
        tool = registry.tools.get(target)
        return tool is not None and registry.permissions.decision(ctx, tool) != "deny"
    return True


async def authorize(ctx, name, argument, settings, registry):
    if error := command_error(ctx, name, settings, argument):
        raise PublicError(error)
    if target := COMMAND_TOOLS.get(name):
        tool = registry.tools.get(target)
        if tool is None:
            raise PublicError("tools.missing")
        await registry.permissions.check(ctx, tool, {})


async def manage_access(runtime, ctx: Context, argument: str) -> str:
    parts = argument.split()
    if not parts:
        return t("commands.help.syntax.access")
    if len(parts) != 3 or parts[2] not in {"on", "off", "inherit"}:
        raise PublicError("commands.help.syntax.access")
    user, key, action = parts
    tools = runtime.registry.tools
    from shiritaibot.config import COMPUTER_SCOPES

    virtual = {*OPERATION_GRANTS, *COMPUTER_SCOPES, "memory_forget:personal", "memory_forget:team"}
    if key not in tools and key not in virtual and key not in {tool.category for tool in tools.values()}:
        raise PublicError("commands.help.syntax.access")
    await runtime.store.dm.set_user_grant(ctx, user, key, action)
    await runtime.cancel_user_turns(user)
    return t("commands.access.saved", user=user, tool=key, action=action)
