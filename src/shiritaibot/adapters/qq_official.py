from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from shiritaibot.core import PublicError, now
from shiritaibot.core.errors import describe_error
from shiritaibot.core.text import clean_outbound
from shiritaibot.i18n import Text, t

TOKEN_URL = "https://bots.qq.com/app/getAppAccessToken"
MAX_CALLBACK_BYTES = 1024 * 1024
OPEN_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
GROUP_EVENTS = {"GROUP_AT_MESSAGE_CREATE", "GROUP_MESSAGE_CREATE"}
GROUP_AND_C2C_EVENT = 1 << 25
GROUP_MEMBER_EVENT = 1 << 24
QQ_TEXT_LIMIT = 2000
DIRECT_UPLOAD_LIMIT = 5 * 1024 * 1024
PASSIVE_LIMIT_CODE = 40034128
ACTIVE_DENIED_CODE = 40034105
MARKDOWN_DENIED = {50056, 304036, 40034127}
LIFECYCLE_EVENTS = {
    "FRIEND_ADD", "FRIEND_DEL", "GROUP_ADD_ROBOT", "GROUP_DEL_ROBOT",
    "C2C_MSG_RECEIVE", "C2C_MSG_REJECT", "GROUP_MSG_RECEIVE", "GROUP_MSG_REJECT",
    "GROUP_JOIN_REQUEST",
}


class CallbackError(Exception):
    def __init__(self, status: int):
        self.status = status


class QQOfficialSendError(PublicError):
    def __init__(self, detail: str, *, uncertain: bool = False, status: int = 0, code: int = 0):
        super().__init__(detail)
        self.uncertain = uncertain
        self.status = status
        self.code = code


def cdn_url(value: Any) -> str:
    if not isinstance(value, str) or not value:
        return ""
    if value.startswith("//"):
        value = "https:" + value
    elif "://" not in value:
        value = "https://" + value
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        if (
            parsed.scheme == "https"
            and not parsed.username and not parsed.password
            and parsed.port in (None, 443)
            and (
                host in {
                    "multimedia.nt.qq.com", "multimedia.nt.qq.com.cn", "gchat.qpic.cn",
                    "c2cpicdw.qpic.cn", "q.qlogo.cn", "grouptalk.c2c.qq.com", "qqbot.ugcimg.cn",
                }
                or host.endswith(".qpic.cn")
            )
        ):
            return value
    except ValueError:
        pass
    return ""


def callback_payload(secret: str, body: bytes, signature: str, timestamp: str) -> tuple[dict, bool]:
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeError):
        raise CallbackError(400) from None
    if not isinstance(payload, dict) or not isinstance(payload.get("d"), dict):
        raise CallbackError(400)
    seed = secret.encode()
    key = Ed25519PrivateKey.from_private_bytes((seed * 32)[:32])
    if payload.get("op") == 13:
        data = payload["d"]
        token, stamp = data.get("plain_token"), data.get("event_ts")
        # The signing challenge is unsigned. Accept only the platform's token
        # alphabet, so this endpoint cannot sign a JSON event for another caller.
        if not (
            isinstance(token, str)
            and re.fullmatch(r"[A-Za-z0-9_-]{1,256}", token)
            and isinstance(stamp, str)
            and re.fullmatch(r"[0-9]{1,16}", stamp)
        ):
            raise CallbackError(400)
        return {"plain_token": token, "signature": key.sign((stamp + token).encode()).hex()}, True
    try:
        if not re.fullmatch(r"[0-9]{1,16}", timestamp) or len(signature) != 128:
            raise ValueError
        key.public_key().verify(bytes.fromhex(signature), timestamp.encode() + body)
    except (InvalidSignature, ValueError):
        raise CallbackError(401) from None
    return payload, False


@dataclass(frozen=True)
class QQMessage:
    message_id: str
    user: str
    target: str
    group: bool
    mentioned: bool
    text: str
    at: float
    raw: dict
    name: str = ""
    parts: tuple[dict, ...] = ()
    full_group: bool = False

    @property
    def reply_limit(self) -> tuple[int, int]:
        return 3600, 5 if self.group else 4

    @classmethod
    def parse(cls, payload: dict, received: float) -> QQMessage | None:
        kind = payload.get("t")
        if (
            payload.get("op") != 0
            or not isinstance(kind, str)
            or kind not in {*GROUP_EVENTS, "C2C_MESSAGE_CREATE"}
        ):
            return None
        data = payload.get("d")
        if not isinstance(data, dict):
            return None
        author = data.get("author")
        message_id = data.get("id")
        if (
            not isinstance(author, dict)
            or author.get("bot") is True
            or not isinstance(message_id, str)
            or not 0 < len(message_id) <= 512
        ):
            return None
        group = kind in GROUP_EVENTS
        user = author.get("member_openid" if group else "user_openid")
        target = data.get("group_openid") if group else user
        if not (
            isinstance(user, str)
            and OPEN_ID.fullmatch(user)
            and isinstance(target, str)
            and OPEN_ID.fullmatch(target)
        ):
            return None
        content = data.get("content", "")
        text = content.strip() if isinstance(content, str) else ""
        mentioned = kind == "GROUP_AT_MESSAGE_CREATE"
        own_mentions = []
        mentions = data.get("mentions")
        if group and isinstance(mentions, list):
            own_mentions = [
                member for member in mentions
                if isinstance(member, dict) and member.get("is_you") is True
            ]
            mentioned = mentioned or bool(own_mentions)
            for member in own_mentions:
                for key in ("member_openid", "id"):
                    if isinstance(openid := member.get(key), str) and OPEN_ID.fullmatch(openid):
                        text = re.sub(rf"<@!?{re.escape(openid)}>\s*", "", text).strip()
        if kind == "GROUP_AT_MESSAGE_CREATE" and not own_mentions:
            text = re.sub(r"^(?:<@!?[A-Za-z0-9_-]+>\s*)+", "", text)
        parts = [{"type": "text", "data": {"text": text}}] if text else []
        if isinstance(attachments := data.get("attachments"), list):
            for item in attachments:
                if not isinstance(item, dict):
                    continue
                mime = item.get("content_type")
                mime = mime.lower() if isinstance(mime, str) else ""
                media = mime.split("/", 1)[0]
                media = "record" if media in {"voice", "audio"} or item.get("voice_wav_url") else media
                if media not in {"image", "video", "record"}:
                    media = "file"
                url = cdn_url(item.get("voice_wav_url")) or cdn_url(item.get("url"))
                filename = item.get("filename")
                parts.append({"type": media, "data": {
                    "url": url, "name": filename if isinstance(filename, str) else "",
                    "content_type": mime,
                    "sub_type": 1 if mime == "image/gif" else 0,
                }})
        name = next(
            (name.strip()[:200] for field in ("member_nickname", "username")
             if isinstance(name := author.get(field), str) and name.strip()),
            "",
        )
        try:
            stamp = datetime.fromisoformat(data.get("timestamp", ""))
            at = min(received, stamp.timestamp()) if stamp.tzinfo is not None else received
        except (TypeError, ValueError, OverflowError, OSError):
            at = received
        return cls(
            message_id, user, target, group, mentioned, text, at, data, name, tuple(parts),
            kind == "GROUP_MESSAGE_CREATE",
        )


class QQOfficial:
    def __init__(self, config, vault, sink, logger, lifecycle=None):
        self.config, self.vault, self.sink, self.log = config, vault, sink, logger
        self.self_id = config.app_id
        self.status = "connecting"
        self.diagnostic = ""
        self.client: httpx.AsyncClient | None = None
        self.events: asyncio.Queue[QQMessage | tuple[str, dict]] = asyncio.Queue(maxsize=256)
        self.lifecycle = lifecycle
        self._auth_lock = asyncio.Lock()
        self._access_token = ""
        self._renew_at = 0.0
        self._session_id = ""
        self._sequence: int | None = None

    @property
    def base_url(self) -> str:
        return "https://sandbox.api.sgroup.qq.com" if self.config.qq_sandbox else "https://api.bot.qq.com"

    def dispatch(self, payload: dict) -> None:
        if message := QQMessage.parse(payload, now().timestamp()):
            self.events.put_nowait(message)
        elif (
            payload.get("op") == 0
            and isinstance(kind := payload.get("t"), str)
            and kind in LIFECYCLE_EVENTS
            and isinstance(data := payload.get("d"), dict)
        ):
            self.events.put_nowait((kind, data))

    async def callback(self, body: bytes, headers) -> dict:
        if self.config.qq_transport != "webhook":
            raise CallbackError(404)
        secret = await self.vault.resolve(self.config.app_secret)
        if not secret:
            raise CallbackError(503)
        app_id = headers.get("x-bot-appid")
        if app_id and app_id != self.config.app_id:
            raise CallbackError(403)
        data, challenge = callback_payload(
            secret,
            body,
            headers.get("x-signature-ed25519", ""),
            headers.get("x-signature-timestamp", ""),
        )
        if challenge:
            if app_id != self.config.app_id:
                raise CallbackError(403)
            return data
        try:
            self.dispatch(data)
        except asyncio.QueueFull:
            raise CallbackError(503) from None
        return {"op": 12}

    async def access_token(self) -> str:
        async with self._auth_lock:
            if self._access_token and self._renew_at > monotonic():
                return self._access_token
            secret = await self.vault.resolve(self.config.app_secret)
            if not self.client or not secret:
                raise PublicError("adapters.qqOfficial.notReady")
            response = await self.client.post(
                TOKEN_URL, json={"appId": self.config.app_id, "clientSecret": secret}
            )
            try:
                data = response.json()
                token = data["access_token"]
                lifetime = int(data["expires_in"])
                if response.is_error or not isinstance(token, str) or not token or lifetime <= 0:
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                raise PublicError(
                    "adapters.qqOfficial.tokenFailed", status_code=response.status_code
                ) from None
            self._access_token = token
            self._renew_at = monotonic() + max(1, lifetime - 60)
            return token

    async def credentials(self) -> None:
        while True:
            try:
                await self.access_token()
            except (PublicError, httpx.HTTPError) as exc:
                message = describe_error(exc)
                if self.diagnostic != message:
                    self.log.warning(message)
                self.diagnostic, self.status = message, "error"
                await asyncio.sleep(30)
            else:
                if self.status != "connected":
                    self.log.log("adapters.qqOfficial.log.ready")
                self.diagnostic, self.status = "", "connected"
                await asyncio.sleep(max(1, self._renew_at - monotonic()))

    async def gateway(self) -> None:
        delay = 1
        while True:
            try:
                data = await self.request("GET", "/gateway", expected="url")
                url = data["url"]
                parsed = urlsplit(url)
                if (
                    parsed.scheme != "wss" or parsed.hostname not in {
                        "api.bot.qq.com", "api.sgroup.qq.com", "sandbox.api.sgroup.qq.com"
                    } or parsed.username or parsed.password or parsed.port not in (None, 443)
                ):
                    raise ValueError
                token = await self.access_token()
                async with connect(url, ping_interval=None, max_size=MAX_CALLBACK_BYTES) as socket:
                    await self.gateway_session(socket, token)
                delay = 1
                self.status = "connecting"
            except (PublicError, ValueError, TypeError, TimeoutError, OSError, WebSocketException) as exc:
                if self.status == "connected":
                    delay = 1
                if isinstance(exc, ConnectionClosed):
                    close_code = exc.rcvd.code if exc.rcvd else 1006
                    if close_code in {4006, 4007} or close_code >= 4900:
                        self._session_id, self._sequence = "", None
                    message = t("adapters.qqOfficial.gatewayClosed", code=close_code)
                else:
                    message = str(exc) if isinstance(exc, PublicError) else t("adapters.qqOfficial.gatewayFailed")
                if message != self.diagnostic:
                    self.log.warning(message)
                self.status, self.diagnostic = "error", message
                delay = min(delay * 2, 60)
            await asyncio.sleep(delay)

    async def gateway_session(self, socket, token: str) -> None:
        async def receive(wait: float) -> dict:
            async with asyncio.timeout(wait):
                payload = json.loads(await socket.recv())
            if not isinstance(payload, dict):
                raise ValueError
            return payload

        hello = await receive(15)
        timing = hello.get("d")
        if hello.get("op") != 10 or not isinstance(timing, dict):
            raise ValueError
        interval = float(timing.get("heartbeat_interval", 0)) / 1000
        if not 0.1 <= interval <= 300:
            raise ValueError
        auth = {"token": f"QQBot {token}"}
        if self._session_id and self._sequence is not None:
            await socket.send(json.dumps({"op": 6, "d": {
                **auth, "session_id": self._session_id, "seq": self._sequence,
            }}))
        else:
            intents = GROUP_AND_C2C_EVENT
            if self.config.qq_group_management:
                intents |= GROUP_MEMBER_EVENT
            await socket.send(json.dumps({"op": 2, "d": {
                **auth, "intents": intents, "shard": [0, 1], "properties": {},
            }}))
        beat, ready_by = monotonic() + interval, monotonic() + max(20, interval * 2)
        awaiting_ack = False
        while True:
            current = monotonic()
            if self.status != "connected" and current >= ready_by:
                raise TimeoutError
            if current >= beat:
                if awaiting_ack:
                    raise TimeoutError
                await socket.send(json.dumps({"op": 1, "d": self._sequence}))
                awaiting_ack = True
                beat = current + interval
            try:
                payload = await receive(max(0.01, beat - monotonic()))
            except TimeoutError:
                continue
            opcode = payload.get("op")
            if opcode in (7, 9):
                if opcode == 9:
                    self._session_id, self._sequence = "", None
                return
            if opcode == 11:
                awaiting_ack = False
            elif opcode == 0:
                kind, data = payload.get("t"), payload.get("d")
                if kind == "READY":
                    if not isinstance(data, dict) or not isinstance(data.get("session_id"), str):
                        raise ValueError
                    self._session_id = data["session_id"]
                    self.log.log("adapters.qqOfficial.log.ready")
                if kind in ("READY", "RESUMED"):
                    self.status, self.diagnostic = "connected", ""
                try:
                    self.dispatch(payload)
                except asyncio.QueueFull:
                    # Resume from the last event accepted by the consumer queue.
                    raise PublicError("adapters.qqOfficial.gatewayBacklog") from None
                if type(payload.get("s")) is int:
                    self._sequence = payload["s"]

    async def run(self) -> None:
        async with httpx.AsyncClient(timeout=15) as client:
            self.client = client
            try:
                async with asyncio.TaskGroup() as group:
                    group.create_task(self.credentials() if self.config.qq_transport == "webhook" else self.gateway())
                    while True:
                        message = await self.events.get()
                        try:
                            if isinstance(message, QQMessage):
                                await self.sink(self, message)
                            elif self.lifecycle is not None:
                                await self.lifecycle(self, *message)
                        except Exception as exc:
                            self.log.error(
                                Text("adapters.qqOfficial.log.messageFailed", name=describe_error(exc)), exc=exc
                            )
            finally:
                self.client, self.status = None, "disconnected"

    async def send_text(
        self, kind: str, target: str, text: str, message_id: str = "", sequence: int = 0,
        *, reference: str = "", wakeup: bool = False, markdown: bool = False,
    ) -> dict[str, Any]:
        if markdown and kind == "private":
            try:
                return await self.send(
                    kind, target, {"msg_type": 2, "markdown": {"content": text}},
                    message_id, sequence, reference=reference, wakeup=wakeup,
                )
            except QQOfficialSendError as exc:
                if exc.uncertain or (exc.code not in MARKDOWN_DENIED and exc.status != 403):
                    raise
                text = clean_outbound(text) or text
        return await self.send(
            kind, target, {"content": text, "msg_type": 0}, message_id, sequence,
            reference=reference, wakeup=wakeup,
        )

    async def send_image(
        self, kind: str, target: str, image: str, message_id: str = "", sequence: int = 0
    ) -> dict[str, Any]:
        media = await self.upload(kind, target, 1, base64.b64decode(image))
        return await self.send(kind, target, media, message_id, sequence)

    def destination(self, kind: str, target: str) -> str:
        if kind not in {"group", "private"} or not OPEN_ID.fullmatch(target):
            raise PublicError("adapters.log.invalidTarget")
        segment = "groups" if kind == "group" else "users"
        return f"/v2/{segment}/{target}"

    async def upload(
        self, kind: str, target: str, file_type: int, content: bytes | str, name: str = "",
    ) -> dict:
        path = self.destination(kind, target)
        params: dict[str, Any] = {"file_type": file_type, "srv_send_msg": False}
        if name:
            params["file_name"] = name
        if isinstance(content, str):
            params["url"] = content
        elif len(content) <= DIRECT_UPLOAD_LIMIT:
            params["file_data"] = base64.b64encode(content).decode("ascii")
        else:
            params["upload_id"] = await self.upload_parts(path, file_type, content, name or "image.png")
        result = await self.request("POST", path + "/files", params, expected="file_info")
        return {"msg_type": 7, "media": {"file_info": result["file_info"]}}

    async def upload_parts(self, path: str, file_type: int, content: bytes, name: str) -> str:
        def md5(data: bytes) -> str:
            return hashlib.md5(data, usedforsecurity=False).hexdigest()

        prepared = await self.request("POST", path + "/upload_prepare", {
            "file_type": file_type, "file_size": str(len(content)), "file_name": name,
            "md5": md5(content), "sha1": hashlib.sha1(content, usedforsecurity=False).hexdigest(),
            "md5_10m": md5(content[:10002432]),
        }, expected="upload_id")
        try:
            block_size = int(prepared["block_size"])
            if block_size <= 0:
                raise ValueError
            parts = sorted(prepared["parts"], key=lambda part: part["index"])
            if [part["index"] for part in parts] != list(range((len(content) + block_size - 1) // block_size)):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise PublicError("adapters.qqOfficial.invalidUpload") from None
        assert self.client is not None
        for index, part in enumerate(parts):
            block = content[index * block_size : (index + 1) * block_size]
            url = part.get("presigned_url")
            try:
                parsed = urlsplit(url) if isinstance(url, str) else None
                if not parsed or parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                    raise ValueError
                response = await self.client.put(
                    url, content=block, follow_redirects=False, timeout=60,
                    headers={"Content-Type": "application/octet-stream"},
                )
                response.raise_for_status()
            except (ValueError, httpx.HTTPError):
                raise PublicError("adapters.qqOfficial.invalidUpload") from None
            await self.request("POST", path + "/upload_part_finish", {
                "upload_id": prepared["upload_id"], "part_index": index,
                "block_size": str(len(block)), "md5": md5(block),
            })
        return prepared["upload_id"]

    async def send(
        self, kind: str, target: str, payload: dict, message_id: str = "", sequence: int = 0,
        *, reference: str = "", wakeup: bool = False,
    ) -> dict[str, Any]:
        payload = payload.copy()
        if message_id:
            payload.update(msg_id=message_id, msg_seq=sequence)
        if reference:
            payload["message_reference"] = {"message_id": reference}
        if wakeup and kind == "private" and not message_id:
            payload["is_wakeup"] = True
        response = await self.request(
            "POST", self.destination(kind, target) + "/messages",
            payload, expected="id", sends_message=True,
        )
        return {"message_id": response["id"]}

    async def recall(self, kind: str, target: str, message_id: str) -> None:
        if message_id in {"", ".", ".."}:
            raise PublicError("adapters.log.officialNoId")
        await self.request(
            "DELETE", self.destination(kind, target) + "/messages/" + quote(message_id, safe="")
        )

    async def stream_chunk(
        self, target: str, message_id: str, sequence: int, stream_id: str,
        index: int, text: str, *, done: bool,
    ) -> str:
        payload = {
            "input_mode": "append", "input_state": 10 if done else 1, "index": index,
            "content_type": "markdown" if self.config.qq_markdown else "text",
            "content_raw": text, "msg_id": message_id, "msg_seq": sequence,
        }
        if stream_id:
            payload["stream_msg_id"] = stream_id
        result = await self.request(
            "POST", self.destination("private", target) + "/stream_messages",
            payload, expected="id", sends_message=True,
        )
        return result["id"]

    async def request(
        self, method: str, path: str, payload: dict | None = None,
        *, expected: str = "", sends_message: bool = False, params: dict | None = None,
    ) -> dict:
        try:
            token = await self.access_token()
        except httpx.HTTPError as exc:
            raise QQOfficialSendError(describe_error(exc)) from None
        assert self.client is not None
        try:
            response = await self.client.request(
                method, self.base_url + path, params=params,
                headers={"Authorization": f"QQBot {token}"},
                json=payload,
            )
        except httpx.HTTPError as exc:
            raise QQOfficialSendError(describe_error(exc), uncertain=sends_message) from None
        try:
            data = response.json()
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        code = data.get("code")
        if response.is_success and not code and (not expected or data.get(expected)):
            return data
        detail = f"HTTP {response.status_code}"
        if type(code) is int:
            detail += t("adapters.qqOfficial.errorCode", code=code)
            if code == ACTIVE_DENIED_CODE and sends_message:
                detail += t("adapters.qqOfficial.activeDenied")
        if response.status_code == 401:
            async with self._auth_lock:
                if self._access_token == token:
                    self._renew_at = 0
        raise QQOfficialSendError(
            detail, uncertain=sends_message and (response.is_success or response.status_code >= 500),
            status=response.status_code, code=code if type(code) is int else 0,
        )


class QQReplyStream:
    """Coalesce model deltas while preserving QQ's append order."""

    def __init__(
        self, bot: QQOfficial, target: str, message_id: str, reserve: Callable[[], Awaitable[int]]
    ):
        self.bot, self.target, self.message_id, self.reserve = bot, target, message_id, reserve
        self.sequence = 0
        self.stream_id = ""
        self.index = 0
        self.text = ""
        self.sent = ""
        self.failed = False
        self.uncertain = False
        self.reset = False
        self.send_task: asyncio.Task | None = None

    def add(self, delta: str) -> None:
        if not delta:
            self.reset = True
            return
        if self.reset or self.failed:
            return
        self.text += delta
        if self.send_task is None and self.text.strip():
            self.send_task = asyncio.create_task(self._flush())

    async def _flush(self) -> None:
        try:
            while not self.reset and not self.failed and len(self.sent) < min(len(self.text), QQ_TEXT_LIMIT):
                await asyncio.sleep(0.35)
                if not self.reset:
                    await self._send(self.text[len(self.sent):QQ_TEXT_LIMIT], done=False)
        finally:
            self.send_task = None

    async def _send(self, content: str, *, done: bool) -> None:
        try:
            if not self.sequence:
                self.sequence = await self.reserve()
                if not self.sequence:
                    self.failed = True
                    return
            self.stream_id = await self.bot.stream_chunk(
                self.target, self.message_id, self.sequence, self.stream_id, self.index, content, done=done,
            )
        except PublicError as exc:
            self.bot.log.debug(describe_error(exc))
            self.failed = True
            self.uncertain = isinstance(exc, QQOfficialSendError) and exc.uncertain
        else:
            self.index += 1
            self.sent += content

    async def finish(self, final: str) -> str:
        """Return the text still needing ordinary delivery."""
        self.reset = True
        if self.send_task is not None:
            await self.send_task
        if not self.stream_id:
            return "" if self.uncertain else final
        if self.failed:
            return "" if self.uncertain else final.removeprefix(self.sent)
        extra = final[len(self.sent):] if final.startswith(self.sent) else ""
        remaining = max(0, QQ_TEXT_LIMIT - len(self.sent))
        await self._send(extra[:remaining], done=True)
        if self.uncertain:
            return ""
        if not final.startswith(self.sent):
            return "" if final.strip() == self.sent.strip() else final
        return extra if self.failed else extra[remaining:]
