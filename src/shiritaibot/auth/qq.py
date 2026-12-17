"""QQ 会话绑定、收件人范围和消息归属。读取和发送共用同一目标解析器。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal, overload

from shiritaibot.adapters.onebot11 import OneBot
from shiritaibot.adapters.qq_official import OPEN_ID, QQOfficial
from shiritaibot.auth.access import Service
from shiritaibot.config import is_feishu_session, is_qq_official_session
from shiritaibot.core import Context, PublicError


class QQSession:
    def __init__(self, app):
        self.app = app
        self.send = Service(self.can_send_to_chat, limit=self._recipient_error)
        self.read = Service(self.can_read_chat)
        self.account = Service(self.can_operate_account, visibility="owner_any")
        self.recall = Service(lambda ctx: self.can_operate_account(ctx) or self.official_owner(ctx), visibility="owner_any")
        self.group_admin = Service(self.group_admin_tools, visibility="owner_any")
        self.download = Service(self.can_download)

    def require_account(self, ctx: Context) -> None:
        if not self.owner_agent(ctx):
            raise PublicError("tools.qq.ownerAgentOnly")

    def wakeup(self, ctx, args):
        return bool(args.get("is_wakeup") and self.owner_agent(ctx))

    def passive_only(self, ctx):
        return not self.owner_agent(ctx)

    def can_download(self, ctx: Context) -> bool:
        return ctx.access.team_agent or self.qq_context(ctx) and (
            ctx.mode == "agent" or isinstance(self.session_bot(ctx), QQOfficial)
            or (self.own_private(ctx) is not None and self.session_bot(ctx) is not None)
        )

    def qq_context(self, ctx: Context) -> bool:
        return not is_feishu_session(ctx.channel)

    def connected(self, ctx: Context) -> bool:
        return self.qq_context(ctx) and not is_qq_official_session(ctx.channel) and any(
            isinstance(bot, OneBot) and bot.status == "connected"
            for bot in self.app.adapters.instances.values()
        )

    def owner_agent(self, ctx: Context) -> bool:
        return ctx.access.account_agent

    def own_chat(self, ctx: Context) -> tuple[str, str] | None:
        """The chat this session belongs to, as (private|group, id)."""
        parts = ctx.channel.split(":")
        if is_qq_official_session(ctx.channel):
            if self.app.config.value.active_qq_official_session(ctx.channel, friend=ctx.dm_friend):
                return parts[0], parts[2].rsplit("/", 1)[-1]
            return None
        if len(parts) == 3 and parts[0] in {"private", "group"} and re.fullmatch(r"[1-9][0-9]*", parts[2]):
            return parts[0], parts[2]
        return None

    def own_private(self, ctx: Context) -> tuple[str, str] | None:
        scope = self.own_chat(ctx)
        if not ctx.group and not ctx.background and scope == ("private", ctx.actor):
            return scope
        return None

    def session_bot(self, ctx: Context) -> OneBot | QQOfficial | None:
        if self.own_chat(ctx) is None:
            return None
        bot = self.app.adapters.instances.get(ctx.channel.split(":")[1])
        platform = QQOfficial if is_qq_official_session(ctx.channel) else OneBot
        return bot if isinstance(bot, platform) and bot.status == "connected" else None

    def chat_bot_for(self, ctx: Context) -> OneBot | QQOfficial:
        bot = self.session_bot(ctx)
        if bot is None:
            raise PublicError("tools.qq.sessionAdapterUnavailable")
        return bot

    def can_operate_account(self, ctx: Context) -> bool:
        return self.owner_agent(ctx) and self.connected(ctx)

    def can_send_to_chat(self, ctx: Context) -> bool:
        return self.can_operate_account(ctx) or (
            self.own_private(ctx) is not None and self.session_bot(ctx) is not None
        ) or (
            self.qq_context(ctx) and self.owner_agent(ctx)
            and (isinstance(self.session_bot(ctx), QQOfficial) or (
                self.own_chat(ctx) is None and any(
                    isinstance(bot, QQOfficial) and bot.status == "connected"
                    for bot in self.app.adapters.instances.values()
                )
            ))
        )

    def can_read_chat(self, ctx: Context) -> bool:
        return self.connected(ctx) and (
            self.can_send_to_chat(ctx) or (ctx.mode == "agent" and isinstance(self.session_bot(ctx), OneBot))
        )

    @overload
    def bot_for(self, ctx: Context, args: dict, *, official: Literal[False] = False) -> OneBot: ...

    @overload
    def bot_for(self, ctx: Context, args: dict, *, official: bool) -> OneBot | QQOfficial: ...

    def bot_for(self, ctx: Context, args: dict, *, official: bool = False) -> OneBot | QQOfficial:
        self.require_account(ctx)
        current = self.session_bot(ctx)
        use_official = official and (
            is_qq_official_session(ctx.channel)
            or isinstance(self.app.adapters.instances.get(args.get("adapter", "")), QQOfficial)
            or (not args.get("adapter") and current is None and not self.connected(ctx))
        )
        platform = QQOfficial if use_official else OneBot
        instances = {
            key: bot for key, bot in self.app.adapters.instances.items() if isinstance(bot, platform)
        }
        adapter = args.get("adapter", "")
        if not adapter:
            parts = ctx.channel.split(":")
            if len(parts) == 3 and parts[0] in {"private", "group"} and parts[1] in instances:
                adapter = parts[1]
            else:
                ready = [key for key, bot in instances.items() if bot.status == "connected"]
                if not ready:
                    raise PublicError("tools.qq.noAdapter")
                if len(ready) > 1:
                    raise PublicError("tools.qq.chooseAdapter", options=', '.join(ready))
                adapter = ready[0]
        bot = instances.get(adapter)
        if not bot or bot.status != "connected":
            raise PublicError("tools.qq.adapterMissing", adapter=adapter)
        return bot

    def _recipient_error(self, ctx: Context, args: dict) -> str | None:
        if self.owner_agent(ctx):
            return None
        if not self._matches(self.own_private(ctx), ctx, args):
            return "tools.qq.sendToOwnPrivate"
        if any("message_id" not in node and ("name" in node or "user_id" in node)
               for node in args.get("nodes", []) if isinstance(node, dict)):
            return "tools.qq.forwardOwnIdentity"
        return None

    @staticmethod
    def _matches(scope, ctx, args):
        return (
            scope is not None and args.get("target", "current") in ("current", scope[0])
            and ("id" not in args or str(args["id"]) == scope[1])
            and ("adapter" not in args or args["adapter"] == ctx.channel.split(":")[1])
        )

    @overload
    async def chat_destination(
        self, ctx: Context, args: dict, *, sending: bool, official: Literal[False] = False,
    ) -> tuple[OneBot, str, int]: ...

    @overload
    async def chat_destination(
        self, ctx: Context, args: dict, *, sending: bool, official: bool,
    ) -> tuple[OneBot | QQOfficial, str, int | str]: ...

    async def chat_destination(
        self,
        ctx: Context, args: dict, *, sending: bool, official: bool = False,
    ) -> tuple[OneBot | QQOfficial, str, int | str]:
        target = args.get("target", "current")
        if self.owner_agent(ctx) and target != "current":
            if "id" not in args:
                raise PublicError("tools.qq.targetIdRequired")
            bot = self.bot_for(ctx, args, official=official)
            if isinstance(bot, QQOfficial):
                recipient = str(args["id"]).removeprefix(f"qqofficial.{bot.config.app_id}/")
                if not OPEN_ID.fullmatch(recipient):
                    raise PublicError("tools.qq.invalidOfficialTarget")
                session = bot.config.session(recipient, group=target == "group")
                friend = target == "private" and await self.app.adapters.qq_dm_friend(session)
                if not self.app.config.value.active_qq_official_session(session, friend=friend):
                    raise PublicError("tools.qq.officialTargetDenied")
                return bot, target, recipient
            return bot, target, self.numeric_id(args["id"])

        if self.own_chat(ctx) is None:
            # Background and web sessions have no chat to fall back on: "current" is meaningless.
            raise PublicError("tools.qq.noOwnChat")

        scope = self.own_private(ctx) if sending and not self.owner_agent(ctx) else self.own_chat(ctx)
        if scope is None or not self._matches(scope, ctx, args):
            raise PublicError("tools.qq.sendToOwnPrivate" if sending else "tools.qq.readOwnChat")
        bot = self.chat_bot_for(ctx)
        if isinstance(bot, QQOfficial) and not official:
            raise PublicError("tools.qq.adapterUnavailable")
        return bot, scope[0], scope[1] if isinstance(bot, QQOfficial) else int(scope[1])

    def numeric_id(self, value) -> int:
        try:
            return int(value)
        except (ValueError, TypeError):
            raise PublicError("tools.qq.numericId") from None

    def official_owner(self, ctx: Context) -> bool:
        return self.owner_agent(ctx) and isinstance(self.session_bot(ctx), QQOfficial)

    def group_admin_tools(self, ctx: Context) -> bool:
        bot = self.session_bot(ctx)
        return self.can_operate_account(ctx) or (
            self.owner_agent(ctx) and isinstance(bot, QQOfficial) and bot.config.qq_group_management
        )

    async def private_message(self, bot: OneBot, peer: str, message_id: int) -> dict:
        raw = await bot.call("get_msg", {"message_id": message_id})
        sender = str((raw.get("sender") or {}).get("user_id") or "")
        is_private = raw.get("message_type") == "private" and raw.get("group_id") in (None, "", 0, "0")
        if is_private and sender == peer:
            return raw
        if is_private and bot.self_id and sender == str(bot.self_id):
            # The sender alone does not identify a bot reply's conversation.
            data = await bot.call(
                "get_friend_msg_history", {"user_id": int(peer), "count": 50, "message_seq": 0}
            )
            if any(str(message.get("message_id")) == str(message_id) for message in data.get("messages", [])):
                return raw
        raise PublicError("tools.qq.readOwnChat")

    def message_bot(self, ctx, args) -> OneBot:
        if self.owner_agent(ctx) or not self.own_chat(ctx):
            return self.bot_for(ctx, args)
        bot = self.chat_bot_for(ctx)
        if not isinstance(bot, OneBot):
            raise PublicError("tools.qq.adapterUnavailable")
        return bot

    async def message(self, ctx, args):
        bot = self.message_bot(ctx, args)
        if self.owner_agent(ctx):
            return bot, await bot.call("get_msg", {"message_id": args["message_id"]})
        scope = self.own_chat(ctx)
        if not scope:
            raise PublicError("tools.qq.readOwnChat")
        if scope[0] == "private":
            return bot, await self.private_message(bot, scope[1], args["message_id"])
        raw = await bot.call("get_msg", {"message_id": args["message_id"]})
        if str(raw.get("group_id") or "") != scope[1]:
            raise PublicError("tools.qq.readOwnChat")
        return bot, raw

    async def reference(self, ctx, bot, recipient, message_id):
        if self.owner_agent(ctx):
            return
        if isinstance(bot, QQOfficial):
            if ctx.reply_anchor is None or ctx.reply_anchor.message_id != message_id:
                raise PublicError("tools.qq.readOwnChat")
        else:
            await self.private_message(bot, str(recipient), message_id)

    async def forward_nodes(self, ctx, bot, recipient, nodes):
        if not self.owner_agent(ctx):
            for node in nodes:
                if "message_id" in node:
                    await self.reference(ctx, bot, recipient, node["message_id"])
                elif "name" in node or "user_id" in node:
                    raise PublicError("tools.qq.forwardOwnIdentity")
        return nodes

    def download_result(self, ctx, result):
        if not ctx.access.account:
            result["path"] = Path(result["path"]).relative_to(ctx.files(self.app.home).workspace).as_posix()
        return result

    def managed_group(self, bot: QQOfficial, value) -> str:
        group = str(value)
        if not bot.config.qq_group_management or not self.app.config.value.access.group_allowed(bot.config, group):
            raise PublicError("tools.qq.adapterUnavailable")
        return bot.destination("group", group)

    async def recall_target(self, ctx, args):
        bot, kind, target = await self.chat_destination(ctx, args, sending=True, official=True)
        if not isinstance(bot, QQOfficial):
            raise PublicError("tools.qq.adapterUnavailable")
        target = str(target)
        session = bot.config.session(target, group=kind == "group")
        message_id = str(args["message_id"])
        if not await self.app.adapters.known_qq_receipt(session, message_id):
            raise PublicError("tools.qq.officialOwnMessage")
        return bot, kind, target, message_id

    def owns_request(self, bot, row):
        if isinstance(bot, QQOfficial):
            return (
                row.get("app_id") == bot.config.app_id and row["adapter"] == bot.config.id
                and self.app.config.value.access.group_allowed(bot.config, row["group_id"])
            )
        return not row.get("app_id")

    async def request(self, ctx, key):
        row = await self.app.store.get("qq_request", key)
        bot = self.chat_bot_for(ctx) if is_qq_official_session(ctx.channel) else None
        if not row or not self.owns_request(bot, row):
            raise PublicError("tools.qq.requestMissing")
        return row, bot if isinstance(bot, QQOfficial) else None

    def remote_image(self, ctx, value):
        if not value.startswith("https://"):
            return False
        if not self.owner_agent(ctx):
            raise PublicError("tools.qq.sendSessionPathDenied")
        return True
