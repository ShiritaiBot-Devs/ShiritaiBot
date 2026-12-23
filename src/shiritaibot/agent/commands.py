"""Command recognition and the host's dispatch boundary."""

import re
from typing import Any, Protocol

from shiritaibot.agent.help_menu import render_help_menu as render_help_menu
from shiritaibot.core import Context


class CommandHandler(Protocol):
    async def __call__(self, runtime: Any, ctx: Context, text: str) -> str: ...


COMMANDS = {
    "help": "commands.help.description",
    "id": "commands.id.description",
    "link": "identity.description",
    "status": "commands.status.description",
    "usage": "commands.usage.description",
    "context": "commands.context.description",
    "compact": "commands.compact.description",
    "models": "commands.models.description",
    "model": "commands.model.description",
    "personas": "commands.personas.description",
    "persona": "commands.persona.description",
    # Values may be catalog keys; visible_builtin_commands renders them (docs/I18N.md).
    "lang": "commands.lang.description",
    "new": "commands.new.description",
    "sessions": "commands.dm.list",
    "switch": "commands.dm.switch",
    "rename": "commands.dm.rename",
    "archive": "commands.dm.archive",
    "delete": "commands.dm.delete",
    "clear": "commands.clear.description",
    "stop": "commands.stop.description",
    "goal": "commands.goal.description",
    "tools": "commands.tools.description",
    "permissions": "commands.permissions.description",
    "access": "commands.access.description",
    "mode": "commands.mode.description",
    "tasks": "commands.tasks.description",
    "memory": "commands.memory.description",
    "approve": "commands.approve.description",
    "deny": "commands.deny.description",
    "grants": "commands.grants.description",
}


ALIASES = {"cancel": "stop", "reset": "clear", "s": "sessions", "sw": "switch", "permission": "permissions"}
BUILTIN_COMMANDS = frozenset({*COMMANDS, *ALIASES})
COMMAND_GROUPS = {
    "builtin:session": ("commands.sections.session", ("help", "id", "link", "status", "usage", "context", "compact", "new", "sessions", "switch", "rename", "clear", "archive", "delete", "stop", "mode", "lang", "goal")),
    "builtin:models": ("commands.sections.models", ("models", "model", "personas", "persona")),
    "builtin:tools": ("commands.sections.tools", ("tools", "permissions", "access", "approve", "deny", "grants")),
    "builtin:memory": ("commands.sections.memory", ("memory", "tasks")),
}


def slash_command(text: str, *, builtin_only: bool = False) -> bool:
    """A question like /stop怎么用 is prose. Plugins match their own exact aliases."""
    if not text.startswith("/"):
        return False
    parts = text[1:].split(maxsplit=1)
    if not parts:
        return not builtin_only  # A bare slash opens help in an active chat.
    name = parts[0].lower()
    if name in {"stop", "cancel", "clear", "reset"} and len(parts) > 1:
        return False
    return name in BUILTIN_COMMANDS if builtin_only else bool(re.fullmatch(r"[a-z0-9_-]+", name))


def builtin_slash(text: str) -> bool:
    return slash_command(text, builtin_only=True)


async def cancel_web_queue(runtime, ctx):
    if ctx.owner and ctx.capabilities.persistent_inbox:
        await runtime.store.cancel_web_queue(ctx.session)


async def command(runtime, ctx, text):
    """Compatibility entry point for direct callers with a permissions service."""
    return await runtime.registry.permissions.command_handler(runtime, ctx, text)
