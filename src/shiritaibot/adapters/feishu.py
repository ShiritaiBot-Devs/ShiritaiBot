from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import replace

from shiritaibot.adapters.dm import (
    link_reply,
    register_dm,
    rejection_text,
    save_inbox,
    thread_context,
)
from shiritaibot.adapters.feishu_transport import (
    FeishuInbound,
    FeishuSendError,
    FeishuTransport,
    ResourceTooLarge,
)
from shiritaibot.adapters.voice import VoiceTranscriber
from shiritaibot.agent.commands import builtin_slash, slash_command
from shiritaibot.api.event import MessageEvent
from shiritaibot.config import AdapterConfig, ConfigService
from shiritaibot.core import (
    DIRECT_CHAT,
    GROUP_CHAT,
    ApprovalPort,
    Context,
    PublicError,
    RuntimePort,
    now,
    uid,
)
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import get_logger
from shiritaibot.core.media import human_size
from shiritaibot.i18n import Text, t, use_locale

# Control words work in either language.
APPROVAL_REPLY = re.compile(
    r"(同意|拒绝|approve|deny)\s+([a-f0-9]{10})(?:(?:\s+|[:：,，]\s*)(.+))?",  # i18n: ok
    re.I | re.S,
)  # i18n: ok
STOP_WORDS = {"停", "取消", "stop", "cancel"}  # i18n: ok
ALLOW_WORDS = {"同意", "approve"}  # i18n: ok


def _match_approval(text: str) -> tuple[bool, str, str] | None:
    """解析飞书审批回复，返回 (allow, key, feedback)；同意时不允许附带额外文本。"""
    match = APPROVAL_REPLY.fullmatch(text)
    if not match:
        return None
    allow = match[1].lower() in ALLOW_WORDS
    extra = (match[3] or "").strip()
    if allow and extra:
        return None
    return allow, match[2], "" if allow else extra


FEISHU_KEY = re.compile(r"[A-Za-z0-9_-]{1,256}")
FEISHU_MESSAGE = re.compile(r"om_[A-Za-z0-9_-]{1,128}")


def feishu_segments(kind: str, text: str, key: str, name: str, message_id: str) -> list[dict]:
    """OneBot-style segments for plugins: the text, then an image or file by its key."""
    parts = [{"type": "text", "data": {"text": text}}] if text else []
    if kind in {"image", "file", "audio"} and FEISHU_KEY.fullmatch(key or ""):
        parts.append({"type": "record" if kind == "audio" else kind, "data": {"key": key, "name": name, "message_id": message_id}})
    return parts


class Feishu:
    """Application bot policy and lifecycle. The transport owns the official APIs."""

    def __init__(
        self,
        config: AdapterConfig,
        vault,
        store,
        runtime: RuntimePort,
        permissions: ApprovalPort,
        reply: Callable[[str, str], Awaitable[None]],
        hooks=None,
        *,
        settings: ConfigService,
        active_context: Callable[[Context], bool] | None = None,
        identity_notice: Callable[[str, str], Awaitable[None]] | None = None,
        voice: VoiceTranscriber | None = None,
    ) -> None:
        self.config, self.vault, self.store = config, vault, store
        self.dm = getattr(store, "dm", None)
        self.runtime, self.permissions, self.reply, self.hooks = runtime, permissions, reply, hooks
        self.settings = settings
        self.voice = voice
        self.active_context = active_context
        self.identity_notice = identity_notice or reply
        self.log = get_logger(config.id)
        self.transport: FeishuTransport | None = None
        self.events: asyncio.Queue[FeishuInbound] = asyncio.Queue(maxsize=256)
        self.connection_issue = ""
        self.owner_candidate = ""
        self.reject_until: dict[str, float] = {}

    @property
    def status(self) -> str:
        return self.transport.status if self.transport is not None else "disconnected"

    @property
    def self_id(self) -> str:
        return self.transport.bot_open_id if self.transport is not None else ""

    @property
    def diagnostic(self) -> str:
        parts = [self.connection_issue] if self.connection_issue else []
        if self.transport is not None:
            if issue := self.transport.credential_error or self.transport.connection_error:
                parts.append(t(issue))
            if self.settings.value.access.rules(self.config).groups and self.transport.group_message_scope is not True:
                parts.append(
                    t(
                        "adapters.feishu.scopeMissing"
                        if self.transport.group_message_scope is False
                        else "adapters.feishu.scopeUnconfirmed"
                    )
                )
        if not self.config.owner_id:
            parts.append(
                t("adapters.feishu.ownerCandidate", owner_candidate=self.owner_candidate)
                if self.owner_candidate
                else t("adapters.feishu.ownerHint")
            )
        return " ".join(parts)

    async def run(self) -> None:
        try:
            secret = await self.vault.resolve(self.config.app_secret)
        except Exception:
            self.connection_issue = t("adapters.feishu.secretUnreadable")
            return
        if not self.config.app_id or not secret:
            self.connection_issue = t("adapters.feishu.credentialsMissing")
            return
        self.transport = FeishuTransport(
            self.config.app_id, secret, self.config.domain, self.accept
        )
        consumer = asyncio.create_task(self.consume())
        try:
            await self.transport.run()
        finally:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)

    async def accept(self, message: FeishuInbound) -> None:
        """Keep the SDK callback separate from command handling and model work."""
        if (
            message.app_id != self.config.app_id
            or message.sender_type != "user"
            or message.message_type not in {"text", "merge_forward", "file", "image"}
            or not re.fullmatch(r"ou_[A-Za-z0-9]+", message.sender_id)
            or message.sender_id == self.self_id
            or not message.message_id
            or (message.message_type == "text" and not message.text.strip())
        ):
            return
        if message.chat_type == "p2p":
            if not self.config.owner_id:
                self.owner_candidate = message.sender_id
            if (not self.settings.value.dm_allowed(self.config, message.sender_id)
                    and not self.settings.value.dm_access.reject_reply):
                return
        elif message.chat_type == "group":
            if not self.settings.value.access.group_allowed(self.config, message.chat_id):
                return
            if not (
                self.config.feishu_group_context
                or self.wake_prefix(message.text)
                or self.group_command_allowed(message)
                or self.hooks is not None and self.hooks.has("message")
            ):
                return
        else:
            return
        try:
            self.events.put_nowait(message)
        except asyncio.QueueFull:
            self.log.warning("adapters.feishu.log.queueFull")

    def group_command_allowed(self, message: FeishuInbound) -> bool:
        return message.text.lstrip().startswith("/") and (
            not self.settings.value.group_command_require_wake or self.self_id in message.mentions
        )

    def wake_prefix(self, text: str) -> str:
        return next(
            (
                word
                for word in sorted(self.config.wake_keywords, key=len, reverse=True)
                if text.lstrip().startswith(word)
            ),
            "",
        )

    async def consume(self) -> None:
        while True:
            message = await self.events.get()
            try:
                await self.receive(message)
            except Exception as exc:
                self.log.warning(Text("adapters.feishu.log.messageFailed", name=describe_error(exc)))

    def session_of(self, message: FeishuInbound) -> str:
        cfg = self.config
        if message.chat_type == "group":
            return f"group:{cfg.id}:{cfg.feishu_binding}/{message.chat_id}"
        return cfg.session(message.sender_id)

    async def receive(self, message: FeishuInbound) -> None:
        # Replies sent before the agent runs (approvals, plugin commands) use the chat's
        # /lang language, as the agent's own replies do.
        channel = self.session_of(message)
        identity = await self.store.dm.for_channel(channel) if self.dm is not None and message.chat_type == "p2p" else {}
        locale, _ = await self.runtime.session_locale(identity.get("active_session", channel))
        with use_locale(locale):
            await self._receive(message)

    async def _receive(self, message: FeishuInbound) -> None:
        cfg = self.config
        group = message.chat_type == "group"
        settings = self.settings.value
        channel = self.session_of(message)
        owner = not group and message.sender_id == cfg.owner_id
        # The group can be disabled while this message is waiting in the queue.
        if group and not settings.access.group_allowed(cfg, message.chat_id):
            return
        if not group and not settings.dm_allowed(cfg, message.sender_id):
            text = rejection_text(self.reject_until, settings.dm_access.reject_reply, channel, message.sender_id)
            if text and self.transport:
                await self.transport.send_text(text, open_id=message.sender_id)
            return
        text = message.text.strip()
        prefix = self.wake_prefix(text) if group else ""
        mentioned_command = text.startswith("/") and self.self_id in message.mentions
        ctx = Context(
            channel,
            message.sender_id,
            "agent" if owner else "chat",
            owner,
            group,
            channel_capabilities=GROUP_CHAT if group else DIRECT_CHAT,
            memory_profile=settings.session_memory(channel)
            if self.settings
            else ("default" if group else cfg.memory_profile),
        )
        event_id = f"feishu:{cfg.feishu_binding}:{message.message_id}"
        if not await self.store.execute(
            "INSERT OR IGNORE INTO seen_messages VALUES(?,?)", (event_id, now().timestamp())
        ):
            return
        sender = message.raw.get("event", {}).get("sender", {})
        identity, first = await register_dm(
            self.store, settings, cfg, message.sender_id, group=message.chat_id if group else "",
            union_id=(sender.get("sender_id") or {}).get("union_id", ""),
        )
        if identity.get("tier") == "blocked":
            return
        ctx = thread_context(ctx, identity)
        owner, session = ctx.owner, ctx.session
        if identity:
            ctx = self.permissions.context(ctx)
            ctx = replace(ctx, memory_profile=settings.context_memory(ctx))
        if self.active_context is not None and not self.active_context(ctx):
            return
        rest = text[len(prefix):].lstrip(" \uFF0C,\uFF1A:\uFF01!\u3001\t\n") if prefix else settings.strip_wake_prefix(text)
        if not group or prefix or mentioned_command or not settings.group_command_require_wake:
            reply = await link_reply(self.dm, ctx, rest)
            if reply is not None:
                await self.identity_notice(session, reply)
                return
        if re.match(r"(?i)^/link\b", rest):
            return
        if first and not owner and settings.dm_access.welcome_message:
            await self.reply(session, settings.dm_access.welcome_message)
        if observer := getattr(self.hooks, "watch_message", None):
            await observer(MessageEvent(
                session, text, message.sender_id, platform="feishu", adapter=cfg.id,
                group_id=message.chat_id if group else "", message_id=message.message_id,
                is_owner=owner, user_id=ctx.user_id, user_tier=ctx.user_tier, channel_ref=channel,
                user_grants=ctx.user_grants.copy(), user_autonomy=ctx.user_autonomy.copy(),
                user_name=ctx.user_name, verified_owner=ctx.verified_owner,
            ))
        forward = ""
        voice_wake = False
        if (
            self.voice is not None and message.message_type == "audio"
            and settings.stt.enabled and settings.stt.transcribe_im_voice
            and (not group or prefix or self.self_id in message.mentions)
            and (group or not settings.private_require_keyword or settings.matches_wake_keyword(text))
            and (transport := self.transport) is not None
            and FEISHU_MESSAGE.fullmatch(message.message_id)
            and FEISHU_KEY.fullmatch(message.attachment_key)
        ):
            async def download(limit: int) -> bytes:
                try:
                    return await transport.read_resource(message.message_id, message.attachment_key, "file", limit)
                except (ResourceTooLarge, FeishuSendError):
                    return b""

            forward = await self.voice(download)
            voice_wake = bool(forward)
            if not forward:
                forward = t("markers.voice")
        if message.message_type == "merge_forward":
            if not group and self.settings.value.private_require_keyword:
                return
            forward = (
                await self.transport.read_forward(message.message_id)
                if self.transport else t("markers.forward", id=message.message_id)
            )
        if (not group or ctx.collaborative) and message.message_type in {"image", "file"} and self.transport and self.dm is not None:
            if not group and settings.private_require_keyword:
                return
            from shiritaibot.llm.media import MAX_DOWNLOAD_BYTES, cache_image, sniff

            try:
                data = await self.transport.read_attachment(message)
                if data and len(data) <= MAX_DOWNLOAD_BYTES:
                    key = uid()
                    mime = sniff(data) if message.message_type == "image" else None
                    filename = message.attachment_name or ("image." + mime.split("/")[-1] if mime else "attachment")
                    path = await asyncio.to_thread(save_inbox, self.dm.workspace(ctx), key, filename, data)
                    forward = t("commands.dm.attachment", path=path)
                    if mime:
                        await asyncio.to_thread(cache_image, self.store.home / "media" / key, data)
                        await self.store.put("qq_file", key, {"data": {}}, session)
                        forward += "\n" + t("markers.imageRef", ref=key, name=filename)
            except (OSError, TimeoutError, PublicError) as exc:
                self.log.warning(Text("adapters.feishu.log.messageFailed", name=describe_error(exc)))
            if not forward:
                forward = t("commands.dm.attachmentUnavailable")
        if group and cfg.feishu_group_context:
            seq = await self.store.record_group(
                session,
                event_id,
                message.sender_id,
                "",
                forward or text,
                bool(prefix or mentioned_command or voice_wake),
                memory_profile=ctx.memory_profile,
            )
            ctx = replace(ctx, group_input_seqs=(seq,))
        if prefix:
            text = text[len(prefix) :].lstrip(" ，,：:！!、\t\n") or prefix  # i18n: ok (separators in either language)
        settings = self.settings.value
        keyword = settings.matches_wake_keyword(text)
        if not group:
            rest = settings.strip_wake_prefix(text)
            if rest != text and (
                rest.startswith("/")
                or rest.lower() in STOP_WORDS
                or _match_approval(rest) is not None
                or self.permissions.menu.accepts(channel, rest)
            ):
                text = rest
        if not group and (matched := _match_approval(text)) is not None:
            allow, key, feedback = matched
            try:
                await self.permissions.resolve(key, allow, approver=ctx, feedback=feedback)
                await self.reply(session, t("adapters.feishu.approvalHandled"))
            except PublicError as exc:
                await self.reply(session, str(exc))
            return
        if not group and await self.permissions.menu.reply(channel, text, approver=ctx):
            return
        if (
            not group
            and settings.private_require_keyword
            and not keyword
            and not text.startswith("/")
            and text.lower() not in STOP_WORDS
        ):
            return
        if self.active_context is not None and not self.active_context(ctx):
            return
        event = MessageEvent(
            session,
            text,
            message.sender_id,
            platform="feishu",
            adapter=cfg.id,
            group_id=message.chat_id if group else "",
            message_id=message.message_id,
            is_owner=owner, user_id=ctx.user_id, user_tier=ctx.user_tier, channel_ref=channel,
            user_grants=ctx.user_grants.copy(), user_autonomy=ctx.user_autonomy.copy(),
            user_name=ctx.user_name, verified_owner=ctx.verified_owner,
            segments=feishu_segments(message.message_type, text, message.attachment_key,
                                     message.attachment_name, message.message_id),
            raw=message.raw,
        )
        if (group and not (prefix or mentioned_command or voice_wake)) or (
            not group and settings.private_require_keyword and not keyword
            and text.startswith("/") and not slash_command(text)
        ):
            if group and not self.group_command_allowed(message):
                # Group chatter without a wake word (attachments included) still reaches
                # plugin listeners, as on OneBot, but never the model.
                if self.hooks is not None:
                    event.is_wake = False
                    await self.hooks.dispatch(event)
                return
            if self.hooks is not None and await self.hooks.dispatch_command(event):
                return
            if builtin_slash(text):
                await self.runtime.submit(ctx, text)
            return
        if self.hooks is not None and await self.hooks.dispatch(event):
            return
        await self.runtime.submit(ctx, forward or text)

    def can_deliver(self, kind: str, target: str) -> bool:
        binding, _, recipient = target.partition("/")
        return (
            binding == self.config.feishu_binding
            and bool(recipient)
            and (
                self.settings.value.access.group_allowed(self.config, recipient)
                if kind == "group"
                else kind == "private" and self.settings.value.dm_allowed(self.config, recipient)
            )
        )

    async def send_text(self, kind: str, target: str, text: str, request_id: str) -> dict:
        assert self.transport is not None
        recipient = target.partition("/")[2]
        return await self.transport.send_text(
            text,
            chat_id=recipient if kind == "group" else "",
            open_id=recipient if kind == "private" else "",
            request_id=request_id,
        )

    async def send_image(self, kind: str, target: str, data: bytes, request_id: str) -> dict:
        assert self.transport is not None
        return await self.transport.send_image(
            data,
            target.partition("/")[2],
            "chat_id" if kind == "group" else "open_id",
            request_id,
        )

    async def read_resource(self, message_id: str, key: str, kind: str, max_bytes: int) -> bytes:
        if (
            self.transport is None or kind not in {"image", "file"}
            or not FEISHU_KEY.fullmatch(key) or not FEISHU_MESSAGE.fullmatch(message_id)
        ):
            raise PublicError("plugins.download.unsupported")
        try:
            return await self.transport.read_resource(message_id, key, kind, max_bytes)
        except ResourceTooLarge:
            raise PublicError("plugins.download.tooLarge", size=human_size(max_bytes)) from None
        except Exception:
            raise PublicError("plugins.download.failed") from None

    async def replied_segments(self, raw: dict) -> list[dict]:
        """Segments of the message this one replies to, only from the same chat."""
        message = (raw.get("event") or {}).get("message") or {}
        parent, chat = message.get("parent_id"), message.get("chat_id")
        if not isinstance(parent, str) or not parent or not chat or self.transport is None:
            return []
        try:
            payload = await self.transport.fetch_message(parent)
        except Exception:
            raise PublicError("plugins.reply.failed") from None
        if not isinstance(payload, dict):
            raise PublicError("plugins.reply.failed")
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        items = data.get("items") if isinstance(data, dict) else None
        item = next(
            (i for i in items or () if isinstance(i, dict) and i.get("message_id") == parent), None
        )
        if item is None:
            raise PublicError("plugins.reply.failed")
        if item.get("chat_id") != chat:
            raise PublicError("plugins.reply.otherChat")
        kind = item.get("msg_type")
        try:
            body = json.loads((item.get("body") or {}).get("content") or "{}")
        except (TypeError, ValueError):
            body = {}
        if not isinstance(body, dict):
            body = {}
        text = body["text"] if kind == "text" and isinstance(body.get("text"), str) else ""
        key = body.get("image_key" if kind == "image" else "file_key")
        name = body.get("file_name")
        return feishu_segments(
            str(kind), text, key if isinstance(key, str) else "",
            name if isinstance(name, str) else "", parent,
        )

    async def send_chat_file(self, kind: str, target: str, name: str, data: bytes, request_id: str) -> dict:
        """A file message in a chat: a group by chat_id, a private chat by open_id."""
        assert self.transport is not None
        return await self.transport.send_file(
            name, data,
            chat_id=target.partition("/")[2] if kind == "group" else "",
            open_id=target.partition("/")[2] if kind == "private" else "",
            request_id=request_id,
        )

    async def send_owner_file(self, name: str, data: bytes) -> dict:
        return await self.send_file(self.config.owner_id, name, data)

    async def send_file(self, actor: str, name: str, data: bytes) -> dict:
        transport = self.transport
        if transport is None or not self.settings.value.dm_allowed(self.config, actor):
            raise FeishuSendError("not_connected", uncertain=False)
        return await transport.send_file(name, data, open_id=actor)
