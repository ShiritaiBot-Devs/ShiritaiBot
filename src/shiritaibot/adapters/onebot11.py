from __future__ import annotations

import asyncio
import html
import json
import random
import re
import time
from time import monotonic
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from shiritaibot.core import (
    PublicError,
    canonical,
    uid,
)
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import get_logger
from shiritaibot.core.text import clip_image_text
from shiritaibot.i18n import Text, t

if TYPE_CHECKING:
    pass


def segments(value) -> list[dict]:
    if isinstance(value, list):
        return value
    result, end = [], 0
    for match in re.finditer(r"\[CQ:([a-z_]+)((?:,[^\]]*)?)\]", str(value)):
        if match.start() > end:
            result.append(
                {"type": "text", "data": {"text": html.unescape(value[end : match.start()])}}
            )
        data = dict(part.split("=", 1) for part in match[2].lstrip(",").split(",") if "=" in part)
        result.append({"type": match[1], "data": {k: html.unescape(v) for k, v in data.items()}})
        end = match.end()
    if end < len(value):
        result.append({"type": "text", "data": {"text": html.unescape(value[end:])}})
    return result


async def replied_segments(bot: OneBot, group_id: str, peer: str, parts: list[dict]) -> list[dict]:
    """Segments of the message that ``parts`` replies to, read through the same bot.

    Only messages of the same chat are returned: the same group, or in a private chat
    the peer's own messages and the bot's messages to that peer.
    """
    reply = next((p for p in parts if p.get("type") == "reply"), None)
    message_id = str(((reply or {}).get("data") or {}).get("id") or "")
    if not message_id:
        return []
    try:
        raw = await bot.call("get_msg", {"message_id": int(message_id) if message_id.lstrip("-").isdecimal() else message_id})
    except (PublicError, TimeoutError):
        raise PublicError("plugins.reply.failed") from None
    if not isinstance(raw, dict):
        raise PublicError("plugins.reply.failed")
    sender = str((raw.get("sender") or {}).get("user_id") or "")
    if group_id:
        same = str(raw.get("group_id") or "") == group_id
    else:
        mine = bool(bot.self_id) and sender == str(bot.self_id)
        same = not raw.get("group_id") and (
            sender == peer or mine and str(raw.get("target_id") or "") == peer
        )
    if not same:
        raise PublicError("plugins.reply.otherChat")
    return segments(raw.get("message") or [])


def mentions_bot(parts: list[dict], self_id: str) -> bool:
    return any(
        part.get("type") == "at" and str(part.get("data", {}).get("qq")) == self_id
        for part in parts
    )


def describe(parts: list[dict], references: dict[int, str] | None = None) -> str:
    """Readable plain text for group context, keeping placeholders for non-text segments."""
    labels = {"image": t("markers.image"), "face": t("markers.face"), "record": t("markers.voice"), "video": t("markers.video")}
    out = []
    for index, part in enumerate(parts):
        data = part.get("data", {})
        kind = part.get("type")
        if kind == "text":
            out.append(str(data.get("text", "")))
        elif kind == "at":
            out.append(f"@{data.get('name') or data.get('qq', '')} ")
        elif kind == "file":
            out.append(t("markers.file", name=data.get("name", "")))
        elif references and index in references:
            out.append(references[index])
        elif kind == "forward":
            out.append(t("markers.forward", id=data.get("id", "")))
        elif kind in labels:
            out.append(labels[kind])
    return clip_image_text("".join(out).strip(), 2000)


async def expand_forwards(bot: OneBot, parts: list[dict]) -> dict[int, str]:
    """Resolve inline and referenced forwards, sharing a lookup budget per incoming event."""
    fetched: dict[str, list] = {}
    nodes_left = 100
    deadline = asyncio.get_running_loop().time() + 10

    async def render(data: dict, path: tuple[str, ...]) -> str:
        nonlocal nodes_left
        key = str(data.get("id") or "")
        label = t("markers.qqForward", id=key)
        if len(path) >= 5 or (key and key in path) or nodes_left <= 0:
            return label + " …"
        nodes = data.get("content")
        if not isinstance(nodes, list) or not nodes:
            if not key:
                return label
            if key not in fetched:
                if len(fetched) >= 12 or asyncio.get_running_loop().time() >= deadline:
                    return label + " …"
                try:
                    async with asyncio.timeout_at(deadline):
                        response = await bot.call("get_forward_msg", {"id": key, "message_id": key})
                    nodes = (
                        response.get("messages", response.get("message"))
                        if isinstance(response, dict) else response
                    )
                except (PublicError, OSError, WebSocketException):
                    nodes = []
                fetched[key] = nodes if isinstance(nodes, list) else []
            nodes = fetched[key]
        lines = [label]
        for node in nodes:
            if nodes_left <= 0:
                lines.append("…")
                break
            nodes_left -= 1
            if not isinstance(node, dict):
                continue
            if node.get("type") == "node":
                node = node.get("data")
                if not isinstance(node, dict):
                    continue
            content = node.get("message", node.get("content"))
            if not isinstance(content, (list, str)):
                continue
            children = [
                part for part in segments(content)
                if isinstance(part, dict) and isinstance(part.get("data"), dict)
            ]
            nested = {
                i: "\n" + await render(part["data"], (*path, key))
                for i, part in enumerate(children) if part.get("type") == "forward"
            }
            sender = node.get("sender")
            sender = sender if isinstance(sender, dict) else node
            name = (sender.get("card") or sender.get("nickname") or sender.get("name")
                    or sender.get("user_id") or sender.get("uin") or "?")
            body = describe(children, nested)
            lines.append(f"  {name}: " + body.replace("\n", "\n  "))
        return clip_image_text("\n".join(lines), 12000)

    return {
        i: await render(part["data"], ())
        for i, part in enumerate(parts) if part.get("type") == "forward"
        and isinstance(part.get("data"), dict)
    }


def forward_node(message: list[dict], user_id: str, nickname: str) -> dict:
    return {
        "type": "node",
        "data": {"user_id": user_id, "nickname": nickname, "content": message},
    }


def qq_download_url(url: str) -> bool:
    """Only QQ's own HTTPS CDNs; never protocol-side local paths or arbitrary hosts."""
    try:
        parsed = urlparse(url)
        host = parsed.hostname or ""
        if parsed.scheme != "https" or parsed.username or parsed.password:
            return False
        if host == "qqbot.ugcimg.cn":
            return parsed.port in (None, 443)
    except ValueError:
        return False
    return any(
        host == d or host.endswith("." + d)
        for d in ("qq.com", "qq.com.cn", "qpic.cn", "gtimg.cn")
    )


# Control words work in either language.
STOP_WORDS = {"停", "取消", "stop", "cancel"}  # i18n: ok
ALLOW_WORDS = {"同意", "approve"}  # i18n: ok


def approval_reply(text: str) -> re.Match | None:
    """解析同意/拒绝回复；不带 10 位 ID 处理最新一条，拒绝时可在空格或标点后附带原因。"""
    match = re.fullmatch(
        r"(同意|拒绝|approve|deny)(?:\s*([a-f0-9]{10})(?=$|\s|[:：,，]))?(?:(?:\s+|[:：,，]\s*)(.+))?",  # i18n: ok
        text,
        re.I | re.S,
    )  # i18n: ok
    if match and (match[3] or "").strip() and match[1].lower() in ALLOW_WORDS:
        return None
    return match


async def file_ref(store, adapter: str, group_id: str, data: dict, session: str, *, team: bool = False) -> str:
    """A session-bound handle for qq_file_download; platform IDs never leave the store."""
    ref = uid()
    await store.put(
        "qq_file", ref, {"adapter": adapter, "group_id": group_id, "data": data, "team": team}, session
    )
    return ref


class OneBotNotConnected(PublicError):
    pass


class OneBotActionError(PublicError):
    def __init__(self, action: str, result: dict):
        retcode = result.get("retcode")
        detail = t("adapters.action.failed", action=action, value=retcode if type(retcode) is int else t("adapters.action.unknown"))
        reason = " ".join(str(result[key]) for key in ("wording", "message") if result.get(key))
        # A timeout, including a missing send receipt, may hide a message that arrived.
        self.uncertain = False
        if "onMsgInfoListUpdate" in reason:
            detail += t("adapters.action.receiptTimeout")
            self.uncertain = True
        elif "timeout" in reason.lower() or "超时" in reason:  # i18n: ok
            detail += t("adapters.action.timeout")
            self.uncertain = True
        elif reason:
            detail += t("adapters.action.error")
        super().__init__(detail)


class OneBot:
    def __init__(self, config, vault, store, sink):
        self.config, self.vault, self.store, self.sink = config, vault, store, sink
        self.ws = None
        self.pending: dict[str, asyncio.Future] = {}
        self.status = "disconnected"
        self.self_id = config.self_id
        self.events: asyncio.Queue = asyncio.Queue(maxsize=256)
        self.log = get_logger(config.id)
        self._friends: tuple[float, frozenset[str]] = (0.0, frozenset())
        self._friend_names: dict[str, str] = {}
        self._group_names: tuple[str, dict[str, str]] = ("", {})
        self._group_names_lock = asyncio.Lock()
        # Auto-start bookkeeping: when the failure streak began and the next allowed attempt.
        self.failed_since: float | None = None
        self.next_auto_start = 0.0
        self.auto_process: asyncio.subprocess.Process | None = None

    async def call(self, action: str, params: dict) -> Any:
        if not self.ws:
            raise OneBotNotConnected(t("adapters.notConnected"))
        key = uid()
        future = asyncio.get_running_loop().create_future()
        self.pending[key] = future
        try:
            await self.ws.send(canonical({"action": action, "params": params, "echo": key}))
            async with asyncio.timeout(30):
                result = await future
            return self.action_data(action, result)
        finally:
            self.pending.pop(key, None)

    @staticmethod
    def action_data(action: str, result: dict) -> Any:
        if result.get("status") != "ok" or result.get("retcode", 0) != 0:
            raise OneBotActionError(action, result)
        data = result.get("data")
        return data if isinstance(data, list) else data or {}

    async def get_file(self, file_id: str, max_bytes: int) -> dict:
        return await self.get_media("get_file", {"file_id": file_id}, max_bytes)

    async def get_record(self, file: str, max_bytes: int) -> dict:
        return await self.get_media("get_record", {"file": file, "out_format": "wav"}, max_bytes)

    async def get_media(self, action: str, params: dict, max_bytes: int) -> dict:
        # NapCat may return the whole file as base64 in one response. A separate
        # connection keeps large replies away from the main 1 MiB event socket.
        token = await self.vault.resolve(self.config.token)
        key = uid()
        message = {"action": action, "params": params, "echo": key}
        try:
            async with asyncio.timeout(60):
                async with connect(
                    self.config.url,
                    additional_headers={"Authorization": f"Bearer {token}"} if token else {},
                    max_size=4 * ((max_bytes + 2) // 3) + 65536,
                    max_queue=1,
                ) as ws:
                    await ws.send(canonical(message))
                    while True:
                        result = json.loads(await ws.recv())
                        if result.get("echo") == key:
                            data = self.action_data(action, result)
                            if isinstance(data, dict):
                                return data
                            raise PublicError("adapters.file.invalid")
        except TimeoutError:
            raise PublicError("adapters.file.timeout") from None
        except ConnectionClosed as exc:
            if exc.sent and exc.sent.code == 1009:
                raise PublicError("adapters.file.tooLarge") from None
            raise PublicError("adapters.file.disconnected") from None
        except (WebSocketException, OSError, ValueError):
            raise PublicError("adapters.file.unavailable") from None

    async def friend_ids(self) -> frozenset[str]:
        """协议端好友列表，缓存 300 秒；拉取失败时沿用旧缓存。"""
        ts, ids = self._friends
        if not ts or monotonic() - ts >= 300:
            account = self.self_id
            try:
                data = await self.call("get_friend_list", {})
                if self.self_id != account:
                    return frozenset()
                self._friend_names = {
                    str(row["user_id"]): str(row.get("remark") or row.get("nickname") or "").strip()
                    for row in data or () if isinstance(row, dict) and row.get("user_id")
                }
                ids = frozenset(self._friend_names)
                self._friends = (monotonic(), ids)
            except Exception as exc:
                self.log.warning("adapters.log.friendsFailed", exc=exc)
        return ids

    def invalidate_friends(self) -> None:
        self._friends = (0.0, frozenset())
        self._friend_names = {}

    async def friend_names(self, *, refresh: bool = True) -> dict[str, str]:
        if refresh and self.status == "connected":
            try:
                async with asyncio.timeout(5):
                    await self.friend_ids()
            except TimeoutError:
                pass
        return self._friend_names

    async def group_names(self, *, refresh: bool = True) -> dict[str, str]:
        """Read group membership for the dashboard, keeping the last successful list per login."""
        if not refresh:
            account, groups = self._group_names
            return groups if account == self.self_id else {}
        refresh_in_progress = self._group_names_lock.locked()
        async with self._group_names_lock:
            account = self.self_id
            if self.status == "connected" and not refresh_in_progress:
                try:
                    async with asyncio.timeout(5):
                        rows = await self.call("get_group_list", {})
                    if isinstance(rows, list) and self.self_id == account:
                        names = {}
                        for row in rows:
                            if not isinstance(row, dict):
                                continue
                            group_id = str(row.get("group_id", ""))
                            if re.fullmatch(r"[1-9][0-9]*", group_id):
                                names[group_id] = str(row.get("group_name") or "").strip()
                        self._group_names = (account, names)
                except Exception as exc:
                    self.log.debug("get_group_list", exc=exc)
            cached_account, groups = self._group_names
            return groups if cached_account == self.self_id else {}

    async def consume(self) -> None:
        # Queue early notices until get_login_info confirms which account joined.
        await self.identify()
        if self.status != "connected":
            return
        while True:
            data = await self.events.get()
            if str(data.get("self_id", self.self_id)) != self.self_id:
                continue
            try:
                await self.sink(self, data)
            except Exception as exc:
                self.log.error(Text("adapters.log.eventFailed", name=describe_error(exc)), exc=exc)
                await self.store.activity(
                    "adapter.event_failed", f"{self.config.id}: {describe_error(exc)}"
                )

    async def identify(self) -> None:
        result = await self.call("get_login_info", {})
        actual = str(result.get("user_id", ""))
        if self.config.self_id and actual != self.config.self_id:
            self.log.error(
                Text("adapters.log.wrongAccount", actual=actual, self_id=self.config.self_id)
            )
            if self.ws:
                await self.ws.close(code=1008, reason="self_id mismatch")
            return
        if self.self_id != actual:
            self.invalidate_friends()
        self.self_id = actual
        self.status = "connected"
        self.failed_since = None
        self.log.log(Text("adapters.log.connected", value=result.get('nickname') or actual, actual=actual))

    async def run(self) -> None:
        delay = 1
        warned = False
        while True:
            try:
                self.log.debug(Text("adapters.log.connecting", url=self.config.url))
                token = await self.vault.resolve(self.config.token)
                async with connect(
                    self.config.url,
                    additional_headers={"Authorization": f"Bearer {token}"} if token else {},
                    max_size=2**20,
                    ping_interval=20,
                    ping_timeout=20,
                ) as ws:
                    self.ws = ws
                    self.status = "connecting"
                    delay, warned = 1, False
                    async with asyncio.TaskGroup() as group:
                        consumer = group.create_task(self.consume())
                        try:
                            async for raw in ws:
                                data = json.loads(raw)
                                key = str(data.get("echo", ""))
                                if key in self.pending:
                                    future = self.pending[key]
                                    if not future.done():
                                        future.set_result(data)
                                elif data.get("post_type"):
                                    try:
                                        self.events.put_nowait(data)
                                    except asyncio.QueueFull:
                                        self.log.warning("adapters.log.queueFull")
                                        await self.store.activity(
                                            "adapter.overflow", self.config.id
                                        )
                        finally:
                            consumer.cancel()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Only the first failure of a reconnect streak is a warning; retries stay quiet.
                message = t("adapters.reconnect", name=describe_error(exc), count=delay)
                (self.log.debug if warned else self.log.warning)(message)
                warned = True
                await self.store.activity(
                    "adapter.disconnected", f"{self.config.id}: {describe_error(exc)}"
                )
                await self.try_auto_start()
            finally:
                self.ws, self.status = None, "disconnected"
                for future in self.pending.values():
                    if not future.done():
                        future.set_exception(PublicError("adapters.disconnected"))
            await asyncio.sleep(delay + random.random())
            delay = min(60, delay * 2)

    async def try_auto_start(self) -> None:
        """Launch the backend command once the endpoint has been unreachable long enough."""
        command = self.config.auto_start
        if not command:
            return
        clock = time.monotonic()
        if self.failed_since is None:
            self.failed_since = clock
        if clock - self.failed_since < self.config.auto_start_after:
            return
        # At most one launch per five minutes: startup tools may take a while themselves.
        if clock < self.next_auto_start:
            return
        self.next_auto_start = clock + 300
        self.log.log(Text("adapters.log.autoStart", value=command[0]))
        try:
            self.auto_process = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await self.store.activity("adapter.autostart", f"{self.config.id}: {command[0]}")
        except Exception as exc:
            # Usually a missing path or a launcher that needs elevation and cannot ask for it.
            self.log.warning(Text("adapters.log.autoStartFailed", name=describe_error(exc), exc=exc))
            await self.store.activity(
                "adapter.autostart_failed", f"{self.config.id}: {describe_error(exc)}"
            )


def onebot_session(adapter: str, event: dict) -> str:
    """The session key of a OneBot message event: its group, or the private chat."""
    if event.get("message_type") == "group":
        return f"group:{adapter}:{event.get('group_id')}"
    return f"private:{adapter}:{event.get('user_id', '')}"


# Compatibility for code importing the former manager from this transport.
def __getattr__(name: str):
    if name == "AdapterHub":
        from .hub import AdapterHub

        return AdapterHub
    raise AttributeError(name)
