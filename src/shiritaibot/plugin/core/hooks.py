"""Dispatch of v2 plugin handlers: commands, message listeners and pipeline hooks.

Handlers run in the host process without the per-plugin reload lock, so a slow tool call
never blocks message hooks; a handler whose plugin was reloaded or stopped is skipped.
Failures and timeouts are logged and never break the pipeline that called the hook.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import itertools
import re
import shlex
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from shiritaibot.agent.commands import BUILTIN_COMMANDS, builtin_slash
from shiritaibot.api.event import (
    MessageEvent,
    MessageResult,
    OutgoingMessage,
    ProactiveEvent,
    ProactiveOutcome,
    Triage,
)
from shiritaibot.api.hook import FILTERS, HANDLERS, MessageType, Names, Permission, Platform
from shiritaibot.config import is_feishu_session, is_qq_official_session
from shiritaibot.core import Context, PublicError, uid
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import brief, describe_session, get_logger
from shiritaibot.core.media import Media, current_plugin_dir, load, media_label
from shiritaibot.i18n import Text, plugin_label, t

log = get_logger("plugins.log.hooksSource")

HOOK_TIMEOUT = 10
LISTENER_TIMEOUT = 30
PROACTIVE_TIMEOUT = 30
COMMAND_TIMEOUT = 600
# Control words in either language.
CONTROL = re.compile(r"(停|取消|stop|cancel|(同意|拒绝|approve|deny)\s+[a-f0-9]{10})", re.I)  # i18n: ok


class UsageError(ValueError):
    pass


async def load_result(result: MessageResult, root: Path | None = None) -> Media | None:
    """The picture or file of a reply, read from the data folder of the plugin sending it.

    The folder always comes from the host: ``root`` for ``Context.send_message``, else the
    plugin whose handler is running. A result made for another folder is refused."""
    if not result.is_media:
        return None
    folder = root if root is not None else current_plugin_dir.get()
    if folder is None or result.path is None:
        raise PublicError("plugins.media.noPlugin")
    if result.root is not None and Path(result.root) != Path(folder):
        raise PublicError("plugins.media.outside")
    return await load(result.kind, result.path, folder, result.name)


def media_info(media: Media, caption: str) -> dict:
    """WebUI reference to a stored picture or file (``chat_media`` record)."""
    return {
        "id": media.key, "kind": media.kind, "name": media.name,
        "mime": media.mime, "size": media.size, "caption": caption,
    }


@dataclass(eq=False)
class Handler:
    plugin: str
    owner: object  # The plugin instance; stale once the plugin is reloaded.
    kind: str
    name: str  # Method name, for logs and the plugin listing.
    func: Callable
    priority: int
    order: int
    options: dict
    path: tuple[Names, ...] = ()
    types: MessageType = MessageType.ALL
    platforms: Platform = Platform.ALL
    permission: Permission = Permission.EVERYONE
    regex: re.Pattern | None = None
    description: str | Text = ""

    @property
    def command(self) -> str:
        return "/" + " ".join(names.primary for names in self.path)


def builtin_control(text: str) -> bool:
    """Built-in commands and approval words always reach the host untouched."""
    text = text.strip()
    return bool(CONTROL.fullmatch(text)) or builtin_slash(text)


def _hints(func: Callable) -> dict:
    try:
        return inspect.get_annotations(func, eval_str=True)
    except Exception:
        return {}


def _convert(token: str, hint) -> Any:
    if hint is bool:
        lowered = token.lower()
        if lowered in {"1", "true", "yes", "on", "是", "开"}:  # i18n: ok
            return True
        if lowered in {"0", "false", "no", "off", "否", "关"}:  # i18n: ok
            return False
        raise ValueError(token)
    if hint in (int, float):
        return hint(token)
    return token


def command_params(func: Callable) -> list[inspect.Parameter]:
    return list(inspect.signature(func).parameters.values())[1:]  # After ``event``.


def usage(handler: Handler) -> str:
    parts = [handler.command]
    hints = _hints(handler.func)
    for param in command_params(handler.func):
        if param.kind is param.VAR_POSITIONAL:
            parts.append(f"[{param.name}...]")
        elif param.kind is param.POSITIONAL_OR_KEYWORD:
            hint = hints.get(param.name)
            label = param.name + (f":{hint.__name__}" if hint in (int, float, bool) else "")
            parts.append(f"<{label}>" if param.default is param.empty else f"[{label}]")
    return " ".join(parts)


def bind_arguments(func: Callable, text: str) -> list:
    """Positional values for ``func(event, *values)`` from the text after the command."""
    try:
        tokens = shlex.split(text)
    except ValueError:
        tokens = text.split()
    hints = _hints(func)
    params = command_params(func)
    positional = [p for p in params if p.kind is p.POSITIONAL_OR_KEYWORD]
    greedy = not any(p.kind is p.VAR_POSITIONAL for p in params)
    values: list = []
    for index, param in enumerate(params):
        hint = hints.get(param.name, str)
        if param.kind is param.VAR_POSITIONAL:
            values.extend(_convert(token, hint) for token in tokens[index:])
            break
        if param.kind is not param.POSITIONAL_OR_KEYWORD:
            break
        if index >= len(tokens):
            if param.default is param.empty:
                raise UsageError(param.name)
            break
        if greedy and param is positional[-1] and hint is str and len(tokens) > index + 1:
            values.append(" ".join(tokens[index:]))  # The last text parameter takes the rest.
            break
        try:
            values.append(_convert(tokens[index], hint))
        except ValueError:
            raise UsageError(param.name) from None
    return values


def collect(
    plugin: str, instance: object, counter: Callable[[], int], directory: Path | None = None
) -> list[Handler]:
    """Handlers declared with ``hook`` decorators on the plugin class (subclasses override).

    A command docstring whose first line is a key of the plugin's ``locales/`` (in
    ``directory``) is shown translated."""
    members: dict[str, Any] = {}
    for klass in reversed(type(instance).__mro__):
        for name, value in vars(klass).items():
            function = getattr(value, "__func__", value)
            if callable(function) and HANDLERS in getattr(function, "__dict__", {}):
                members[name] = function
            else:
                members.pop(name, None)
    result = []
    for name, function in members.items():
        registrations = function.__dict__[HANDLERS]
        filters = function.__dict__.get(FILTERS, {})
        # message_type / regex stacked on a command narrow it instead of adding a listener.
        has_command = any(r.kind == "command" for r in registrations)
        bound = getattr(instance, name)
        for registration in registrations:
            if registration.kind == "message" and has_command:
                continue
            result.append(
                Handler(
                    plugin=plugin,
                    owner=instance,
                    kind=registration.kind,
                    name=name,
                    func=bound,
                    priority=registration.priority,
                    order=counter(),
                    options=registration.options,
                    path=registration.options.get("path", ()),
                    types=filters.get("types", MessageType.ALL),
                    platforms=filters.get("platforms", Platform.ALL),
                    permission=filters.get("permission", Permission.EVERYONE),
                    regex=filters.get("regex"),
                    description=plugin_label(directory, (inspect.getdoc(function) or "").split("\n", 1)[0]),
                )
            )
    return result


class HookBus:
    def __init__(self, store, alive: Callable[[Handler], bool]):
        self.full_access: Callable[[Context], bool] | None = None
        self.watch_message: Callable[[MessageEvent], Awaitable[None]] | None = None
        self.store = store
        self.alive = alive
        self.handlers: dict[str, list[Handler]] = {}
        self.tasks: set[asyncio.Task] = set()
        self.counter = itertools.count().__next__
        # (session, text, media=None): set by the plugin manager to the adapter send queue.
        self.send: Callable[..., Awaitable[None]] | None = None

    # Registry -----------------------------------------------------------------------

    def set(self, plugin: str, handlers: list[Handler]) -> None:
        self.handlers[plugin] = [h for h in handlers if h.kind != "llm_tool"]

    def remove(self, plugin: str) -> None:
        self.handlers.pop(plugin, None)

    def of(self, kind: str) -> list[Handler]:
        found = [h for hs in self.handlers.values() for h in hs if h.kind == kind]
        return sorted((h for h in found if self.alive(h)), key=lambda h: (-h.priority, h.order))

    def has(self, kind: str) -> bool:
        return any(h.kind == kind for hs in self.handlers.values() for h in hs)

    def command_conflicts(self, plugin: str, handlers: list[Handler]) -> list[str]:
        others = {
            name
            for key, hs in self.handlers.items()
            if key != plugin
            for h in hs
            if h.kind == "command"
            for name in h.path[0]
        }
        clashes = set()
        for handler in handlers:
            if handler.kind == "command":
                clashes |= handler.path[0] & (BUILTIN_COMMANDS | others)
        return sorted(clashes)

    def commands_for_context(self, ctx: Context) -> list[Handler]:
        platform = "qq"
        if ctx.session.startswith("web:"):
            platform = "web"
        elif is_feishu_session(ctx.channel):
            platform = "feishu"
        elif is_qq_official_session(ctx.channel):
            platform = "qq_official"
        elif ctx.background:
            return []
        return self.available_commands(
            platform, group=ctx.group, owner=ctx.owner, tier=ctx.user_tier,
            full_access=self.full_access(ctx) if self.full_access else ctx.full_access,
        )

    def command_access(self, event: MessageEvent) -> bool:
        # 插件命令可能早于 Agent 分发。复用同一个会话解析器，保留真实发送人。
        if self.full_access is None:
            return False
        return self.full_access(Context(
            event.session, event.sender_id, owner=event.is_owner, group=event.is_group,
            user_id=event.user_id, user_tier=event.user_tier, channel_ref=event.channel_ref,
            user_grants=event.user_grants, user_autonomy=event.user_autonomy,
            user_name=event.user_name, verified_owner=event.verified_owner,
        ))

    def describe(self, plugin: str) -> tuple[list[dict], list[dict]]:
        """(commands, hooks) of a plugin for the WebUI listing."""
        commands, hooks = [], []
        for handler in self.handlers.get(plugin, []):
            if handler.kind == "command":
                commands.append(
                    {
                        "command": usage(handler),
                        "description": t(handler.description),
                        "owner_only": handler.permission is Permission.OWNER,
                    }
                )
            else:
                hooks.append(
                    {"event": handler.kind, "handler": handler.name, "priority": handler.priority}
                )
        return commands, hooks

    # Invocation ---------------------------------------------------------------------

    def spawn(self, work: Awaitable) -> None:
        task = asyncio.ensure_future(work)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _failed(self, handler: Handler, exc: BaseException) -> None:
        what = t("plugins.hooks.timeout") if isinstance(exc, TimeoutError) else t("plugins.hooks.failed", name=describe_error(exc))
        log.warning(
            Text("plugins.log.handler", plugin=handler.plugin, kind=handler.kind, name=handler.name, what=what),
            exc=None if isinstance(exc, (TimeoutError, PublicError)) else exc,
        )
        await self.store.activity(
            "plugin.hook_failed", f"{handler.plugin}.{handler.name}: {describe_error(exc)}"
        )

    async def invoke(self, handler: Handler, seconds: float, *args) -> bool:
        if not self.alive(handler):
            return False
        try:
            async with asyncio.timeout(seconds):
                result = handler.func(*args)
                if inspect.isawaitable(result):
                    await result
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._failed(handler, exc)
            return False

    async def call(self, kind: str, *args, seconds: float = HOOK_TIMEOUT) -> None:
        for handler in self.of(kind):
            await self.invoke(handler, seconds, *args)

    # Messages -----------------------------------------------------------------------

    @staticmethod
    def matches_channel(handler: Handler, platform: str, *, group: bool) -> bool:
        kind = MessageType.GROUP if group else MessageType.PRIVATE
        channel = {
            "qq": Platform.QQ,
            "qq_official": Platform.QQ,
            "web": Platform.WEB,
            "feishu": Platform.FEISHU,
        }.get(platform, Platform(0))
        return bool(kind & handler.types) and bool(channel & handler.platforms)

    def matches(self, handler: Handler, event: MessageEvent) -> bool:
        return self.matches_channel(handler, event.platform, group=event.is_group)

    @staticmethod
    def permitted(permission: Permission, *, group: bool, owner: bool, tier: str) -> bool:
        return (
            owner or permission is Permission.EVERYONE
            or not group and permission is Permission.DM_USER
            or not group and permission is Permission.TRUSTED and tier in {"trusted", "maintainer", "admin"}
        )

    def available_commands(
        self, platform: str, *, group: bool, owner: bool, tier: str = "", full_access: bool = False,
    ) -> list[Handler]:
        return [
            h
            for h in self.of("command")
            if self.matches_channel(h, platform, group=group)
            and (full_access or self.permitted(h.permission, group=group, owner=owner, tier=tier))
        ]

    def match_command(self, text: str) -> tuple[Handler, str] | None:
        tokens = text[1:].split()
        best = None
        for handler in self.of("command"):
            path = handler.path
            if len(tokens) >= len(path) and all(tokens[i] in path[i] for i in range(len(path))):
                if best is None or len(path) > len(best.path):
                    best = handler
        if best is None:
            return None
        parts = text[1:].split(maxsplit=len(best.path))
        return best, parts[len(best.path)] if len(parts) > len(best.path) else ""

    def group_help(self, text: str, event: MessageEvent) -> str:
        tokens = text[1:].split()
        lines = [
            f"{usage(h)} — {t(h.description)}" if h.description else usage(h)
            for h in self.available_commands(
                event.platform, group=event.is_group, owner=event.is_owner,
                tier=event.user_tier, full_access=self.command_access(event),
            )
            if tokens
            and len(h.path) > 1
            and tokens[0] in h.path[0]
        ]
        return t("plugins.hooks.subcommands") + "\n".join(lines) if lines else ""

    async def emit_result(self, event: MessageEvent, item: Any) -> None:
        if item is None:
            return
        await event.send(item if isinstance(item, MessageResult) else str(item))

    async def run_handler(self, handler: Handler, event: MessageEvent, args: list) -> None:
        # Pictures and files may only come from this plugin's data folder.
        token = current_plugin_dir.set(getattr(handler.owner, "data_dir", None))
        try:
            result = handler.func(event, *args)
            if inspect.isasyncgen(result):
                async for item in result:
                    await self.emit_result(event, item)
            else:
                if inspect.isawaitable(result):
                    result = await result
                await self.emit_result(event, result)
        finally:
            current_plugin_dir.reset(token)

    async def run_command(self, handler: Handler, event: MessageEvent, args: list) -> None:
        if not self.alive(handler):
            return
        try:
            async with asyncio.timeout(COMMAND_TIMEOUT):
                await self.run_handler(handler, event, args)
        except asyncio.CancelledError:
            raise
        except PublicError as exc:
            await event.send(str(exc))
        except Exception as exc:
            await self._failed(handler, exc)
            await event.send(t("plugins.hooks.commandFailed", name=describe_error(exc, endpoint=False)))

    def bind_sender(self, event: MessageEvent, record: str | None = None) -> None:
        async def sender(result: MessageResult | str) -> None:
            if not isinstance(result, MessageResult):
                result = MessageResult(str(result))
            media = await load_result(result)
            await self.publish(
                event.session, result.text, media, turn=record,
                require_turn=bool(record) and event.platform == "web",
            )

        event._sender = sender

    async def publish(
        self, session: str, text: str, media: Media | None = None, *,
        turn: str | None = None, require_turn: bool = False,
    ) -> bool:
        """Send a plugin's message: send hooks first, then history and delivery for the
        accepted message only. A command reply is recorded under its ``turn``; any other
        web message gets a turn of its own, so the WebUI shows it exactly once. With
        ``require_turn``, a reply whose chat was deleted meanwhile is dropped."""
        if self.send is None:
            raise RuntimeError("plugin send queue is not available")
        decorated = await self.decorate(session, text, media)
        if decorated is None:
            return False
        web = session.startswith("web:")
        if web and turn is None:
            turn = uid()
        if media is not None and web:
            # Stored before the history row, so the WebUI never sees a reference first.
            await self.store.put("chat_media", media.key, {
                "kind": media.kind, "name": media.name, "mime": media.mime,
                "data": base64.b64encode(media.data).decode("ascii"),
            }, session)
        if turn is not None:
            message = {
                "role": "assistant",
                "content": decorated if media is None else media_label(decorated, media),
                "_command": True,
            }
            if media is not None and web:
                message["_media"] = media_info(media, decorated)
            if await self.store.append(session, turn, message, require_turn=require_turn) is None and require_turn:
                if media is not None and web:
                    await self.store.delete("chat_media", media.key)
                return False
        await self.send(session, decorated, media=media, decorated=True)
        return True

    async def dispatch_command(self, event: MessageEvent) -> bool:
        """Handle a registered command or command group without invoking listeners."""
        if event.text.startswith("/") and not builtin_control(event.text):
            found = self.match_command(event.text)
            if found and self.matches(found[0], event):
                handler, rest = found
                turn = uid()
                await self.store.append(
                    event.session,
                    turn,
                    {
                        "role": "user",
                        "content": event.text,
                        "_command": True,
                        **(
                            {"_client_ids": [event.message_id]}
                            if event.platform == "web" and event.message_id
                            else {}
                        ),
                    },
                )
                self.bind_sender(event, turn)
                event.stop_event()
                log.log(
                    Text("plugins.log.command", value=t("plugins.hooks.owner") if event.is_owner else event.sender_id, brief=brief(event.text, 80), plugin=handler.plugin)
                )
                if not self.command_access(event) and not self.permitted(
                    handler.permission, group=event.is_group, owner=event.is_owner, tier=event.user_tier,
                ):
                    await event.send(t("plugins.hooks.ownerOnly"))
                    return True
                try:
                    args = bind_arguments(handler.func, rest)
                except UsageError:
                    await event.send(t("plugins.hooks.usage") + usage(handler))
                    return True
                # Commands may run long; the adapter keeps receiving meanwhile.
                self.spawn(self.run_command(handler, event, args))
                return True
            if found is None and (help_text := self.group_help(event.text, event)):
                self.bind_sender(event)
                await event.send(help_text)
                event.stop_event()
                return True
        return False

    async def dispatch(self, event: MessageEvent) -> bool:
        """Run plugin commands and listeners; True when the message must not reach the model."""
        if builtin_control(event.text):
            return False
        if event.is_wake and await self.dispatch_command(event):
            return True
        self.bind_sender(event)
        for handler in self.of("message"):
            if not self.matches(handler, event):
                continue
            if not self.permitted(handler.permission, group=event.is_group, owner=event.is_owner, tier=event.user_tier):
                continue
            if handler.regex is not None and not handler.regex.search(event.text):
                continue
            if not self.alive(handler):
                continue
            try:
                async with asyncio.timeout(LISTENER_TIMEOUT):
                    await self.run_handler(handler, event, [])
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._failed(handler, exc)
            if event.is_stopped:
                log.debug(Text("plugins.log.intercepted", plugin=handler.plugin, brief=brief(event.text, 60)))
                return True
        return False

    # Outgoing messages ----------------------------------------------------------------

    async def decorate(self, session: str, text: str, media: Media | None = None) -> str | None:
        """Text (a caption when ``media`` is set) after on_decorating_result hooks; None when
        a hook cancelled the message. An empty caption keeps the picture or file."""
        handlers = self.of("decorating_result")
        if not handlers:
            return text
        message = OutgoingMessage(session, text, media=media)
        for handler in handlers:
            before = message.text
            await self.invoke(handler, HOOK_TIMEOUT, message)
            if not isinstance(message.text, str):
                message.text = before
            message.media = media  # Read-only: hooks cannot swap the payload.
            if message.cancelled:
                log.debug(Text("plugins.log.sendCancelled", plugin=handler.plugin, session=describe_session(session, self.store)))
                return None
        if media is not None:
            return message.text
        return message.text if message.text.strip() else None

    def sent(self, session: str, text: str, media: Media | None = None) -> None:
        if self.has("after_message_sent"):
            self.spawn(self.call("after_message_sent", OutgoingMessage(session, text, media=media)))

    # Proactive engine -----------------------------------------------------------------

    @staticmethod
    def view(key: str, event: dict, protected: bool) -> ProactiveEvent:
        return ProactiveEvent(
            id=key,
            source=event["source"],
            kind=event["kind"],
            title=event["title"],
            payload=deepcopy(event.get("payload") or {}),
            urgency=event.get("urgency", "normal"),
            occurred_at=str(event.get("occurred_at", "")),
            actors=deepcopy(event.get("actors") or []),
            protected=protected,
        )

    async def proactive_event(self, view: ProactiveEvent) -> ProactiveEvent:
        protected = view.protected
        for handler in self.of("proactive_event"):
            await self.invoke(handler, PROACTIVE_TIMEOUT, view)
            if view.dropped:
                if protected:
                    log.warning(Text("plugins.log.ownerEventKept", plugin=handler.plugin))
                    view.dropped, view.drop_reason = False, ""
                else:
                    view.drop_reason = view.drop_reason or t("plugins.hooks.droppedBy", plugin=handler.plugin)
                    break
        return view

    async def proactive_judged(self, view: ProactiveEvent, decision):
        """The Decision after on_proactive_judged hooks; invalid edits are reverted per plugin."""
        handlers = self.of("proactive_judged")
        if not handlers:
            return decision
        for handler in handlers:
            triage = Triage(
                importance=decision.importance,
                decision=decision.decision,
                message=decision.message,
                reason=decision.reason,
                prepare=decision.prepare,
            )
            if not await self.invoke(handler, PROACTIVE_TIMEOUT, view, triage):
                continue
            try:
                decision = type(decision).model_validate(
                    {
                        **decision.model_dump(),
                        "importance": triage.importance,
                        "decision": triage.decision,
                        "message": triage.message,
                        "reason": triage.reason,
                        "prepare": triage.prepare,
                    }
                )
            except ValueError:
                log.warning(Text("plugins.log.triageInvalid", plugin=handler.plugin))
        return decision

    async def proactive_done(self, view: ProactiveEvent, outcome: ProactiveOutcome):
        for handler in self.of("proactive_done"):
            before = (outcome.notify, outcome.message, outcome.reason)
            if not await self.invoke(handler, PROACTIVE_TIMEOUT, view, outcome):
                outcome.notify, outcome.message, outcome.reason = before
                continue
            if (
                not isinstance(outcome.notify, bool)
                or not isinstance(outcome.message, str)
                or not 1 <= len(outcome.message.strip()) <= 4000
                or not isinstance(outcome.reason, str)
                or not 1 <= len(outcome.reason.strip()) <= 2000
            ):
                log.warning(Text("plugins.log.verdictInvalid", plugin=handler.plugin))
                outcome.notify, outcome.message, outcome.reason = before
            if outcome.forced and not outcome.notify:
                log.warning(Text("plugins.log.notifyKept", plugin=handler.plugin))
                outcome.notify = True
        return outcome

    async def close(self) -> None:
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
