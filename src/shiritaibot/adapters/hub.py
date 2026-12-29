from __future__ import annotations

import asyncio
import base64
import random
import re
from collections import deque
from typing import TYPE_CHECKING, Any, Awaitable, Callable
from zoneinfo import ZoneInfo

from shiritaibot.adapters.dm import link_reply, register_dm, rejection_text, thread_context
from shiritaibot.adapters.drivers import AdapterDriver, builtin_drivers
from shiritaibot.adapters.extension import extension_driver
from shiritaibot.adapters.feishu import Feishu
from shiritaibot.adapters.feishu_transport import FeishuSendError
from shiritaibot.adapters.onebot11 import (
    ALLOW_WORDS,
    STOP_WORDS,
    OneBot,
    OneBotActionError,
    OneBotNotConnected,
    approval_reply,
    describe,
    expand_forwards,
    file_ref,
    forward_node,
    mentions_bot,
    onebot_session,
    qq_download_url,
    segments,
)
from shiritaibot.adapters.qq_official import (
    OPEN_ID,
    PASSIVE_LIMIT_CODE,
    QQMessage,
    QQOfficial,
    QQOfficialSendError,
    QQReplyStream,
)
from shiritaibot.agent.commands import (
    builtin_slash,
    slash_command,
)
from shiritaibot.api.adapter import Adapter
from shiritaibot.api.channel import ChannelHints, ReplyStream
from shiritaibot.api.event import MessageEvent
from shiritaibot.commands import collaboration_text, identity_text
from shiritaibot.config import AdapterConfig
from shiritaibot.core import (
    DIRECT_CHAT,
    GROUP_CHAT,
    Actor,
    ApprovalPort,
    Context,
    ExternalEvent,
    PublicError,
    ReplyAnchor,
    RuntimePort,
    current_reply,
    current_reply_timing,
    fingerprint,
    handoff_message,
    now,
    uid,
)
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import brief, get_logger
from shiritaibot.core.media import Media, media_fallback, media_label
from shiritaibot.core.text import clean_outbound
from shiritaibot.i18n import Text, t, use_locale
from shiritaibot.meme.inject import MemeInjector
from shiritaibot.prompts import prompt as prompt_text

if TYPE_CHECKING:
    from shiritaibot.heartflow import Heartflow, Observation


from shiritaibot.adapters.voice import VoiceTranscriber, download_qq_audio, onebot_audio


def split_reply(text: str, separators: str) -> list[str]:
    """Keep punctuation with its clause, leaving repeated marks and numeric separators intact."""
    marks = set(separators.replace(r"\n", "\n"))
    parts = []
    start = 0
    for index, char in enumerate(text):
        if char not in marks:
            continue
        before, after = text[max(0, index - 1):index], text[index + 1:index + 2]
        if char != "\n" and char in (before, after):
            continue
        if char == "." and before.isascii() and before.isalnum() and after.isascii() and after.isalnum():
            continue
        if char == "," and before.isdigit() and after.isdigit():
            continue
        if part := text[start:index + 1].strip():
            parts.append(part)
        start = index + 1
    if tail := text[start:].strip():
        parts.append(tail)
    return parts


def reply_delay(cfg, output: str) -> float:
    timing = current_reply_timing.get()
    if timing.streaming:
        return 0
    if cfg.reply_delay_mode == "fixed":
        return cfg.reply_delay_seconds
    reading = timing.input_chars * 0.2 if timing.input_chars >= 10 else 0
    return reading + len(output) * 0.3


class AdapterHub:
    def __init__(self, config, vault, store, *, adapters: tuple[Adapter, ...] = ()):
        self.config, self.vault, self.store = config, vault, store
        self.dm = getattr(store, "dm", None)
        self.voice: VoiceTranscriber | None = None
        self.prefetch_image: Callable[[str, str, str], None] | None = None
        self.team: Any = None
        self.instances: dict[str, Any] = {}
        self.drivers: dict[str, AdapterDriver] = {}
        for driver in builtin_drivers(self):
            self.register(driver)
        for adapter in adapters:
            self.register(extension_driver(self, adapter))
        self.tasks: list[asyncio.Task] = []
        self.runtime: RuntimePort | None = None
        self.permissions: ApprovalPort | None = None
        # Friend / group requests become events so PE decides whether to tell the owner.
        self.emit: Callable[[ExternalEvent], Awaitable[str]] | None = None
        self.on_group_join: Callable[[AdapterConfig, object, str], Awaitable[None]] | None = None
        self.qq_reply_lock = asyncio.Lock()
        # shiritaibot.meme.MemeManager: collects group stickers, turns markers into stickers.
        self.memes: Any = None
        # shiritaibot.plugin.core.hooks.HookBus: plugin commands, listeners and send hooks.
        self.hooks: Any = None
        # Passive participation: last interject per session and a one-hour history.
        self.reject_until: dict[str, float] = {}
        self.interject_at: dict[str, float] = {}
        self.interject_log: dict[str, deque[float]] = {}
        self.heartflow: Heartflow | None = None

    async def sync_dm_directory(self) -> None:
        settings = self.config.value
        channels = {channel["id"] for channel in await self.store.query(
            "SELECT DISTINCT session AS id FROM messages WHERE session GLOB 'private:*' "
            "UNION SELECT id FROM records WHERE kind='session' AND id GLOB 'private:*'"
        )}
        for adapter in settings.adapters:
            actors = set(filter(None, [adapter.owner_id, *settings.access.rules(adapter).friends]))
            for channel in channels:
                if channel.startswith(f"private:{adapter.id}:"):
                    actor = channel.split(":", 2)[2].rsplit("/", 1)[-1]
                    if channel == adapter.session(actor):
                        actors.add(actor)
            for actor in actors:
                await register_dm(self.store, settings, adapter, actor, seen=False)

    def register(self, driver: AdapterDriver) -> None:
        if driver.name in self.drivers:
            raise ValueError(f"Duplicate adapter driver: {driver.name}")
        self.drivers[driver.name] = driver

    def validate(self, settings) -> None:
        for cfg in settings.adapters:
            if cfg.enabled and cfg.type not in self.drivers:
                raise ValueError(f"Unknown adapter driver: {cfg.type}")

    def driver_for(self, channel: str) -> AdapterDriver | None:
        parts = channel.split(":", 2)
        if len(parts) != 3 or parts[0] not in {"private", "group"}:
            return None
        cfg = next((a for a in self.config.value.adapters if a.id == parts[1]), None)
        # Persisted addresses with account bindings must never change transports.
        binding = next((d for d in self.drivers.values() if d.matches and d.matches(channel)), None)
        if cfg is None:
            return binding or (self.drivers.get("onebot11") if parts[2].isdecimal() else None)
        if parts[2].startswith("ext_") and "/" in parts[2] and not binding:
            return None
        driver = self.drivers.get(cfg.type)
        if binding or (driver and driver.matches):
            return driver if binding is driver else None
        return driver

    async def start(self) -> None:
        self.validate(self.config.value)
        instances = {
            cfg.id: self.drivers[cfg.type].connect(cfg)
            for cfg in self.config.value.adapters if cfg.enabled
        }
        self.instances.update(instances)
        for bot in instances.values():
            self.tasks.append(asyncio.create_task(bot.run()))
        self.tasks.append(asyncio.create_task(self.flush()))

    def diagnostics(self) -> dict[str, str]:
        return {
            key: diagnostic for key, bot in self.instances.items()
            if (diagnostic := getattr(bot, "diagnostic", ""))
        }

    async def close(self) -> None:
        if self.heartflow:
            await self.heartflow.reset()
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
        self.instances.clear()

    def _match_approval(self, text: str, approver: Context) -> tuple[bool, str, str] | None:
        """匹配审批回复并返回 (allow, key, feedback)；无待审批时不误吞不带 ID 的拒绝附言。"""
        match = approval_reply(text)
        if not match:
            return None
        allow = match[1].lower() in ALLOW_WORDS
        key = match[2] or ""
        feedback = "" if allow else (match[3] or "").strip()
        has_pending = getattr(self.permissions, "has_pending", None)
        if not key and feedback and callable(has_pending) and not has_pending(approver):
            return None
        return allow, key, feedback

    async def _identity_reply(self, cfg, session, user, target, group, name, union_id=""):
        text = identity_text(user, session)
        if self.dm is None or self.permissions is None:
            return text
        settings = self.config.value
        if group and not settings.access.group_allowed(cfg, target):
            return text
        if not group and not settings.dm_allowed(cfg, user):
            return text
        identity, _ = await register_dm(
            self.store, settings, cfg, user, name, group=target if group else "", union_id=union_id,
        )
        ctx = thread_context(Context(session, user, group=group, owner=not group and user == cfg.owner_id), identity)
        return text + "\n" + collaboration_text(self.permissions.context(ctx), settings)

    async def receive_qq_official(self, bot: QQOfficial, incoming: QQMessage) -> None:
        assert self.runtime is not None
        # Replies sent before the agent runs (approvals, plugin commands) use the chat's
        # /lang language, as the agent's own replies do.
        session = bot.config.session(incoming.target, group=incoming.group)
        identity = await self.store.dm.for_channel(session) if self.dm is not None and not incoming.group else {}
        locale, _ = await self.runtime.session_locale(identity.get("active_session", session))
        with use_locale(locale):
            await self._receive_qq_official(bot, incoming)

    async def _receive_qq_official(self, bot: QQOfficial, incoming: QQMessage) -> None:
        assert self.runtime is not None and self.permissions is not None
        cfg, settings = bot.config, self.config.value
        group, target, user = incoming.group, incoming.target, incoming.user
        session = cfg.session(target, group=group)
        if settings.access.ignored(cfg, user):
            return
        dedup = f"qqofficial:{cfg.app_id}:{incoming.message_id}"
        await self.observe_qq_chat(bot, session, incoming.name if not group else "", full=incoming.full_group)
        anchor = ReplyAnchor(session, incoming.message_id, incoming.at + incoming.reply_limit[0])
        if settings.strip_wake_prefix(incoming.text).strip().lower() == "/id":
            if not await self.store.execute(
                "INSERT OR IGNORE INTO seen_messages VALUES(?,?)", (dedup, now().timestamp())
            ):
                return
            token = current_reply.set(anchor)
            try:
                text = await self._identity_reply(
                    cfg, session, user, target, group, incoming.name,
                    (incoming.raw.get("author") or {}).get("union_openid", ""),
                )
                await self._enqueue(session, text, qq_id_reply=True)
            finally:
                current_reply.reset(token)
            return
        friend = not group and await self.qq_dm_friend(session)
        if not settings.active_qq_official_session(session, friend=friend):
            field = t("adapters.field.groupOpenId") if group else t("adapters.field.userOpenId")
            bot.log.debug(Text("adapters.log.ignoredOfficial", field=field, target=target))
            if not group and (text := rejection_text(self.reject_until, settings.dm_access.reject_reply, session, user)):
                token = current_reply.set(anchor)
                try:
                    await self._enqueue(session, text, qq_id_reply=True)
                finally:
                    current_reply.reset(token)
            return
        if not await self.store.execute(
            "INSERT OR IGNORE INTO seen_messages VALUES(?,?)", (dedup, now().timestamp())
        ):
            return
        channel = session
        identity, first = await register_dm(
            self.store, settings, cfg, user, incoming.name, group=target if group else "",
            union_id=(incoming.raw.get("author") or {}).get("union_openid", ""),
        )
        if identity.get("tier") == "blocked":
            return
        session = identity.get("active_session", channel)
        text = incoming.text
        owner = identity.get("user_id") == "owner" if identity else not group and user == cfg.owner_id
        keyword = settings.matches_wake_keyword(text)
        wake = incoming.mentioned or keyword
        resolved = thread_context(Context(channel, user, group=group, owner=owner), identity)
        rest = settings.strip_wake_prefix(text)
        if not group or wake or not settings.group_command_require_wake:
            reply = await link_reply(self.dm, resolved, rest)
            if reply is not None:
                token = current_reply.set(anchor)
                try:
                    await self.identity_notice(session, reply)
                finally:
                    current_reply.reset(token)
                return
        if re.match(r"(?i)^/link\b", rest):
            return
        profile = settings.context_memory(resolved)
        flow = (
            self.heartflow if group and settings.group_context.enabled
            and settings.group_context.interject_mode == "heartflow" else None
        )
        arrival = flow.arrival(session, wake=wake) if flow else None
        parts = list(incoming.parts)
        if group and self.memes is not None:
            self.memes.hooker.observe(session, parts)
        attachments = []
        for part in parts:
            if part["type"] == "text":
                continue
            data = part["data"]
            if (
                part["type"] == "record" and self.voice is not None and (wake if group else (keyword or not settings.private_require_keyword))
                and (transcript := await self.voice(lambda limit: download_qq_audio(data.get("url") or "", limit)))
            ):
                attachments.append(transcript)
                continue
            if data.get("url"):
                ref = await file_ref(
                    self.store, cfg.id, target if group else "", data, session,
                    team=bool(self.permissions and self.permissions.context(resolved).collaborative),
                )
                marker = "imageRef" if part["type"] == "image" else "fileRef"
                attachments.append(t(f"markers.{marker}", ref=ref, name=data.get("name") or part["type"]))
            else:
                attachments.append(t("markers.attachment"))
        summary = "\n".join(filter(None, [text, *attachments]))
        speaker = incoming.name or user
        group_seq = 0
        if group and settings.group_context.enabled and summary:
            group_seq = await self.store.record_group(
                session, dedup, user, speaker, summary, wake, memory_profile=profile
            )
        if not summary:
            return
        rest = settings.strip_wake_prefix(text)
        anchor = ReplyAnchor(channel, incoming.message_id, incoming.at + incoming.reply_limit[0])
        ctx = Context(
            channel, user, "agent" if owner else "chat", owner=owner, group=group,
            channel_capabilities=GROUP_CHAT if group else DIRECT_CHAT,
            memory_profile=profile, reply_anchor=anchor, actor_name=incoming.name, dm_friend=friend,
            group_wake=flow.wake(session) if flow and wake else "",
            group_input_seqs=(group_seq,) if group_seq else (),
        )
        if identity:
            ctx = thread_context(ctx, identity)
        if rest != text and (
            rest.startswith("/")
            or rest.lower() in STOP_WORDS
            or (owner and self._match_approval(rest, ctx) is not None)
            or self.permissions.menu.accepts(channel, rest)
        ):
            text = rest
        direct_command = group and not wake and not settings.group_command_require_wake and text.startswith("/")
        event = MessageEvent(
            session, text or summary, user, sender_name=incoming.name, platform="qq_official",
            adapter=cfg.id, group_id=target if group else "", message_id=incoming.message_id,
            user_id=ctx.user_id, user_tier=ctx.user_tier, channel_ref=channel,
            user_grants=ctx.user_grants.copy(), user_autonomy=ctx.user_autonomy.copy(),
            user_name=ctx.user_name, verified_owner=ctx.verified_owner,
            is_owner=owner, is_wake=not group or wake or direct_command, segments=parts, raw=incoming.raw,
        )
        if observer := getattr(self.hooks, "watch_message", None):
            await observer(event)
        if group and not (wake or direct_command):
            if text.startswith("/") or (self.hooks is not None and await self.hooks.dispatch(event)):
                return
            if flow and arrival is not None:
                flow.message(session, arrival, user, speaker, summary)
            else:
                await self.maybe_interject(bot, session, user, speaker, summary)
            return
        token = current_reply.set(anchor)
        try:
            if first and not owner and settings.dm_access.welcome_message:
                await self.enqueue(session, settings.dm_access.welcome_message, decorate=False)
            if not group and (matched := self._match_approval(text, ctx)) is not None:
                allow, key, feedback = matched
                try:
                    if key:
                        await self.permissions.resolve(
                            key, allow, approver=ctx, feedback=feedback
                        )
                    else:
                        await self.permissions.resolve_latest(ctx, allow, feedback=feedback)
                except PublicError as exc:
                    await self.enqueue(session, str(exc), decorate=False)
                else:
                    await self.enqueue(session, t("adapters.approvalHandled"), decorate=False)
                return
            if not group and await self.permissions.menu.reply(channel, text, approver=ctx):
                return
            if (
                not group
                and settings.private_require_keyword
                and not keyword
                and not (slash_command(text) or text.lower() in STOP_WORDS)
            ):
                if text.startswith("/") and self.hooks is not None:
                    await self.hooks.dispatch_command(event)
                return
            if group and not wake:
                if self.hooks is not None and await self.hooks.dispatch_command(event):
                    return
                if not builtin_slash(text):
                    return
            elif self.hooks is not None and await self.hooks.dispatch(event):
                return
            if not group and cfg.qq_input_notify and not slash_command(text) and text.lower() not in STOP_WORDS:
                sequence = await self.reserve_qq_reply(bot, "private", anchor)
                if sequence:
                    try:
                        await bot.send("private", target, {
                            "msg_type": 6, "input_notify": {"input_type": 1, "input_second": 60},
                        }, anchor.message_id, sequence)
                    except PublicError as exc:
                        bot.log.debug(describe_error(exc))
            await self.runtime.submit(ctx, "\n".join(filter(None, [text, *attachments])))
        finally:
            current_reply.reset(token)

    async def observe_qq_chat(
        self, bot: QQOfficial, session: str, name: str = "", *, full: bool = False
    ) -> None:
        row = await self.store.get("qq_official_chat", session) or {}
        updates: dict[str, str | bool] = {"present": True}
        if name:
            updates["name"] = name
        if full:
            updates["full_messages"] = True
        if any(row.get(key) != value for key, value in updates.items()):
            await self.store.put("qq_official_chat", session, {**row, **updates}, bot.config.id)

    async def qq_group_name(self, bot: QQOfficial, session: str, target: str) -> None:
        row = await self.store.get("qq_official_chat", session) or {}
        if row.get("group_info_checked"):
            return
        row["group_info_checked"] = True
        try:
            info = await bot.request("GET", bot.destination("group", target) + "/info")
        except PublicError:
            pass
        else:
            if isinstance(name := info.get("group_name"), str) and name:
                row["name"] = name[:200]
        await self.store.put("qq_official_chat", session, row, bot.config.id)

    async def qq_lifecycle(self, bot: QQOfficial, event: str, data: dict) -> None:
        group = event.startswith("GROUP_")
        target = data.get("group_openid" if group else "openid")
        if not isinstance(target, str) or not OPEN_ID.fullmatch(target):
            return
        cfg = bot.config
        session = cfg.session(target, group=group)
        if event == "GROUP_JOIN_REQUEST":
            member, request_id = data.get("member_openid"), data.get("join_request_id")
            if (
                not cfg.qq_group_management or not self.config.value.access.group_allowed(cfg, target)
                or not isinstance(member, str) or not OPEN_ID.fullmatch(member)
                or not isinstance(request_id, str) or not request_id or data.get("auto_approved")
            ):
                return
            verify = data.get("verify_info")
            comment = verify.get("verify_message", "") if isinstance(verify, dict) else ""
            await self.store.insert("qq_request", fingerprint([session, request_id])[:16], {
                "adapter": cfg.id, "app_id": cfg.app_id, "kind": "group", "sub_type": "add",
                "user_id": member, "group_id": target, "flag": request_id,
                "comment": str(comment)[:500], "status": "pending", "at": now().isoformat(),
            })
            return
        row = await self.store.get("qq_official_chat", session) or {}
        stamp = data.get("timestamp")
        if type(stamp) is not int:
            stamp = int(now().timestamp())
        field = "push" if "_MSG_" in event else "membership"
        if stamp < row.get(field + "_at", 0):
            return
        row[field + "_at"] = stamp
        if field == "push":
            row["active_messages"] = event.endswith("_RECEIVE")
        else:
            row["present"] = event in {"FRIEND_ADD", "GROUP_ADD_ROBOT"}
            if not group:
                row["is_friend"] = event == "FRIEND_ADD"
            if not row["present"]:
                row.pop("full_messages", None)
                row.pop("group_info_checked", None)
        await self.store.put("qq_official_chat", session, row, cfg.id)
        if not group and self.dm is not None:
            await self.store.execute(
                "UPDATE user_identities SET reachable=? WHERE channel_ref=?",
                (bool(row.get("active_messages", True) and row.get("present", True)), session),
            )
        settings = self.config.value
        if event == "FRIEND_ADD" and settings.access.uses_friends(cfg, settings.dm_access):
            await register_dm(self.store, settings, cfg, target, seen=False)
        if event == "GROUP_ADD_ROBOT" and settings.access.auto_groups(cfg) and self.on_group_join:
            await self.on_group_join(bot.config, bot, target)
        if event == "GROUP_ADD_ROBOT":
            await self.qq_group_name(bot, session, target)

    async def receive(self, bot: OneBot, event: dict) -> None:
        if event.get("post_type") == "notice":
            if event.get("notice_type") == "friend_add":
                bot.invalidate_friends()
            group_id = str(event.get("group_id", ""))
            if (
                event.get("notice_type") == "group_increase"
                and self.config.value.access.auto_groups(bot.config)
                and bot.status == "connected"
                and bot.self_id
                and str(event.get("self_id") or "") == str(event.get("user_id") or "") == bot.self_id
                and re.fullmatch(r"[1-9][0-9]*", group_id)
                and self.on_group_join is not None
            ):
                await self.on_group_join(bot.config, bot, group_id)
            return
        assert self.runtime is not None
        # Replies sent before the agent runs (approvals, plugin commands) use the chat's
        # /lang language, as the agent's own replies do.
        channel = onebot_session(bot.config.id, event)
        identity = await self.store.dm.for_channel(channel) if self.dm is not None and channel.startswith("private:") else {}
        locale, _ = await self.runtime.session_locale(identity.get("active_session", channel))
        with use_locale(locale):
            await self._receive(bot, event)

    async def _receive(self, bot: OneBot, event: dict) -> None:
        assert self.runtime is not None and self.permissions is not None
        cfg = bot.config
        if event.get("post_type") == "request":
            await self.request(bot, event)
            return
        if event.get("post_type") != "message" or not bot.self_id:
            return
        user = str(event.get("user_id", ""))
        settings = self.config.value
        if user == bot.self_id or settings.access.ignored(cfg, user):
            return
        group = event.get("message_type") == "group"
        target = str(event.get("group_id")) if group else user
        sender = event.get("sender") or {}
        speaker = f"{sender.get('card') or sender.get('nickname') or user}({user})"
        session = onebot_session(cfg.id, event)
        parts = segments(event.get("message", []))
        text = "".join(
            str(s.get("data", {}).get("text", "")) for s in parts if s.get("type") == "text"
        ).strip()
        mentioned = mentions_bot(parts, bot.self_id)
        group_enabled = group and settings.access.group_allowed(cfg, target)
        if text.lower() == "/id" and (not group or mentioned or group_enabled):
            reply = await self._identity_reply(cfg, session, user, target, group, str(sender.get("nickname") or ""))
            await self.enqueue(session, reply, decorate=False)
            return
        friend = False
        if not group and not settings.dm_allowed(cfg, user):
            friend = settings.access.uses_friends(cfg, settings.dm_access) and user in await bot.friend_ids()
            if not settings.dm_allowed(cfg, user, friend=friend):
                bot.log.debug("adapters.log.ignoredStranger", speaker)
                if re.fullmatch(r"[1-9][0-9]*", user) and (
                    reply := rejection_text(self.reject_until, settings.dm_access.reject_reply, session, user)
                ):
                    await self.enqueue(session, reply, decorate=False)
                return
        if not group and not re.fullmatch(r"[1-9][0-9]*", user):
            bot.log.debug("adapters.log.ignoredStranger", speaker)
            return
        if group and not group_enabled:
            if mentioned and text.startswith("/"):
                bot.log.log(Text("adapters.log.disabledGroupCommand", target=target))
            else:
                bot.log.debug(Text("adapters.log.ignoredGroup", target=target), speaker)
            return
        channel = session
        identity, first = await register_dm(
            self.store, settings, cfg, user, str(sender.get("nickname") or ""), group=target if group else "",
        )
        if identity.get("tier") == "blocked":
            return
        session = identity.get("active_session", channel)
        keyword = settings.matches_wake_keyword(text)
        resolved = thread_context(Context(channel, user, group=group, owner=user == cfg.owner_id, dm_friend=friend), identity)
        rest = settings.strip_wake_prefix(text)
        message_id = f"{cfg.id}:{event.get('message_id')}"
        seen = bool(re.match(r"(?i)^/link(?:\s|$)", rest))
        if seen:
            if group and not (mentioned or keyword or not settings.group_command_require_wake):
                return
            if not await self.store.execute(
                "INSERT OR IGNORE INTO seen_messages VALUES(?,?)", (message_id, now().timestamp())
            ):
                return
            reply = await link_reply(self.dm, resolved, rest)
            if reply is not None:
                await self.identity_notice(session, reply)
                return
        flow = (
            self.heartflow
            if group
            and settings.group_context.enabled
            and settings.group_context.interject_mode == "heartflow"
            else None
        )
        arrival = flow.arrival(session, wake=mentioned or keyword) if flow else None
        where = Text("adapters.where.group", target=target) if group else Text("adapters.where.private")
        # Untriggered group chatter is only context, so it stays at debug level.
        (bot.log.log if not group or mentioned or keyword else bot.log.debug)(
            brief(describe(parts), 200) or t("markers.empty"), where, speaker
        )
        if group and self.memes is not None:
            self.memes.hooker.observe(session, parts)
        references: dict[int, str] = {}
        passive_group = group and not (mentioned or keyword)
        direct_command = (
            passive_group and not settings.group_command_require_wake and text.startswith("/")
        )
        images: dict[int, str] = {}

        async def image_reference(index: int, data: dict) -> str:
            if index not in references:
                if not qq_download_url(str(data.get("url") or "")):
                    return t("markers.imageNoUrl")
                ref = await file_ref(
                    self.store, cfg.id, target if group else "", data, session,
                    team=bool(self.permissions and self.permissions.context(resolved).collaborative),
                )
                references[index] = t("markers.imageRef", ref=ref)
                images[index] = ref
            return references[index]

        group_seq = 0
        if group and settings.group_context.enabled:
            references.update(await expand_forwards(bot, parts))
            for index, part in enumerate(parts):
                if part.get("type") == "image":
                    await image_reference(index, part.get("data", {}))
            summary = describe(parts, references)
            group_seq = await self.store.record_group(
                session,
                message_id,
                user,
                str(sender.get("card") or sender.get("nickname") or user),
                summary,
                mentioned or keyword,
                memory_profile=settings.context_memory(resolved),
                new_only=passive_group,
            )
            if (
                group_seq and images and passive_group and not direct_command
                and settings is self.config.value
                and (settings.group_context.inject_messages or settings.group_context.query_tool)
                and self.prefetch_image
            ):
                mode = self.permissions.context(resolved).mode
                # Only warm real image segments retained in the stored, possibly clipped text.
                for index, ref in images.items():
                    if references[index] in summary:
                        self.prefetch_image(session, ref, mode)

        def message(wake: bool) -> MessageEvent:
            return MessageEvent(
                session=session,
                text=text,
                sender_id=user,
                sender_name=str(sender.get("card") or sender.get("nickname") or ""),
                platform="qq",
                adapter=cfg.id,
                group_id=target if group else "",
                message_id=str(event.get("message_id", "")),
                user_id=identity.get("user_id", ""), user_tier=identity.get("tier", ""),
                channel_ref=channel, is_owner=resolved.owner,
                user_grants=resolved.user_grants.copy(), user_autonomy=resolved.user_autonomy.copy(),
                user_name=resolved.user_name, verified_owner=resolved.verified_owner,
                is_wake=wake,
                segments=parts,
                raw=event,
            )

        if observer := getattr(self.hooks, "watch_message", None):
            await observer(message(not group or bool(mentioned or keyword)))
        approver = resolved if identity and not group else None
        if not group and settings.private_require_keyword and not keyword:
            owner_reply = approver is not None and (
                self._match_approval(text, approver) is not None
                or self.permissions.menu.accepts(channel, text)
            )
            if not (text.startswith("/") or text.lower() in STOP_WORDS or owner_reply):
                bot.log.debug("adapters.log.noWakeWord", speaker)
                return
        if not seen and (not passive_group or direct_command) and not await self.store.execute(
            "INSERT OR IGNORE INTO seen_messages VALUES(?,?)", (message_id, now().timestamp())
        ):
            bot.log.debug("adapters.log.duplicate", speaker)
            return
        if first and not resolved.owner and settings.dm_access.welcome_message:
            await self.enqueue(session, settings.dm_access.welcome_message, decorate=False)
        if (
            not group and settings.private_require_keyword and not keyword
            and text.startswith("/") and not slash_command(text)
        ):
            # A plugin may own a non-ASCII alias. Prose still requires a wake word.
            if self.hooks is not None:
                await self.hooks.dispatch_command(message(True))
            return
        wake = flow.wake(session) if flow and not passive_group else ""
        if passive_group:
            if text.startswith("/"):
                if direct_command:
                    if self.hooks is not None and await self.hooks.dispatch_command(message(True)):
                        return
                    if builtin_slash(text):
                        await self.runtime.submit(
                            resolved, text
                        )
                return
            if self.hooks is not None and await self.hooks.dispatch(message(False)):
                return
            if flow and arrival is not None:
                flow.message(session, arrival, user, speaker, describe(parts, references))
            else:
                await self.maybe_interject(bot, session, user, speaker, describe(parts, references))
            return
        # Keep the original text for the model, but allow "小知，/stop" and approval replies.
        rest = settings.strip_wake_prefix(text)
        if rest != text and (
            rest.startswith("/")
            or rest.lower() in STOP_WORDS
            or (approver is not None and self._match_approval(rest, approver) is not None)
            or self.permissions.menu.accepts(channel, rest)
        ):
            text = rest
        if approver is not None:
            if (matched := self._match_approval(text, approver)) is not None:
                allow, target_key, feedback = matched
                try:
                    if target_key:
                        await self.permissions.resolve(
                            target_key, allow, approver=approver, feedback=feedback
                        )
                        key, label = target_key, ""
                    else:
                        # 不带 id：作用于最新一条待审批，回复里说明处理的是哪条。
                        row = await self.permissions.resolve_latest(
                            approver, allow, feedback=feedback
                        )
                        key, label = row["id"], f"{row.get('tool')} "
                    bot.log.log(
                        Text("adapters.log.ownerAllowed" if allow else "adapters.log.ownerDenied", key=key),
                        where,
                    )
                    await self.enqueue(
                        session,
                        t(
                            "adapters.approvalResolved",
                            label=label,
                            verdict=t("adapters.verdict.allow" if allow else "adapters.verdict.deny"),
                            key=key,
                        ),
                    )
                except PublicError as exc:
                    bot.log.warning(Text("adapters.log.approvalFailed", exc=describe_error(exc)), where)
                    await self.enqueue(session, str(exc))
                return
            if await self.permissions.menu.reply(channel, text, approver=approver):
                return
        if self.hooks is not None and await self.hooks.dispatch(message(True)):
            return
        if not (group and settings.group_context.enabled):
            references.update(await expand_forwards(bot, parts))
        for index, part in enumerate(parts):
            data = part.get("data", {})
            if part.get("type") == "file":
                ref = await file_ref(
                    self.store, cfg.id, target if group else "", data, session,
                    team=bool(self.permissions and self.permissions.context(resolved).collaborative),
                )
                text += "\n" + t("markers.fileRef", ref=ref, name=data.get("name") or data.get("file") or "file")
            elif part.get("type") == "image":
                text += "\n" + await image_reference(index, data)
            elif part.get("type") == "video":
                if data.get("url"):
                    ref = await file_ref(
                        self.store, cfg.id, target if group else "", data, session,
                        team=bool(self.permissions and self.permissions.context(resolved).collaborative),
                    )
                    text += "\n" + t("markers.videoRef", ref=ref, name=data.get("file") or t("markers.videoName"))
                else:
                    text += "\n" + t("markers.videoNoUrl")
            elif part.get("type") == "record" and self.voice is not None:
                if transcript := await self.voice(lambda limit: onebot_audio(bot, data, limit)):
                    text += "\n" + transcript
                elif settings.stt.enabled and settings.stt.transcribe_im_voice:
                    text += "\n" + t("markers.voice")
            elif part.get("type") == "forward" and index in references:
                text += "\n" + references[index]
            elif part.get("type") == "reply" and data.get("id"):
                text = t("markers.quote", id=data["id"]) + text
        text = text.strip()
        if text:
            owner = resolved.owner
            ctx = Context(
                    channel,
                    user,
                    "agent" if owner and not group else "chat",
                    owner,
                    group,
                    channel_capabilities=GROUP_CHAT if group else DIRECT_CHAT,
                    group_wake=wake,
                    channel_ref=channel if group else "",
                    dm_friend=friend,
                    group_input_seqs=(group_seq,) if group_seq else (),
                    actor_name=str(sender.get("card") or sender.get("nickname") or ""),
                )
            await self.runtime.submit(thread_context(ctx, identity) if identity else ctx, text)

    async def maybe_interject(
        self, bot: OneBot | QQOfficial, session: str, user: str, speaker: str, text: str
    ) -> None:
        """Occasionally let the Bot read untriggered group chatter and chime in."""
        # Imported lazily: proactive -> memory -> agent would cycle at module load.
        from shiritaibot.proactive import quiet_hours

        settings = self.config.value
        group = settings.group_context
        if (
            not group.enabled
            or group.interject_mode != "simple"
            or not text
            or self.runtime is None
        ):
            return
        busy = getattr(self.runtime, "busy", None)
        if busy is not None and busy(session):
            return
        proactive = settings.proactive
        try:
            local = now().astimezone(ZoneInfo(proactive.timezone))
        except Exception:
            local = now().astimezone()
        if quiet_hours(proactive.quiet_start, proactive.quiet_end, local):
            return
        clock = asyncio.get_running_loop().time()
        if clock - self.interject_at.get(session, float("-inf")) < group.interject_cooldown:
            return
        recent = self.interject_log.setdefault(session, deque())
        while recent and clock - recent[0] > 3600:
            recent.popleft()
        if len(recent) >= group.interject_max_per_hour:
            return
        if random.random() >= group.interject_probability:
            return
        self.interject_at[session] = clock
        recent.append(clock)
        prompt = (
            prompt_text("GROUP_OBSERVE", speaker=speaker, brief=brief(text, 300))
        )
        bot.log.debug(Text("adapters.log.mayInterject", speaker=speaker))
        asyncio.create_task(self._interject(session, user, prompt))

    async def _interject(self, session: str, user: str, prompt: str) -> None:
        try:
            assert self.runtime is not None
            await self.runtime.submit(
                Context(session, user, "chat", group=True, interject=True, channel_ref=session), prompt
            )
        except Exception as exc:
            get_logger("adapters.log.groupSource").debug(Text("adapters.log.interjectFailed", name=describe_error(exc)))

    async def request(self, bot: OneBot, event: dict) -> None:
        kind, flag = event.get("request_type"), str(event.get("flag", ""))
        if kind not in {"friend", "group"} or not flag:
            return
        key = fingerprint([bot.config.id, flag])[:16]
        user, group = str(event.get("user_id", "")), str(event.get("group_id") or "")
        sub_type = str(event.get("sub_type", "")) if kind == "group" else ""
        title = (
            t("adapters.request.friend", user=user)
            if kind == "friend"
            else t("adapters.request.groupInvite", user=user, group=group)
            if sub_type == "invite"
            else t("adapters.request.groupJoin", user=user, group=group)
        )
        record = {
            "adapter": bot.config.id,
            "kind": kind,
            "sub_type": sub_type,
            "user_id": user,
            "group_id": group,
            "comment": str(event.get("comment", ""))[:500],
            "flag": flag,
            "status": "pending",
            "at": now().isoformat(),
        }
        if not await self.store.insert("qq_request", key, record):
            return
        bot.log.log(
                    t(
                        "common.withDetail",
                        label=title,
                        detail=brief(record["comment"], 80) or t("adapters.request.noNote"),
                    )
                )
        if self.emit is not None:
            await self.emit(
                ExternalEvent(
                    source="qq",
                    kind=f"qq.request.{kind}",
                    dedup_key=key,
                    title=title,
                    payload={
                        "request": key,
                        "comment": record["comment"],
                        "group_id": group,
                        "how_to_handle": prompt_text("QQ_REQUEST_HOW"),
                    },
                    actors=[Actor(identity=f"qq:{user}", role="requester")] if user else [],
                )
            )

    async def deliver_group_reply(self, session: str, text: str, wake: str) -> None:
        await self.enqueue(session, text, group_wake=wake)

    async def identity_notice(self, session: str, text: str, *, receipt: str = "") -> None:
        await self._enqueue(session, text, decorate_origin=False, private_code=True, identity_receipt=receipt)

    async def enqueue(
        self,
        session: str,
        text: str,
        *,
        decorate: bool = True,
        approval_batch: str = "",
        observation: Observation | None = None,
        group_wake: str = "",
        image: bytes | None = None,
        media: Media | None = None,
        decorated: bool = False,
        team_target: str = "",
    ) -> None:
        """Queue text for a session. ``media`` is a plugin's picture or file; ``text`` is
        then its caption. ``image`` is the /help menu picture, sent without its text.
        ``decorated``: send hooks already ran (plugin messages, see ``HookBus.publish``)."""
        if decorate and not decorated and self.hooks is not None:
            result = await self.hooks.decorate(session, text, media)
            if result is None:
                return
            text = result
        if observation and not (self.heartflow and self.heartflow.valid(session, observation.id)):
            return
        await self._enqueue(
            session,
            text,
            approval_batch=approval_batch,
            observation=observation,
            group_wake=group_wake,
            image=image,
            media=media,
            decorate_origin=decorate,
            team_target=team_target,
        )
        if self.hooks is not None:
            self.hooks.sent(session, text, media)

    async def _enqueue(
        self,
        session: str,
        text: str,
        *,
        approval_batch: str = "",
        observation: Observation | None = None,
        group_wake: str = "",
        image: bytes | None = None,
        media: Media | None = None,
        qq_id_reply: bool = False,
        decorate_origin: bool = True,
        identity_receipt: str = "",
        private_code: bool = False,
        team_target: str = "",
    ) -> None:
        injector = self.memes.injector if self.memes is not None else None
        if session.startswith(("web:", "background:")):
            if injector is not None:
                text = injector.plain(text)
            reply = {"text": text, "at": now().isoformat()}
            if media is not None and session.startswith("web:"):
                reply["media"] = media.key  # Stored by HookBus.publish with the history row.
            elif media is not None:
                # Background sessions have no chat to show a picture or file in.
                reason = t("adapters.media.noChat")
                reply["text"] = media_fallback(text, media, reason)
                get_logger("plugins.log.source").warning(
                    Text("adapters.log.mediaFallback", name=media.name, reason=reason)
                )
            await self.store.put("reply", uid(), reply, session)
            return
        thread = await self.store.dm.session(session) if self.dm is not None and session.startswith(("private:", "sess:")) else {}
        if session.startswith("sess:") and not thread:
            return
        if thread and (thread["tier"] == "blocked" or thread["user_id"] != thread["bound_user"]):
            return
        channel = thread.get("channel_ref", session)
        if thread and decorate_origin and not approval_batch and thread["active_session"] != session:
            title = thread["title"] or t("commands.dm.untitled")
            text = f"[{title}] {text}" if text else f"[{title}]"
        driver = self.driver_for(channel)
        if not driver:
            return
        if not (driver.markdown and not approval_batch and await driver.markdown(channel)):
            text = clean_outbound(text)
        if not driver.stickers and injector is not None:
            text = injector.plain(text)
            injector = None
        # <meme> markers become their own sticker messages, splitting the text around them.
        cfg = self.config.value
        expires = now().timestamp() + 86400
        delivery = {
            "status": "pending",
            "expires": expires,
            "memory_profile": self.config.value.session_memory(session, channel),
            "channel_ref": channel,
            "driver": driver.name,
            "user_id": thread.get("user_id", ""),
        }
        if team_target:
            delivery["team_target"] = team_target
        if identity_receipt or private_code:
            delivery["expires"] = now().timestamp() + 300
            delivery["identity_notice"] = True
        if driver.prepare:
            driver.prepare(delivery, channel, qq_id_reply)
        if approval_batch:
            delivery["approval_batch"] = approval_batch
        if group_wake:
            delivery["group_wake"] = group_wake
        if observation:
            delivery["heartflow"] = observation.id
            delivery["memory_profile"] = observation.profile

        async def put(piece: dict):
            key = identity_receipt or uid()
            if observation:
                observation.rows.add(key)
            try:
                await self.store.put("outbox", key, {**piece, **delivery}, session)
                return key
            except Exception:
                if observation:
                    observation.rows.discard(key)
                raise

        if identity_receipt or private_code:
            await put({"text": text})
            return
        if image is not None:
            await put({"text": text, "image": base64.b64encode(image).decode("ascii")})
            return
        if media is not None:
            caption = injector.plain(text) if injector is not None else text
            chunk = driver.text_limit
            # QQ can show a short caption with a picture, and the official bot with a file
            # too; otherwise the caption goes first, split like any long text.
            together = media.kind in driver.captions and len(caption) <= chunk
            if not together and caption.strip():
                for index in range(0, len(caption), chunk):
                    await put({"text": caption[index : index + chunk]})
            shown = caption if together else ""
            await put({
                # Group context and logs keep the caption once: here only when it rides along.
                "text": media_label(shown, media),
                "caption": shown,
                "media_kind": media.kind,
                "media_name": media.name,
                "image" if media.kind == "image" else "file": base64.b64encode(media.data).decode("ascii"),
                "fallback": media_fallback(shown, media),
            })
            return
        pieces = injector.split(text) if injector is not None else [text]
        fold = (
            driver.forward and cfg.onebot_forward_long_messages
            and sum(len(piece) for piece in pieces if isinstance(piece, str))
            > cfg.onebot_forward_threshold
        )
        chunk = driver.text_limit
        if cfg.segmented_replies and not (fold or approval_batch or qq_id_reply) and decorate_origin:
            segments: list[str | dict] = []
            for piece in pieces:
                if isinstance(piece, str):
                    segments.extend(split_reply(piece, cfg.reply_separators))
                else:
                    segments.append(piece)
            count = sum(
                (len(part) + chunk - 1) // chunk if isinstance(part, str) else 1 for part in segments
            )
            if len(pieces) < len(segments) and count < cfg.reply_segment_threshold:
                pieces = segments
                delivery["segmented"] = True
        rows: list[dict] = []
        for piece in pieces:
            if not isinstance(piece, str):
                rows.append({"text": MemeInjector.label(piece), "meme": piece["id"]})
                continue
            rows.extend(
                {"text": piece[index : index + chunk]} for index in range(0, len(piece), chunk)
            )
        if fold:
            await put({"text": "".join(row["text"] for row in rows), "forward": rows})
        else:
            previous = None
            for row in rows:
                if previous and delivery.get("segmented"):
                    row["previous_segment"] = previous
                    row["segment_delay"] = reply_delay(cfg, row["text"])
                previous = await put(row)

    async def outgoing(self, row: dict) -> list[dict] | None:
        """OneBot message segments for an outbox row; None when its sticker is gone."""
        if image := row.get("image"):
            caption = [{"type": "text", "data": {"text": row["caption"]}}] if row.get("caption") else []
            return [*caption, {"type": "image", "data": {"file": "base64://" + image}}]
        if not row.get("meme"):
            return [{"type": "text", "data": {"text": row["text"]}}]
        data = await self.memes.core.image(row["meme"]) if self.memes is not None else None
        if data is None:
            return None
        return [
            {
                "type": "image",
                "data": {
                    "file": "base64://" + base64.b64encode(data).decode(),
                    "sub_type": 1,
                    "summary": t("markers.animatedSticker"),
                },
            }
        ]

    async def notify_owner(
        self, text: str, *, handoff: bool = True, proactive_ids: list[str] | None = None
    ) -> None:
        session = self.config.value.owner_notification_session()
        if not handoff:
            # Approval prompts must be visible while the requesting turn waits for approval;
            # plugins cannot rewrite or cancel them.
            await self.enqueue(session, text, decorate=False)
        elif self.runtime is not None:
            await self.runtime.handoff(session, text, self.enqueue, proactive_ids=proactive_ids)
        else:
            await self.enqueue(session, text)
            await self.store.append(
                session,
                "handoff",
                handoff_message(text, proactive_ids),
                memory_profile=self.config.value.session_memory(session),
            )

    async def qq_dm_friend(self, channel: str) -> bool:
        if not channel.startswith("private:"):
            return False
        row = await self.store.get("qq_official_chat", channel) or {}
        return bool(row.get("is_friend"))

    async def media_failed(self, row: dict, reason: str) -> None:
        """A platform refused a plugin's picture or file: mark it failed and queue its
        caption with a note in its place. Not used when delivery is merely uncertain."""
        row["status"] = "failed"
        row.pop("image", None)
        row.pop("file", None)
        await self.store.put("outbox", row["id"], row, row["scope"])
        get_logger((row.get("channel_ref") or row["scope"]).split(":", 2)[1]).warning(
            Text("adapters.log.mediaFallback", name=row.get("media_name", ""), reason=reason)
        )
        if not row.get("fallback"):
            return
        drop = {"id", "scope", "status", "receipt", "retry_at", "caption", "media_kind",
                "media_name", "fallback", "forward", "meme", "qq_id_reply"}
        base = {k: v for k, v in row.items() if k not in drop}
        text = row["fallback"]
        driver = self.driver_for(row.get("channel_ref") or row["scope"])
        chunk = driver.text_limit if driver else 3500
        for index in range(0, len(text), chunk):
            await self.store.put(
                "outbox", uid(), {**base, "text": text[index : index + chunk], "status": "pending"},
                row["scope"],
            )

    async def mark_sent(self, row: dict, receipt: dict) -> None:
        row.update(status="sent", receipt=receipt)
        if row.get("segmented"):
            row["segment_sent_at"] = now().timestamp()
        if row.get("identity_notice"):
            row["text"] = "[identity]"
        row.pop("image", None)
        row.pop("file", None)
        await self.store.put("outbox", row["id"], row, row["scope"])

    async def flush(self) -> None:
        while True:
            sleep_for = 1.0
            waiting_channels = set()
            pending = await self.store.with_status("outbox", ("pending",))
            segments = {row["id"]: row for row in pending if row.get("segmented")}
            for row in pending:
                if row["status"] != "pending":
                    continue
                channel = row.get("channel_ref") or row["scope"]
                if channel in waiting_channels and row.get("segmented"):
                    continue
                kind, adapter_id, target = channel.split(":", 2)
                identity = await self.store.dm.for_channel(channel) if self.dm is not None and kind == "private" else {}
                user_id = row.get("user_id")
                if key := row.get("team_target"):
                    try:
                        valid = await self.team.route(key, file=bool(row.get("file"))) == row["scope"]
                    except PublicError:
                        valid = False
                    if not valid:
                        row["status"] = "failed"
                        await self.store.put("outbox", row["id"], row, row["scope"])
                        continue
                if identity and (identity["tier"] == "blocked" or user_id and user_id != identity["user_id"]):
                    row["status"] = "failed"
                    await self.store.put("outbox", row["id"], row, row["scope"])
                    continue
                bot = self.instances.get(adapter_id)
                if row.get("heartflow") and not (
                    self.heartflow and self.heartflow.valid(row["scope"], row["heartflow"])
                ):
                    row["status"] = "expired"
                elif row["expires"] < now().timestamp():
                    row["status"] = "expired"
                    get_logger(adapter_id).warning("adapters.log.expired")
                elif kind == "group" and row.get(
                    "memory_profile", "default"
                ) != self.config.value.session_memory(row["scope"]):
                    row["status"] = "failed"
                elif not (driver := self.driver_for(channel)) or (
                    row.get("driver", driver.name) != driver.name
                    or driver.valid and not await driver.valid(bot, channel, row)
                ):
                    row["status"] = "failed"
                elif not bot or bot.status != "connected":
                    continue
                elif row.get("retry_at", 0) > now().timestamp():
                    continue
                else:
                    # Base each interval on the actual receipt, including after reconnects.
                    # Other conversations can keep sending while this segment waits.
                    if previous := row.get("previous_segment"):
                        prior = segments.get(previous) or await self.store.get("outbox", previous)
                        if prior and prior["status"] == "pending":
                            continue
                        if prior and prior["status"] == "sent":
                            remaining = prior["segment_sent_at"] + row["segment_delay"] - now().timestamp()
                            if remaining > 0:
                                waiting_channels.add(channel)
                                sleep_for = min(sleep_for, remaining)
                                continue
                        else:
                            row["status"] = "failed"
                    if row["status"] == "pending":
                        await driver.deliver(bot, row, kind, target)
                        continue
                await self.store.put("outbox", row["id"], row, row["scope"])
                if row.get("heartflow") and self.heartflow:
                    self.heartflow.settled(row["scope"], row)
            await asyncio.sleep(sleep_for)

    async def deliver_onebot(self, bot: OneBot, row: dict, kind: str, target: str) -> None:
        if row.get("file"):
            message = []
        elif row.get("forward"):
            message = [
                forward_node(content, bot.self_id, self.config.value.assistant_name)
                for piece in row["forward"]
                if (content := await self.outgoing(piece)) is not None
            ]
        elif (message := await self.outgoing(row)) is None:
            row["status"] = "failed"
            bot.log.warning(Text("adapters.log.memeDeleted", meme=row["meme"]))
            await self.store.put("outbox", row["id"], row, row["scope"])
            if row.get("heartflow") and self.heartflow:
                self.heartflow.settled(row["scope"], row)
            return
        await self.flush_onebot(bot, row, kind, target, message)

    async def flush_onebot(
        self, bot: OneBot, row: dict, kind: str, target: str, message: list[dict]
    ) -> None:
        group = kind == "group"
        where = f"→ {t("adapters.where.groupShort") if group else t("adapters.where.privateShort")} {target}"
        if not target.isascii() or not target.isdecimal():
            row["status"] = "failed"
            bot.log.warning("adapters.log.invalidTarget", where)
            await self.store.put("outbox", row["id"], row, row["scope"])
            if row.get("heartflow") and self.heartflow:
                self.heartflow.settled(row["scope"], row)
            return
        row["status"] = "uncertain"
        await self.store.put("outbox", row["id"], row, row["scope"])
        if row.get("heartflow") and not (
            self.heartflow and self.heartflow.valid(row["scope"], row["heartflow"])
        ):
            row["status"] = "expired"
            await self.store.put("outbox", row["id"], row, row["scope"])
            if self.heartflow:
                self.heartflow.settled(row["scope"], row)
            return
        try:
            params: dict[str, Any] = {"group_id" if group else "user_id": int(target)}
            if row.get("file"):
                # Uploads return no message id; a clean reply means the file was stored.
                action = "upload_group_file" if group else "upload_private_file"
                params.update(file="base64://" + row["file"], name=row["media_name"])
            elif row.get("forward"):
                action = "send_group_forward_msg" if group else "send_private_forward_msg"
                params["messages"] = message
            else:
                action = "send_group_msg" if group else "send_private_msg"
                params["message"] = message
            receipt = await bot.call(action, params)
            if row.get("file"):
                receipt = receipt if isinstance(receipt, dict) else {}
            elif not isinstance(receipt, dict) or receipt.get("message_id") is None:
                raise PublicError("adapters.noMessageId")
        except OneBotNotConnected:
            # call() did not submit anything, so the queue can wait for a reconnect.
            row["status"] = "pending"
            await self.store.put("outbox", row["id"], row, row["scope"])
        except OneBotActionError as exc:
            # A definite refusal means nothing was sent: a plugin's picture or file falls
            # back to its caption and a note. A timeout may have delivered it, so no resend.
            bot.log.warning(Text("adapters.log.unconfirmed", reason=describe_error(exc)), where)
            if row.get("media_kind") and not exc.uncertain:
                await self.media_failed(row, describe_error(exc))
        except Exception as exc:
            reason = describe_error(exc)
            bot.log.warning(Text("adapters.log.unconfirmed", reason=reason), where)
        else:
            await self.mark_sent(row, receipt)
            await self.record_heartflow_delivery(bot, row, where)
            bot.log.debug(Text("adapters.log.sent", brief=brief(row['text'], 80)), where)
            await self.record_sent_group(
                bot.self_id, row, kind, enabled=self.config.value.group_context.enabled
            )
        if row.get("heartflow") and self.heartflow and row["status"] != "pending":
            self.heartflow.settled(row["scope"], row)
        if not row.get("segmented"):
            await asyncio.sleep(0.7)

    async def record_heartflow_delivery(self, bot: OneBot | QQOfficial, row: dict, where: str) -> None:
        if row.get("group_wake") and self.heartflow:
            self.heartflow.passive_sent(row["scope"], row["group_wake"], row["text"])
        if row.get("heartflow"):
            try:
                await self.store.append(
                    row["scope"], row["heartflow"],
                    {"role": "assistant", "content": row["text"], "_speaker": self.config.value.assistant_name},
                    memory_profile=row["memory_profile"],
                )
            except Exception as exc:
                bot.log.warning(Text("adapters.log.interjectHistoryFailed", name=describe_error(exc)), where)

    async def reserve_qq_reply(self, bot: QQOfficial, kind: str, anchor: ReplyAnchor) -> int:
        async with self.qq_reply_lock:
            if not anchor.message_id or anchor.expires <= now().timestamp():
                return 0
            key = fingerprint([bot.config.app_id, anchor.message_id])
            row = await self.store.get("qq_official_reply", key) or {"sequence": 0}
            limit = bot.config.qq_group_reply_limit if kind == "group" else 4
            if row["sequence"] >= limit:
                return 0
            seq = row["sequence"] + 1
            await self.store.put("qq_official_reply", key, {"sequence": seq, "expires": anchor.expires})
            return seq

    async def link_account(self, ctx: Context, text: str) -> str | None:
        return await link_reply(self.dm, ctx, text)

    def channel_hints(self, ctx: Context, settings, registry) -> ChannelHints:
        driver = self.driver_for(ctx.channel)
        if driver and driver.hints:
            return driver.hints(ctx, settings, registry)
        return ChannelHints()

    async def open_stream(self, ctx: Context) -> ReplyStream | None:
        driver = self.driver_for(ctx.channel)
        return await driver.stream(ctx) if driver and driver.stream else None

    async def official_stream(self, ctx: Context) -> ReplyStream | None:
        if self.config.value.meme.enabled:
            return None
        stream = await self.open_qq_stream(ctx)
        if stream is None:
            return None
        return ReplyStream(stream, lambda text: self.close_qq_stream(ctx.session, stream, text))

    async def open_qq_stream(self, ctx: Context) -> QQReplyStream | None:
        cfg = self.config.value.active_qq_official_session(ctx.channel, friend=ctx.dm_friend)
        if not cfg or not cfg.qq_stream or ctx.group or ctx.reply_anchor is None:
            return None
        if self.hooks is not None and self.hooks.has("decorating_result"):
            return None
        bot = self.instances.get(cfg.id)
        if not isinstance(bot, QQOfficial) or bot.status != "connected":
            return None
        anchor = ctx.reply_anchor
        target = ctx.channel.rsplit("/", 1)[-1]
        return QQReplyStream(
            bot, target, anchor.message_id, lambda: self.reserve_qq_reply(bot, "private", anchor)
        )

    async def close_qq_stream(self, session: str, stream: QQReplyStream, final: str) -> str:
        remaining = await stream.finish(final)
        if stream.stream_id:
            await self.record_qq_receipt(session, {"message_id": stream.stream_id})
            if self.hooks is not None and stream.sent:
                self.hooks.sent(session, stream.sent)
        return remaining

    async def send_qq(
        self, bot: QQOfficial, session: str, kind: str, target: str, deliver,
        anchor: ReplyAnchor | None, *, passive_only: bool = False,
    ) -> dict:
        if anchor is not None and anchor.session == session:
            if sequence := await self.reserve_qq_reply(bot, kind, anchor):
                try:
                    return await deliver(anchor.message_id, sequence)
                except QQOfficialSendError as exc:
                    if exc.uncertain or exc.code != PASSIVE_LIMIT_CODE:
                        raise
                    async with self.qq_reply_lock:
                        key = fingerprint([bot.config.app_id, anchor.message_id])
                        await self.store.put("qq_official_reply", key, {"sequence": 50, "expires": anchor.expires})
        if passive_only:
            raise PublicError("adapters.log.officialNoId")
        row = await self.store.get("qq_official_chat", session) or {}
        if row.get("active_messages") is False or row.get("present") is False:
            raise PublicError("adapters.qqOfficial.activeDisabled")
        return await deliver("", 0)

    async def record_qq_receipt(self, session: str, receipt: dict) -> None:
        key = fingerprint([session, receipt["message_id"]])
        await self.store.put("qq_official_sent", key, {"expires": now().timestamp() + 120}, session)

    async def known_qq_receipt(self, session: str, message_id: str) -> bool:
        row = await self.store.get("qq_official_sent", fingerprint([session, message_id]))
        return bool(row and row["expires"] > now().timestamp())

    async def flush_qq_official(self, bot: QQOfficial, row: dict, kind: str, target: str) -> None:
        row["status"] = "uncertain"
        await self.store.put("outbox", row["id"], row, row["scope"])
        try:
            channel = row.get("channel_ref") or row["scope"]
            if channel != bot.config.session(target, group=kind == "group"):
                raise PublicError("adapters.log.invalidTarget")
            image = base64.b64decode(row["image"]) if row.get("image") else None
            if row.get("file"):
                image = base64.b64decode(row["file"])
            if row.get("meme"):
                image = await self.memes.core.image(row["meme"]) if self.memes is not None else None
                if not image:
                    raise PublicError("adapters.log.memeDeleted", meme=row["meme"])
            media = None
            # File type 1 is a picture, 4 a file; a plugin's caption rides in ``content``.
            file_type = 4 if row.get("file") else 1

            async def deliver(message_id: str, sequence: int) -> dict:
                nonlocal media
                if image is not None:
                    if media is None:
                        media = await bot.upload(kind, target, file_type, image, row.get("media_name", ""))
                    payload = {**media, "content": row["caption"]} if row.get("caption") else media
                    return await bot.send(kind, target, payload, message_id, sequence)
                return await bot.send_text(
                    kind, target, row["text"], message_id, sequence,
                    markdown=bot.config.qq_markdown and not row.get("qq_id_reply") and not row.get("approval_batch"),
                )

            anchor = ReplyAnchor(channel, row["qq_reply_to"], row.get("qq_reply_expires", row["expires"])) if row.get("qq_reply_to") else None
            receipt = await self.send_qq(
                bot, channel, kind, target, deliver, anchor, passive_only=bool(row.get("qq_id_reply")),
            )
        except PublicError as exc:
            if isinstance(exc, QQOfficialSendError) and (
                exc.status == 429 or exc.code == 40034100
            ) and not exc.uncertain:
                row.update(status="pending", retry_at=now().timestamp() + 60)
            elif not isinstance(exc, QQOfficialSendError) or not exc.uncertain:
                row["status"] = "failed"
            await self.store.put("outbox", row["id"], row, row["scope"])
            bot.log.warning(Text("adapters.log.officialFailed", exc=describe_error(exc)), row["scope"])
            if row["status"] == "failed" and row.get("media_kind"):
                await self.media_failed(row, describe_error(exc))
        except Exception as exc:
            bot.log.warning(Text("adapters.log.officialUnconfirmed", name=describe_error(exc)), row["scope"])
        else:
            await self.mark_sent(row, receipt)
            if not row.get("qq_id_reply"):
                await self.record_qq_receipt(row["scope"], receipt)
                await self.record_heartflow_delivery(bot, row, row["scope"])
                await self.record_sent_group(
                    bot.self_id, row, kind, enabled=self.config.value.group_context.enabled
                )
        if row.get("heartflow") and self.heartflow and row["status"] != "pending":
            self.heartflow.settled(row["scope"], row)
        if not row.get("segmented"):
            await asyncio.sleep(0.7)

    async def record_sent_group(self, sender: str, row: dict, kind: str, *, enabled: bool) -> None:
        if kind != "group" or not enabled:
            return
        try:
            await self.store.record_group(
                row["scope"],
                f"outbox:self:{row['id']}",
                sender,
                self.config.value.assistant_name,
                row["text"],
                False,
                memory_profile=row.get("memory_profile", "default"),
            )
        except Exception as exc:
            get_logger(row["scope"].split(":", 2)[1]).warning(
                Text("adapters.log.groupContextFailed", name=describe_error(exc))
            )

    def current_feishu_delivery(self, row: dict) -> bool:
        batch_id = row.get("approval_batch")
        channel = row.get("channel_ref") or row["scope"]
        return self.config.value.active_feishu_session(channel) is not None and (
            not batch_id
            or (
                self.permissions is not None
                and self.permissions.menu.batch_active(channel, batch_id)
            )
        )

    async def flush_feishu(self, bot: Feishu, row: dict, kind: str, target: str) -> None:
        if not bot.can_deliver(kind, target) or row.get("meme"):
            row["status"] = "failed"
            await self.store.put("outbox", row["id"], row, row["scope"])
            return
        # Persist before submitting. A crash during a request leaves a visible uncertain
        # receipt rather than repeating the message after Feishu's deduplication window.
        row["status"] = "uncertain"
        await self.store.put("outbox", row["id"], row, row["scope"])
        if not self.current_feishu_delivery(row):
            row["status"] = "failed"
            await self.store.put("outbox", row["id"], row, row["scope"])
            return
        try:
            if image := row.get("image"):
                receipt = await bot.send_image(kind, target, base64.b64decode(image), row["id"])
            elif data := row.get("file"):
                receipt = await bot.send_chat_file(
                    kind, target, row["media_name"], base64.b64decode(data), row["id"]
                )
            else:
                receipt = await bot.send_text(kind, target, row["text"], row["id"])
        except FeishuSendError as exc:
            if not exc.uncertain:
                row["status"] = "pending" if exc.code == "not_connected" else "failed"
                await self.store.put("outbox", row["id"], row, row["scope"])
            bot.log.warning(describe_error(exc))
            if row["status"] == "failed" and row.get("media_kind"):
                await self.media_failed(row, describe_error(exc))
        except Exception as exc:
            bot.log.warning(Text("adapters.log.feishuUnconfirmed", name=describe_error(exc)))
        else:
            await self.mark_sent(row, receipt)
            await self.record_sent_group(
                bot.self_id, row, kind, enabled=bot.config.feishu_group_context
            )
        if not row.get("segmented"):
            await asyncio.sleep(0.7)
