"""Adapter factories and transport-specific delivery policies."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from shiritaibot.adapters.feishu import Feishu
from shiritaibot.adapters.onebot11 import OneBot
from shiritaibot.adapters.qq_official import QQ_TEXT_LIMIT, QQOfficial
from shiritaibot.api.channel import ChannelHints, HintProvider, ReplyStream
from shiritaibot.config import AdapterConfig, is_feishu_session, is_qq_official_session
from shiritaibot.core import Context, current_reply
from shiritaibot.core.logs import get_logger
from shiritaibot.i18n import Text
from shiritaibot.meme.inject import meme_prompt
from shiritaibot.prompts import prompt

if TYPE_CHECKING:
    from .hub import AdapterHub


class Connection(Protocol):
    @property
    def status(self) -> str: ...
    async def run(self) -> None: ...


@dataclass(frozen=True)
class AdapterDriver:
    name: str
    connect: Callable[[AdapterConfig], Connection]
    deliver: Callable[[Any, dict, str, str], Awaitable[None]]
    matches: Callable[[str], bool] | None = None
    valid: Callable[[Any, str, dict], Awaitable[bool]] | None = None
    hints: HintProvider | None = None
    stream: Callable[[Context], Awaitable[ReplyStream | None]] | None = None
    markdown: Callable[[str], Awaitable[bool]] | None = None
    prepare: Callable[[dict, str, bool], None] | None = None
    text_limit: int = 3500
    captions: tuple[str, ...] = ()
    stickers: bool = False
    forward: bool = False


def sticker_hints(ctx: Context, settings, registry) -> ChannelHints:
    return ChannelHints(meme_prompt(settings), meme_prompt(settings, tool_guidance=False))


def feishu_hints(ctx: Context, settings, registry) -> ChannelHints:
    base = prompt("FEISHU_SESSION")
    tool = registry.tools.get("feishu_file_send")
    allowed = tool and registry.permissions.decision(ctx, tool) != "deny"
    return ChannelHints(base + (prompt("FEISHU_FILES") if allowed else ""), base)


def prepare_official(delivery: dict, channel: str, identity: bool) -> None:
    anchor = current_reply.get()
    if anchor is not None and anchor.session == channel:
        delivery.update(qq_reply_to=anchor.message_id, qq_reply_expires=anchor.expires)
        if identity:
            delivery.update(qq_id_reply=True, expires=anchor.expires)


def builtin_drivers(hub: AdapterHub) -> tuple[AdapterDriver, ...]:
    def onebot(cfg):
        get_logger(cfg.id).log(Text("adapters.log.oneBotStart", url=cfg.url))
        return OneBot(cfg, hub.vault, hub.store, hub.receive)

    def feishu(cfg):
        assert hub.runtime is not None and hub.permissions is not None
        get_logger(cfg.id).log("adapters.log.feishuStart")
        return Feishu(
            cfg, hub.vault, hub.store, hub.runtime, hub.permissions, hub.enqueue, hub.hooks,
            settings=hub.config, identity_notice=hub.identity_notice, voice=hub.voice,
            active_context=lambda ctx: hub.config.value.feishu_context_valid(ctx),
        )

    def official(cfg):
        logger = get_logger(cfg.id)
        logger.log("adapters.log.qqOfficialStart")
        return QQOfficial(cfg, hub.vault, hub.receive_qq_official, logger, hub.qq_lifecycle)

    async def valid_official(bot, channel, row):
        return (bot is None or isinstance(bot, QQOfficial)) and bool(
            row.get("qq_id_reply") or hub.config.value.active_qq_official_session(
                channel, friend=await hub.qq_dm_friend(channel)
            )
        )

    async def valid_feishu(bot, channel, row):
        return (bot is None or isinstance(bot, Feishu)) and hub.current_feishu_delivery(row)

    async def markdown(channel):
        binding = hub.config.value.active_qq_official_session(channel, friend=await hub.qq_dm_friend(channel))
        return bool(binding and binding.qq_markdown and channel.startswith("private:"))

    async def deliver_official(bot, row, kind, target):
        await hub.flush_qq_official(bot, row, kind, target.rpartition("/")[2])

    return (
        AdapterDriver("onebot11", onebot, hub.deliver_onebot, hints=sticker_hints,
                      captions=("image",), stickers=True, forward=True),
        AdapterDriver("feishu", feishu, hub.flush_feishu, matches=is_feishu_session,
                      valid=valid_feishu, hints=feishu_hints),
        AdapterDriver("qq_official", official, deliver_official, matches=is_qq_official_session,
                      valid=valid_official, hints=sticker_hints, stream=hub.official_stream,
                      markdown=markdown, prepare=prepare_official, text_limit=QQ_TEXT_LIMIT,
                      captions=("image", "file"), stickers=True),
    )
