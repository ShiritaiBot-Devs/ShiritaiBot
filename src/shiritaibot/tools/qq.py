"""QQ actions over OneBot 11 / NapCat: chat, friends and group management."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import TypeGuard
from zoneinfo import ZoneInfo

import httpx

from shiritaibot.adapters.dm import attachment_name
from shiritaibot.adapters.onebot11 import (
    OneBot,
    describe,
    file_ref,
    forward_node,
    mentions_bot,
    qq_download_url,
    segments,
)
from shiritaibot.adapters.qq_official import OPEN_ID, QQ_TEXT_LIMIT, QQOfficial, cdn_url
from shiritaibot.auth.guards import SENSITIVE_DIRS as SENSITIVE_DIRS
from shiritaibot.auth.guards import is_sensitive as is_sensitive
from shiritaibot.auth.qq import QQSession
from shiritaibot.config import is_qq_official_session
from shiritaibot.core import ActionAssessment, Context, PublicError, Tool, fingerprint, now
from shiritaibot.core import session_dir as session_dir
from shiritaibot.core.logs import brief
from shiritaibot.i18n import t
from shiritaibot.llm.media import locked_qq_file, read_qq_original, record_qq_expiry
from shiritaibot.tools import TEXT, schema

ADAPTER = {
    "type": "string",
    "maxLength": 100,
    "description": "tools.qq.param.adapter",
}
ID = {"type": "integer", "minimum": 1}
MESSAGE_ID = {"type": "integer", "description": "tools.qq.param.messageId"}
OPENID = {"type": "string", "pattern": OPEN_ID.pattern, "minLength": 1, "maxLength": 128}
QQ_ID = {"anyOf": [ID, OPENID]}
QQ_MESSAGE_ID = {"anyOf": [MESSAGE_ID, {"type": "string", "minLength": 1, "maxLength": 512}]}
CHAT = {
    "target": {
        "type": "string",
        "enum": ["current", "private", "group"],
        "description": "tools.qq.param.chatTarget",
    },
    "id": {**ID, "description": "tools.qq.param.target"},
}
AT = {"anyOf": [ID, {"type": "string", "enum": ["all"]}]}
PATH = {
    "type": "string",
    "minLength": 1,
    "maxLength": 2000,
    "description": (
        "tools.qq.param.file"
    ),
}
IMAGE = {
    **PATH,
    "description": "tools.qq.param.image",
}
MAX_UPLOAD = 30 * 1024 * 1024
MAX_DOWNLOAD = 50 * 1024 * 1024


def _decode_file(encoded: str, limit: int | None = None) -> bytes:
    limit = MAX_DOWNLOAD if limit is None else limit
    encoded = encoded.removeprefix("base64://")
    if len(encoded) > 4 * ((limit + 2) // 3):
        raise PublicError("tools.qq.fileTooLarge50")
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise PublicError("tools.qq.invalidBase64") from None
    if len(data) > limit:
        raise PublicError("tools.qq.fileTooLarge50")
    return data


async def qq_file_source(
    bot: OneBot, group_id: str, data: dict, limit: int | None = None, *, expired_url_hash: str = ""
) -> str | bytes:
    """Resolve an allowlisted CDN link or fetch bytes from the configured OneBot.

    ``limit`` (default 50 MiB) caps what ``get_file`` may return; callers still cap a
    CDN download."""
    limit = MAX_DOWNLOAD if limit is None else limit

    def usable(url: object) -> TypeGuard[str]:
        return (
            isinstance(url, str) and qq_download_url(url)
            and (not expired_url_hash or fingerprint(url) != expired_url_hash)
        )

    if usable(data.get("url")):
        return data["url"]
    file_id = data.get("file_id") or data.get("id")
    if not file_id:
        raise PublicError("tools.qq.fileExpired" if expired_url_hash else "tools.qq.fileNoSource")
    try:
        declared_size = int(data.get("file_size") or 0)
    except (ValueError, TypeError):
        declared_size = 0
    if declared_size > limit:
        raise PublicError("tools.qq.fileTooLarge50")

    action = "get_group_file_url" if group_id else "get_private_file_url"
    params = {"file_id": file_id}
    if group_id:
        params.update(group_id=int(group_id), busid=data.get("busid", 0))
    try:
        result = await bot.call(action, params)
        url = result.get("url") if isinstance(result, dict) else None
        if usable(url):
            return url
    except (PublicError, TimeoutError):
        pass

    result = await bot.get_file(str(file_id), limit)
    url = result.get("url")
    if usable(url):
        return url
    # NapCat can return the bytes even when its URL is empty and "file" is a local path.
    encoded = result.get("base64")
    if isinstance(encoded, str) and encoded:
        return await asyncio.to_thread(_decode_file, encoded, limit)
    if encoded == "" and str(result.get("file_size")) == "0" and result.get("file"):
        return b""
    raise PublicError("tools.qq.noDownload")


async def download_qq_file(app, session: str, ref: str, *, friend: bool = False, ctx=None) -> dict:
    """Fetch a session-bound QQ file reference into the session's download folder."""
    ref = ref.strip()
    # The model can copy the filename along with the ID from the attachment marker.
    ref_with_name = re.match(r"([0-9a-f]{32})\s*:", ref)
    if ref_with_name:
        ref = ref_with_name[1]
    row = await app.store.get("qq_file", ref)
    if not row:
        raise PublicError("tools.qq.fileRefMissing")
    if bool(row.get("team")) != bool(ctx and ctx.collaborative):
        raise PublicError("tools.qq.fileRefOtherSession")
    if row["scope"] != session:
        if not ctx or not ctx.collaborative:
            raise PublicError("tools.qq.fileRefOtherSession")
        source_ctx = await app.registry.permissions.stored_target_context(row["scope"])
        if not app.registry.permissions.context(source_ctx).collaborative:
            raise PublicError("tools.qq.fileRefOtherSession")
        session = row["scope"]
        friend = source_ctx.dm_friend
    thread = await app.store.dm.session(session) if session.startswith("sess:") else {}
    channel = thread.get("channel_ref", session)
    cached = app.home / "media" / ref
    async with locked_qq_file(app.store, cached, row) as current:
        if not current:
            raise PublicError("tools.qq.fileRefOtherSession")
        row = current
        source = await asyncio.to_thread(read_qq_original, cached, row)
    # Feishu also stores local image refs as qq_file, without a OneBot adapter.
    bot = app.adapters.instances.get(row.get("adapter", "")) if source is None else None
    data = row["data"]
    expired = row.get("expired_image_url_hash", "")
    if source is not None:
        if len(source) > MAX_DOWNLOAD:
            raise PublicError("tools.qq.fileTooLarge50")
    elif isinstance(bot, QQOfficial) and is_qq_official_session(channel):
        if not app.config.value.active_qq_official_session(channel, friend=friend):
            raise PublicError("tools.qq.adapterUnavailable")
        source = cdn_url(data.get("url"))
        if not source:
            raise PublicError("tools.qq.fileNoSource")
        if expired and fingerprint(source) == expired:
            raise PublicError("tools.qq.fileExpired")
    elif isinstance(bot, OneBot) and not is_qq_official_session(channel):
        source = await qq_file_source(bot, row["group_id"], data, expired_url_hash=expired)
    else:
        raise PublicError("tools.qq.adapterUnavailable")
    # Land downloads inside the session workspace so sandboxed main-loop
    # sessions (which mount only their workspace) can read them directly.
    workspace = ctx.files(app.home).workspace if ctx else session_dir(app.home, "workspaces", session)
    folder = workspace / "downloads"
    if folder.resolve() != folder.absolute():
        raise PublicError("tools.workspaceRedirected")
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
    stream = await asyncio.to_thread(
        tempfile.NamedTemporaryFile, dir=folder, suffix=".part", delete=False
    )
    temp = Path(stream.name)
    digest, size = hashlib.sha256(), 0

    async def download(url: str) -> bool:
        nonlocal size
        async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
            async with client.stream("GET", url) as response:
                if await record_qq_expiry(response, app.store, ref, session, url):
                    return False  # No bytes written, safe to try a fresh source once.
                response.raise_for_status()
                async for chunk in response.aiter_bytes(65536):
                    size += len(chunk)
                    if size > MAX_DOWNLOAD:
                        raise PublicError("tools.qq.fileTooLarge50")
                    digest.update(chunk)
                    await asyncio.to_thread(stream.write, chunk)
        return True

    try:
        try:
            if isinstance(source, str) and not await download(source):
                if not isinstance(bot, OneBot) or source != data.get("url"):
                    raise PublicError("tools.qq.fileExpired")
                source = await qq_file_source(bot, row["group_id"], data, expired_url_hash=fingerprint(source))
                if isinstance(source, str) and not await download(source):
                    raise PublicError("tools.qq.fileExpired")
            if isinstance(source, bytes):
                size = len(source)
                digest.update(source)
                await asyncio.to_thread(stream.write, source)
        finally:
            await asyncio.to_thread(stream.close)
        name = str(data.get("name") or data.get("file") or "file")
        safe_name = attachment_name(name)
        target = folder / f"{digest.hexdigest()[:16]}_{safe_name}"
        await asyncio.to_thread(temp.replace, target)
        return {
            "path": str(target),
            "bytes": size,
            "sha256": digest.hexdigest(),
            "name": data.get("name") or data.get("file") or "file",
        }
    finally:
        await asyncio.to_thread(temp.unlink, missing_ok=True)


def qq_tools(app) -> list[Tool]:
    qq = QQSession(app)

    async def official_send(ctx, bot, kind, target, deliver, *, passive_only=False):
        session = bot.config.session(target, group=kind == "group")
        receipt = await app.adapters.send_qq(
            bot, session, kind, target, deliver, ctx.reply_anchor, passive_only=passive_only,
        )
        await app.adapters.record_qq_receipt(session, receipt)
        return receipt

    def stamp(value) -> str | None:
        if not value:
            return None
        zone = ZoneInfo(app.config.value.proactive.timezone)
        return datetime.fromtimestamp(int(value), zone).isoformat(timespec="seconds")

    async def local_file(ctx: Context, value: str) -> tuple[Path, bytes]:
        return await asyncio.to_thread(ctx.files(app.home).attachment, value, MAX_UPLOAD)

    async def media(ctx: Context, value: str) -> str:
        if qq.remote_image(ctx, value):
            return value
        _, content = await local_file(ctx, value)
        return "base64://" + base64.b64encode(content).decode()

    async def render(ctx: Context, bot, message: dict, group_id: str = "") -> dict:
        """Normalize a OneBot message; files become session-bound download refs."""
        parts = segments(message.get("message", message.get("content", [])))
        sender = message.get("sender") or {}
        group_id = str(message.get("group_id") or group_id or "")
        files, reply = [], None
        for part in parts:
            data, kind = part.get("data", {}), part.get("type")
            if kind == "file" or (kind in {"image", "video"} and data.get("url")):
                ref = await file_ref(app.store, bot.config.id, group_id, data, ctx.session, team=ctx.collaborative)
                files.append(
                    {"ref": ref, "kind": kind, "name": data.get("name") or data.get("file")}
                )
            elif kind == "reply":
                reply = data.get("id")
        return {
            "message_id": message.get("message_id"),
            "message_seq": message.get("message_seq"),
            "time": stamp(message.get("time")),
            "sender": {
                "user_id": sender.get("user_id", message.get("user_id")),
                "name": sender.get("card") or sender.get("nickname", ""),
            },
            "text": describe(parts),
            **({"mentions_bot": mentions_bot(parts, bot.self_id)} if group_id else {}),
            "reply_to": reply,
            "files": files,
        }

    async def record_sent(bot, kind: str, target: int, receipt: dict, text: str) -> None:
        if kind == "group" and app.config.value.group_context.enabled and text:
            session = bot.config.session(str(target), group=True)
            await app.store.record_group(
                session,
                f"{bot.config.id}:{receipt.get('message_id')}",
                bot.self_id,
                app.config.value.assistant_name,
                text,
                False,
                memory_profile=app.config.value.session_memory(session),
            )

    # --- chat ---

    async def message_send(ctx, args):
        bot, target, recipient = await qq.chat_destination(ctx, args, sending=True, official=True)
        if isinstance(bot, QQOfficial):
            recipient = str(recipient)
            if args.get("at"):
                raise PublicError("tools.qq.officialAt")
            if not args.get("text") and not args.get("images"):
                raise PublicError("tools.qq.emptyMessage")
            reference = str(args.get("reply_to", ""))
            if reference:
                await qq.reference(ctx, bot, recipient, reference)
            wakeup = qq.wakeup(ctx, args)
            receipts = []
            passive_only = qq.passive_only(ctx)
            text = args.get("text", "")
            for start in range(0, len(text), QQ_TEXT_LIMIT):
                part = text[start : start + QQ_TEXT_LIMIT]
                receipts.append(await official_send(ctx, bot, target, recipient, lambda mid, seq: bot.send_text(
                    target, recipient, part, mid, seq, reference=reference, wakeup=wakeup,
                    markdown=bot.config.qq_markdown,
                ), passive_only=passive_only))
            for image in args.get("images", []):
                if qq.remote_image(ctx, image):
                    content, name = image, ""
                else:
                    path, content = await local_file(ctx, image)
                    name = path.name
                uploaded = await bot.upload(target, recipient, 1, content, name)
                receipts.append(await official_send(ctx, bot, target, recipient, lambda mid, seq: bot.send(
                    target, recipient, uploaded, mid, seq, reference=reference, wakeup=wakeup,
                ), passive_only=passive_only))
            return {**receipts[-1], "message_ids": [item["message_id"] for item in receipts]}
        message = []
        if "reply_to" in args:
            reply_to = qq.numeric_id(args["reply_to"])
            await qq.reference(ctx, bot, recipient, reply_to)
            message.append({"type": "reply", "data": {"id": str(reply_to)}})
        for member_id in args.get("at", []) if target == "group" else []:
            message.append({"type": "at", "data": {"qq": str(member_id)}})
        if args.get("text"):
            message.append({"type": "text", "data": {"text": args["text"]}})
        for image in args.get("images", []):
            message.append({"type": "image", "data": {"file": await media(ctx, image)}})
        if not any(part["type"] in {"text", "image", "at"} for part in message):
            raise PublicError("tools.qq.emptyMessage")
        group = target == "group"
        receipt = await bot.call(
            "send_group_msg" if group else "send_private_msg",
            {"group_id" if group else "user_id": recipient, "message": message},
        )
        await record_sent(bot, target, int(recipient), receipt, describe(message))
        return {"message_id": receipt.get("message_id")}

    async def file_send(ctx, args):
        bot, target, recipient = await qq.chat_destination(ctx, args, sending=True, official=True)
        path, content = await local_file(ctx, args["path"])
        if isinstance(bot, QQOfficial):
            recipient = str(recipient)
            if args.get("folder"):
                raise PublicError("tools.qq.officialFolder")
            name = args.get("name") or path.name
            file_type = {"image": 1, "video": 2, "voice": 3, "file": 4}[args.get("media_type", "file")]
            media = await bot.upload(target, recipient, file_type, content, name)
            receipt = await official_send(ctx, bot, target, recipient, lambda mid, seq: bot.send(
                target, recipient, media, mid, seq,
            ), passive_only=qq.passive_only(ctx))
            return {"sent": True, "name": name, "bytes": len(content), **receipt}
        params = {
            "file": "base64://" + base64.b64encode(content).decode(),
            "name": args.get("name") or path.name,
        }
        if target == "group":
            if args.get("folder"):
                params["folder"] = args["folder"]
            await bot.call("upload_group_file", {"group_id": recipient, **params})
        else:
            await bot.call("upload_private_file", {"user_id": recipient, **params})
        return {"sent": True, "name": params["name"], "bytes": len(content)}

    async def message_get(ctx, args):
        bot, raw = await qq.message(ctx, args)
        return await render(ctx, bot, raw)

    async def message_history(ctx, args):
        bot, target, recipient = await qq.chat_destination(ctx, args, sending=False)
        count = args.get("count", 20)
        params = {"count": count, "message_seq": args.get("before_seq", 0)}
        if target == "group":
            data = await bot.call("get_group_msg_history", {"group_id": recipient, **params})
        else:
            data = await bot.call("get_friend_msg_history", {"user_id": recipient, **params})
        group_id = str(recipient) if target == "group" else ""
        messages = [await render(ctx, bot, m, group_id) for m in data.get("messages", [])]
        oldest = messages[0] if messages else {}
        return {
            "messages": messages,
            "next_before_seq": oldest.get("message_seq") or oldest.get("message_id")
            if len(messages) >= count
            else None,
            "note": t("tools.qq.note.message"),
        }

    async def message_recall(ctx, args):
        bot = qq.bot_for(ctx, args, official=True)
        if isinstance(bot, QQOfficial):
            bot, kind, target, message_id = await qq.recall_target(ctx, args)
            await bot.recall(kind, target, message_id)
        else:
            await bot.call("delete_msg", {"message_id": qq.numeric_id(args["message_id"])})
        return {"recalled": True}

    async def forward_send(ctx, args):
        bot, target, recipient = await qq.chat_destination(ctx, args, sending=True)
        nodes = []
        for node in await qq.forward_nodes(ctx, bot, recipient, args["nodes"]):
            if "message_id" in node:
                nodes.append({"type": "node", "data": {"id": str(node["message_id"])}})
            elif node.get("text"):
                nodes.append(
                    forward_node(
                        [{"type": "text", "data": {"text": node["text"]}}],
                        str(node.get("user_id") or bot.self_id),
                        node.get("name") or app.config.value.assistant_name,
                    )
                )
            else:
                raise PublicError("tools.qq.forwardNode")
        group = target == "group"
        receipt = await bot.call(
            "send_group_forward_msg" if group else "send_private_forward_msg",
            {"group_id" if group else "user_id": recipient, "messages": nodes},
        )
        return {"message_id": receipt.get("message_id"), "forward_id": receipt.get("res_id")}

    async def forward_get(ctx, args):
        bot = qq.message_bot(ctx, args)
        data = await bot.call("get_forward_msg", {"message_id": args["id"], "id": args["id"]})
        return {
            "messages": [await render(ctx, bot, m) for m in data.get("messages", [])],
            "note": t("tools.qq.note.forward"),
        }

    # --- friends ---

    async def friend_list(ctx, args):
        friends = await qq.bot_for(ctx, args).call("get_friend_list", {})
        return [
            {"user_id": f.get("user_id"), "nickname": f.get("nickname"), "remark": f.get("remark")}
            for f in friends
        ]

    async def friend_delete(ctx, args):
        bot = qq.bot_for(ctx, args)
        await bot.call("delete_friend", {"user_id": args["user_id"]})
        if hasattr(bot, "invalidate_friends"):
            bot.invalidate_friends()
        return {"deleted": True}

    async def request_list(ctx, args):
        bot = qq.session_bot(ctx)
        status = args.get("status", "pending")
        rows = await app.store.list("qq_request", limit=200)
        return [
            {k: v for k, v in row.items() if k not in {"flag", "scope"}}
            for row in rows
            if status == "all" or row["status"] == status
            if qq.owns_request(bot, row)
        ]

    async def request_handle(ctx, args):
        row, official = await qq.request(ctx, args["request"])
        if row["status"] != "pending":
            raise PublicError("tools.qq.requestHandled", status=row['status'])
        action = args["action"]
        if official and action != "ignore":
            path = qq.managed_group(official, row["group_id"])
            payload = {"join_request_id": row["flag"], "op": "approve" if action == "approve" else "decline"}
            if action == "reject":
                payload.update(reject_reason=args.get("reason", ""), add_to_member_blacklist=args.get("blacklist", False))
            await official.request("POST", f"{path}/approval_join_request/{row['user_id']}", payload)
        elif action != "ignore":
            bot = qq.bot_for(ctx, {"adapter": row["adapter"]})
            approve = action == "approve"
            if row["kind"] == "friend":
                await bot.call(
                    "set_friend_add_request",
                    {"flag": row["flag"], "approve": approve, "remark": args.get("remark", "")},
                )
                if approve and hasattr(bot, "invalidate_friends"):
                    bot.invalidate_friends()
            else:
                await bot.call(
                    "set_group_add_request",
                    {
                        "flag": row["flag"],
                        "sub_type": row["sub_type"] or "add",
                        "approve": approve,
                        "reason": args.get("reason", ""),
                    },
                )
        row["status"] = {"approve": "approved", "reject": "rejected"}.get(action, "ignored")
        await app.store.put("qq_request", row["id"], row)
        return {"status": row["status"]}

    # --- groups ---

    async def group_list(ctx, args):
        bot = qq.bot_for(ctx, args)
        groups = await bot.call("get_group_list", {})
        return [
            {
                "group_id": g.get("group_id"),
                "name": g.get("group_name"),
                "members": g.get("member_count"),
                "enabled": app.config.value.access.group_allowed(bot.config, str(g.get("group_id"))),
            }
            for g in groups
        ]

    async def group_members(ctx, args):
        bot = qq.bot_for(ctx, args, official=True)
        if isinstance(bot, QQOfficial):
            path = qq.managed_group(bot, args["group_id"])
            data = await bot.request("GET", path + "/members", params={"cursor": args.get("cursor", "")})
            query = args.get("query", "").lower()
            members = [
                {key: member.get(key) for key in ("member_openid", "username", "member_role", "bot", "joined_at")}
                for member in data.get("members", [])
                if not query or any(query in str(member.get(key, "")).lower() for key in ("username", "member_openid"))
            ]
            return {"members": members, "next_cursor": data.get("next_cursor") or None}
        members = await bot.call(
            "get_group_member_list",
            {"group_id": qq.numeric_id(args["group_id"]), "no_cache": args.get("refresh", False)},
        )
        query = args.get("query", "").lower()
        rank = {"owner": 0, "admin": 1}
        matched = sorted(
            (
                m
                for m in members
                if not query
                or any(query in str(m.get(k, "")).lower() for k in ("user_id", "nickname", "card"))
            ),
            key=lambda m: (rank.get(m.get("role"), 2), m.get("join_time") or 0),
        )
        offset, limit = args.get("offset", 0), args.get("limit", 50)
        return {
            "total": len(matched),
            "members": [
                {
                    "user_id": m.get("user_id"),
                    "nickname": m.get("nickname"),
                    "card": m.get("card"),
                    "role": m.get("role"),
                    "title": m.get("title"),
                    "join_time": stamp(m.get("join_time")),
                    "last_sent_time": stamp(m.get("last_sent_time")),
                    "muted_until": stamp(m.get("shut_up_timestamp")),
                }
                for m in matched[offset : offset + limit]
            ],
            "next_offset": offset + limit if offset + limit < len(matched) else None,
        }

    async def essence_list(ctx, args):
        bot = qq.bot_for(ctx, args)
        rows = await bot.call("get_essence_msg_list", {"group_id": args["group_id"]})
        return [
            {
                "message_id": r.get("message_id"),
                "sender": {"user_id": r.get("sender_id"), "name": r.get("sender_nick")},
                "time": stamp(r.get("sender_time")),
                "operator": {"user_id": r.get("operator_id"), "name": r.get("operator_nick")},
                "text": describe(segments(r.get("content", []))),
            }
            for r in rows
        ]

    async def essence_add(ctx, args):
        await qq.bot_for(ctx, args).call("set_essence_msg", {"message_id": args["message_id"]})
        return {"ok": True}

    async def essence_delete(ctx, args):
        await qq.bot_for(ctx, args).call("delete_essence_msg", {"message_id": args["message_id"]})
        return {"ok": True}

    async def notice_list(ctx, args):
        rows = await qq.bot_for(ctx, args).call("_get_group_notice", {"group_id": args["group_id"]})
        return [
            {
                "notice_id": r.get("notice_id"),
                "sender_id": r.get("sender_id"),
                "time": stamp(r.get("publish_time")),
                "text": (r.get("message") or {}).get("text", ""),
            }
            for r in rows
        ]

    async def notice_send(ctx, args):
        bot = qq.bot_for(ctx, args)
        params = {"group_id": args["group_id"], "content": args["content"]}
        if args.get("image"):
            params["image"] = await media(ctx, args["image"])
        await bot.call("_send_group_notice", params)
        return {"ok": True}

    async def notice_delete(ctx, args):
        await qq.bot_for(ctx, args).call(
            "_del_group_notice", {"group_id": args["group_id"], "notice_id": args["notice_id"]}
        )
        return {"ok": True}

    async def group_ban(ctx, args):
        bot = qq.bot_for(ctx, args, official=True)
        if isinstance(bot, QQOfficial):
            path = qq.managed_group(bot, args["group_id"])
            duration = args["duration"]
            user = str(args["user_id"])
            if not OPEN_ID.fullmatch(user):
                raise PublicError("adapters.log.invalidTarget")
            await bot.request("POST", path + "/restrict_chat_setting", {"members": [{
                "op": "del" if not duration else args.get("mute_op", "add"),
                "member_openid": user,
                "mute_expire_at": (now() + timedelta(seconds=duration)).isoformat(timespec="seconds") if duration else "",
            }]})
            return {"ok": True, "unbanned": not duration}
        await bot.call(
            "set_group_ban",
            {
                "group_id": qq.numeric_id(args["group_id"]),
                "user_id": qq.numeric_id(args["user_id"]),
                "duration": args["duration"],
            },
        )
        return {"ok": True, "unbanned": args["duration"] == 0}

    async def group_kick(ctx, args):
        bot = qq.bot_for(ctx, args, official=True)
        if isinstance(bot, QQOfficial):
            if args.get("reject_add_request"):
                raise PublicError("tools.qq.officialKickBlacklist")
            path = qq.managed_group(bot, args["group_id"])
            user = str(args["user_id"])
            if not OPEN_ID.fullmatch(user):
                raise PublicError("adapters.log.invalidTarget")
            await bot.request("POST", path + "/batch_remove_members", {"member_openids": [user]}, expected="remove_members_result")
            return {"ok": True}
        await bot.call(
            "set_group_kick",
            {
                "group_id": qq.numeric_id(args["group_id"]),
                "user_id": qq.numeric_id(args["user_id"]),
                "reject_add_request": args.get("reject_add_request", False),
            },
        )
        return {"ok": True}

    async def group_invite(ctx, args):
        bot = qq.bot_for(ctx, args)
        card = await bot.call("ArkShareGroup", {"group_id": str(args["group_id"])})
        card = card if isinstance(card, str) else card.get("arkJson", "")
        if not card:
            raise PublicError("tools.qq.noRecommendCard")
        receipt = await bot.call(
            "send_private_msg",
            {"user_id": args["user_id"], "message": [{"type": "json", "data": {"data": card}}]},
        )
        return {"message_id": receipt.get("message_id")}

    async def file_download(ctx, args):
        result = await download_qq_file(app, ctx.session, args["ref"], friend=ctx.dm_friend, ctx=ctx)
        return qq.download_result(ctx, result)

    group_id = {"group_id": ID}
    member = {"group_id": ID, "user_id": ID}
    dual_chat = {**CHAT, "id": {**QQ_ID, "description": "tools.qq.param.dualTarget"}}
    dual_member = {"group_id": QQ_ID, "user_id": QQ_ID}

    tools = [
        Tool(
            "qq_message_send",
            "tools.qq.send",
            schema(
                {
                    **dual_chat,
                    "text": TEXT,
                    "at": {"type": "array", "items": AT, "maxItems": 20, "description": "tools.qq.param.groupOnly"},
                    "reply_to": QQ_MESSAGE_ID,
                    "is_wakeup": {"type": "boolean", "description": "tools.qq.param.wakeup"},
                    "images": {
                        "type": "array",
                        "items": IMAGE,
                        "maxItems": 9,
                    },
                    "adapter": ADAPTER,
                },
            ),
            message_send,
            risk="sensitive",
            chat=True,
            service=qq.send,
            core_when=lambda ctx: qq.session_bot(ctx) is not None,
        ),
        Tool(
            "qq_file_send",
            "tools.qq.fileUpload",
            schema(
                {
                    **dual_chat,
                    "path": PATH,
                    "name": {"type": "string", "minLength": 1, "maxLength": 200},
                    "folder": {"type": "string", "maxLength": 200, "description": "tools.qq.param.folderId"},
                    "media_type": {"type": "string", "enum": ["file", "image", "video", "voice"]},
                    "adapter": ADAPTER,
                },
                ["path"],
            ),
            file_send,
            risk="sensitive",
            boundary="workspace",
            chat=True,
            timeout=180,
            service=qq.send,
        ),
        Tool(
            "qq_message_get",
            "tools.qq.messageGet",
            schema({"message_id": MESSAGE_ID, "adapter": ADAPTER}, ["message_id"]),
            message_get,
            risk="safe",
            chat=True,
            service=qq.read,
        ),
        Tool(
            "qq_message_history",
            "tools.qq.messageHistory",
            schema(
                {
                    **CHAT,
                    "count": {"type": "integer", "minimum": 1, "maximum": 50},
                    "before_seq": {"type": "integer", "minimum": 0},
                    "adapter": ADAPTER,
                },
            ),
            message_history,
            risk="safe",
            chat=True,
            service=qq.read,
        ),
        Tool(
            "qq_message_recall",
            "tools.qq.messageRecall",
            schema({**dual_chat, "message_id": QQ_MESSAGE_ID, "adapter": ADAPTER}, ["message_id"]),
            message_recall,
            risk="normal",
            service=qq.recall,
        ),
        Tool(
            "qq_forward_send",
            "tools.qq.forwardSend",
            schema(
                {
                    **CHAT,
                    "nodes": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 100,
                        "items": schema(
                            {
                                "message_id": MESSAGE_ID,
                                "text": {**TEXT, "maxLength": 5000},
                                "name": {"type": "string", "minLength": 1, "maxLength": 50},
                                "user_id": ID,
                            }
                        ),
                    },
                    "adapter": ADAPTER,
                },
                ["nodes"],
            ),
            forward_send,
            risk="sensitive",
            chat=True,
            service=qq.send,
        ),
        Tool(
            "qq_forward_get",
            "tools.qq.forwardGet",
            schema(
                {"id": {"type": "string", "minLength": 1, "maxLength": 200}, "adapter": ADAPTER},
                ["id"],
            ),
            forward_get,
            risk="safe",
            service=qq.read,
        ),
        Tool(
            "qq_friend_list",
            "tools.qq.friendList",
            schema({"adapter": ADAPTER}),
            friend_list,
            risk="safe",
            service=qq.account,
        ),
        Tool(
            "qq_friend_delete",
            "tools.qq.friendDelete",
            schema({"user_id": ID, "adapter": ADAPTER}, ["user_id"]),
            friend_delete,
            risk="dangerous",
            service=qq.account,
        ),
        Tool(
            "qq_request_list",
            "tools.qq.requestList",
            schema(
                {
                    "status": {
                        "type": "string",
                        "enum": ["pending", "approved", "rejected", "ignored", "all"],
                    }
                }
            ),
            request_list,
            risk="safe",
            service=qq.group_admin,
        ),
        Tool(
            "qq_request_handle",
            "tools.qq.requestHandle",
            schema(
                {
                    "request": {"type": "string", "minLength": 1, "maxLength": 100},
                    "action": {"type": "string", "enum": ["approve", "reject", "ignore"]},
                    "remark": {
                        "type": "string",
                        "maxLength": 50,
                        "description": "tools.qq.param.remark",
                    },
                    "reason": {"type": "string", "maxLength": 200, "description": "tools.qq.param.reason"},
                    "blacklist": {"type": "boolean"},
                },
                ["request", "action"],
            ),
            request_handle,
            risk="sensitive",
            service=qq.group_admin,
        ),
        Tool(
            "qq_group_list",
            "tools.qq.groupList",
            schema({"adapter": ADAPTER}),
            group_list,
            risk="safe",
            service=qq.account,
        ),
        Tool(
            "qq_group_members",
            "tools.qq.groupMembers",
            schema(
                {
                    "group_id": QQ_ID,
                    "query": {"type": "string", "maxLength": 100},
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                    "refresh": {"type": "boolean", "description": "tools.qq.param.noCache"},
                    "cursor": {"type": "string", "maxLength": 512},
                    "adapter": ADAPTER,
                },
                ["group_id"],
            ),
            group_members,
            risk="safe",
            service=qq.group_admin,
        ),
        Tool(
            "qq_essence_list",
            "tools.qq.essenceList",
            schema({**group_id, "adapter": ADAPTER}, ["group_id"]),
            essence_list,
            risk="safe",
            service=qq.account,
        ),
        Tool(
            "qq_essence_add",
            "tools.qq.essenceSet",
            schema({"message_id": MESSAGE_ID, "adapter": ADAPTER}, ["message_id"]),
            essence_add,
            risk="normal",
            service=qq.account,
        ),
        Tool(
            "qq_essence_delete",
            "tools.qq.essenceDelete",
            schema({"message_id": MESSAGE_ID, "adapter": ADAPTER}, ["message_id"]),
            essence_delete,
            risk="normal",
            service=qq.account,
        ),
        Tool(
            "qq_notice_list",
            "tools.qq.noticeList",
            schema({**group_id, "adapter": ADAPTER}, ["group_id"]),
            notice_list,
            risk="safe",
            service=qq.account,
        ),
        Tool(
            "qq_notice_send",
            "tools.qq.noticeSend",
            schema(
                {
                    **group_id,
                    "content": {**TEXT, "maxLength": 4000},
                    "image": IMAGE,
                    "adapter": ADAPTER,
                },
                ["group_id", "content"],
            ),
            notice_send,
            risk="sensitive",
            service=qq.account,
        ),
        Tool(
            "qq_notice_delete",
            "tools.qq.noticeDelete",
            schema(
                {
                    **group_id,
                    "notice_id": {"type": "string", "minLength": 1, "maxLength": 200},
                    "adapter": ADAPTER,
                },
                ["group_id", "notice_id"],
            ),
            notice_delete,
            risk="normal",
            service=qq.account,
        ),
        Tool(
            "qq_group_ban",
            "tools.qq.groupBan",
            schema(
                {
                    **dual_member,
                    "duration": {"type": "integer", "minimum": 0, "maximum": 30 * 86400},
                    "mute_op": {"type": "string", "enum": ["add", "update"]},
                    "adapter": ADAPTER,
                },
                ["group_id", "user_id", "duration"],
            ),
            group_ban,
            risk="sensitive",
            service=qq.group_admin,
        ),
        Tool(
            "qq_group_kick",
            "tools.qq.groupKick",
            schema(
                {**dual_member, "reject_add_request": {"type": "boolean"}, "adapter": ADAPTER},
                ["group_id", "user_id"],
            ),
            group_kick,
            risk="dangerous",
            service=qq.group_admin,
        ),
        Tool(
            "qq_group_invite",
            "tools.qq.groupInvite",
            schema({**member, "adapter": ADAPTER}, ["group_id", "user_id"]),
            group_invite,
            risk="sensitive",
            service=qq.account,
        ),
    ]
    def make_qq_assess(tool_name: str):
        action = tool_name.removeprefix("qq_")

        def assess_qq(_ctx, args) -> ActionAssessment:
            if tool_name in {"qq_file_send", "qq_file_download"}:
                path = str(args.get("path") or args.get("ref") or "").strip()
                summary = t("approvals.menu.summary.file", path=brief(path, 120)) if path else ""
                return ActionAssessment(action_key=f"qq:{action}", summary=summary)
            target = str(
                args.get("group_id")
                or args.get("user_id")
                or args.get("id")
                or args.get("message_id")
                or args.get("request")
                or args.get("notice_id")
                or args.get("target")
                or action
            ).strip()
            return ActionAssessment(
                action_key=f"qq:{action}:{target}" if target and target != action else f"qq:{action}",
                summary=t("approvals.menu.summary.qq", target=brief(target, 80)),
            )

        return assess_qq

    for tool in tools:
        tool.category = "qq"
        tool.assess = make_qq_assess(tool.name)
    tools.append(
        Tool(
            "qq_file_download",
            "tools.qq.fileDownload",
            schema({"ref": {**TEXT, "description": "tools.qq.param.fileRef"}}, ["ref"]),
            file_download,
            risk="normal",
            boundary="workspace",
            chat=True,
            timeout=180,
            category="qq",
            assess=make_qq_assess("qq_file_download"),
            service=qq.download,
        )
    )
    return tools
