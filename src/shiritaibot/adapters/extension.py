"""Bind an external transport to the host's identity, hook and outbox services."""

from __future__ import annotations

import base64
import re
from dataclasses import replace
from typing import TYPE_CHECKING

from shiritaibot.adapters.dm import link_reply, register_dm, thread_context
from shiritaibot.adapters.drivers import AdapterDriver
from shiritaibot.agent.commands import builtin_slash, slash_command
from shiritaibot.api.adapter import (
    EVENT_SCHEMA,
    Adapter,
    AdapterEvent,
    AdapterNotice,
    Delivery,
    GroupJoined,
    IncomingMessage,
    Transport,
)
from shiritaibot.api.event import MessageEvent
from shiritaibot.config import AdapterConfig
from shiritaibot.core import Context, ExternalEvent, now
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import get_logger
from shiritaibot.i18n import Text, use_locale

if TYPE_CHECKING:
    from .hub import AdapterHub


def extension_driver(hub: AdapterHub, adapter: Adapter) -> AdapterDriver:
    if not re.fullmatch(r"ext_[a-z][a-z0-9_]{0,58}", adapter.name) or adapter.text_limit < 1:
        raise ValueError("Invalid adapter name or text limit")

    def connect(cfg: AdapterConfig):
        async def receive(event: AdapterEvent) -> None:
            if hub.instances.get(cfg.id) is not bot:
                return
            current = next((a for a in hub.config.value.adapters if a.id == cfg.id), None)
            if current != cfg or not cfg.enabled:
                return
            data = EVENT_SCHEMA.validate_python(event)
            if isinstance(data, IncomingMessage):
                await receive_message(hub, adapter, cfg, data)
            elif isinstance(data, GroupJoined):
                if hub.on_group_join:
                    await hub.on_group_join(cfg, bot, data.group_id)
            elif isinstance(data, AdapterNotice) and hub.emit:
                await hub.emit(ExternalEvent(
                    source=adapter.name, kind=data.topic, title=data.title,
                    dedup_key=f"{adapter.name}:{cfg.id}:{data.event_id}", payload=data.payload,
                ))

        bot = adapter.connect(cfg, receive)
        return bot

    def matches(channel: str) -> bool:
        return channel.split(":", 2)[2].startswith(adapter.name + "/")

    async def valid(bot, channel, row):
        kind, instance, target = channel.split(":", 2)
        cfg = next((a for a in hub.config.value.adapters if a.id == instance), None)
        if not cfg or not cfg.enabled or cfg.type != adapter.name:
            return False
        peer = target.partition("/")[2]
        if not re.fullmatch(r"[a-zA-Z0-9_.@-]{1,128}", peer):
            return False
        settings = hub.config.value
        if kind == "group":
            return settings.access.group_allowed(cfg, peer)
        return settings.dm_allowed(cfg, peer)

    async def deliver(bot: Transport, row: dict, kind: str, target: str):
        if kind not in ("private", "group"):
            raise ValueError("Invalid delivery kind")
        row["status"] = "uncertain"
        await hub.store.put("outbox", row["id"], row, row["scope"])
        try:
            receipt = await bot.send(Delivery(
                row["id"], kind, target.partition("/")[2], row.get("caption", row["text"]),
                image=base64.b64decode(row["image"]) if row.get("image") else None,
                file=base64.b64decode(row["file"]) if row.get("file") else None,
                filename=row.get("media_name", ""),
            ))
            if not receipt:
                raise ValueError("Missing delivery receipt")
        except Exception as exc:
            get_logger(adapter.name).warning(Text("adapters.log.unconfirmed", reason=describe_error(exc)))
        else:
            row.update(status="sent", receipt={"message_id": receipt})
            if row.get("identity_notice"):
                row["text"] = "[identity]"
            row.pop("image", None)
            row.pop("file", None)
            await hub.store.put("outbox", row["id"], row, row["scope"])
            await hub.record_sent_group(adapter.name, row, kind, enabled=hub.config.value.group_context.enabled)
        if row.get("heartflow") and hub.heartflow:
            hub.heartflow.settled(row["scope"], row)

    return AdapterDriver(
        adapter.name, connect, deliver, matches=matches, valid=valid,
        hints=adapter.hints, stream=adapter.stream, text_limit=adapter.text_limit,
    )


async def receive_message(
    hub: AdapterHub, adapter: Adapter, cfg: AdapterConfig, incoming: IncomingMessage,
) -> None:
    assert hub.runtime is not None
    settings = hub.config.value
    actor, group = incoming.sender_id, incoming.group_id
    if settings.access.ignored(cfg, actor):
        return
    if group and not settings.access.group_allowed(cfg, group):
        return
    if not group and not settings.dm_allowed(cfg, actor):
        return
    channel = cfg.session(group or actor, group=bool(group))
    dedup = f"{channel}:{incoming.message_id}"
    if not await hub.store.execute(
        "INSERT OR IGNORE INTO seen_messages VALUES(?,?)",
        (dedup, now().timestamp()),
    ):
        return
    identity, _ = await register_dm(
        hub.store, settings, cfg, actor, incoming.sender_name, group=group or "",
    )
    ctx = thread_context(Context(
        channel, actor, "agent" if actor == cfg.owner_id and not group else "chat",
        owner=actor == cfg.owner_id, group=bool(group), channel_ref=channel,
        actor_name=incoming.sender_name, channel_capabilities=adapter.group if group else adapter.direct,
    ), identity)
    if not settings.adapter_context_valid(ctx):
        return
    ctx = replace(ctx, memory_profile=settings.context_memory(ctx))
    locale, _ = await hub.runtime.session_locale(ctx.session)
    with use_locale(locale):
        summary = incoming.text.strip()
        text = settings.strip_wake_prefix(summary, keywords=cfg.wake_keywords)
        keyword = text != summary
        # A configured wake word can itself be "/" or a menu number.
        for candidate in (summary, text) if keyword else (text,):
            if (answer := await link_reply(hub.dm, ctx, candidate)) is not None:
                await hub.enqueue(ctx.session, answer, decorate=False)
                return
            if not group and hub.permissions is not None:
                if await hub.permissions.menu.reply(ctx.channel, candidate, approver=ctx):
                    return
        wake = incoming.mentioned or keyword or (not group and not settings.private_require_keyword)
        if group and summary and settings.group_context_enabled(ctx.session):
            group_seq = await hub.store.record_group(
                ctx.session, dedup, actor, incoming.sender_name or actor, summary, wake,
                memory_profile=ctx.memory_profile,
            )
            if group_seq:
                ctx = replace(ctx, group_input_seqs=(group_seq,))
        # A slash-prefixed wake word may also be part of a real command.
        slash_prefix = keyword and summary.startswith("/")
        if slash_prefix and builtin_slash(summary):
            text = summary
        direct_slash = not wake and text.startswith("/") and (not group or not settings.group_command_require_wake)
        command = direct_slash and slash_command(text)
        event = MessageEvent(
            ctx.session, text, actor, sender_name=incoming.sender_name, platform=adapter.name,
            adapter=cfg.id, group_id=group or "", message_id=incoming.message_id,
            is_owner=ctx.owner, is_wake=wake or command, segments=incoming.segments, raw=incoming.raw,
            user_id=ctx.user_id, user_tier=ctx.user_tier, channel_ref=channel,
            user_grants=ctx.user_grants.copy(), user_autonomy=ctx.user_autonomy.copy(),
            user_name=ctx.user_name, verified_owner=ctx.verified_owner,
        )
        if hub.hooks:
            original = replace(event, text=summary) if slash_prefix and text != summary else event
            if observer := getattr(hub.hooks, 'watch_message', None):
                await observer(original)
            if original is not event and await hub.hooks.dispatch_command(original):
                return
            # Plugins can own aliases outside the host command grammar. On a miss,
            # keep the original passive event for ordinary message listeners.
            if direct_slash and not command:
                if await hub.hooks.dispatch_command(replace(event, is_wake=True)):
                    return
            dispatch = hub.hooks.dispatch_command if command else hub.hooks.dispatch
            if await dispatch(event):
                return
        if text and (wake or (direct_slash and builtin_slash(text))):
            await hub.runtime.submit(ctx, text)
