"""Images in user messages, rendered per model at request time.

History keeps the adapter's text markers; image-capable models receive the recent images
themselves, others a cached caption from the vision route or a placeholder.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import re
import sqlite3
from collections import OrderedDict
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from weakref import WeakValueDictionary

import httpx

from shiritaibot.adapters.onebot11 import qq_download_url
from shiritaibot.core import PublicError, canonical, fingerprint
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import get_logger
from shiritaibot.core.text import IMAGE_REF
from shiritaibot.i18n import DEFAULT_LOCALE, Text, active_locale, t
from shiritaibot.prompts import prompt

log = get_logger("llm.log.mediaSource")

# meme_view results carry this marker; rendering attaches the image or reports an error.
MEME_VIEW = re.compile(r"\[(?:表情图片|Sticker image) meme=([0-9a-f]{16})\]")  # i18n: ok
FILE_IMAGE_VIEW = re.compile(r"\[(?:本地图片|Local image) file=([0-9a-f]{16,32})\]")  # i18n: ok
# Base64 of this stays within the strictest provider per-image limit (5 MB).
MAX_IMAGE_BYTES = 3_750_000
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024
DOWNLOAD_FAILURE_TTL = 15 * 60
MAX_DOWNLOAD_FAILURES = 1024
MAX_PREFETCHED_IMAGES = 64
_failed_downloads: OrderedDict[tuple[str, str], float] = OrderedDict()
_image_locks: WeakValueDictionary[Path, asyncio.Lock] = WeakValueDictionary()


@asynccontextmanager
async def locked_qq_file(store, path: Path, row: dict):
    """Lock after authorization and slot admission. Recheck the binding after a wait."""
    lock = _image_locks.setdefault(path, asyncio.Lock())
    waiting = lock.locked()
    async with lock:
        if waiting:
            current = await store.get("qq_file", path.name)
            if not current or current["scope"] != row["scope"] or current.get("team") != row.get("team"):
                yield None
                return
            row = current
        yield row


async def _mark_qq_image(store, ref: str, scope: str, url: str, field: str, value: str) -> int:
    # A late response must not mark a replacement URL or change the rest of the record.
    return await store.execute(
        "UPDATE records SET data=json_set(data, ?, ?) "
        "WHERE kind='qq_file' AND id=? AND scope=? AND json_extract(data, '$.data.url') IS ?",
        (field, value, ref, scope, url),
    )


async def _expired_qq_url(response: httpx.Response) -> bool:
    """QQ also returns ordinary, retryable 400s. Only trust its explicit expiry code."""
    if response.status_code != 400:
        return False
    if response.headers.get("X-Errno", "").strip() == "-5503007":
        return True
    # Some CDN responses only carry the code in a small JSON body.
    body = await anext(response.aiter_bytes(4097), b"")
    if len(body) > 4096:
        return False
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        return False
    return isinstance(payload, dict) and str(payload.get("retcode")) == "-5503007"


async def record_qq_expiry(response: httpx.Response, store, ref: str, scope: str, url: str) -> bool:
    if not await _expired_qq_url(response):
        return False
    try:
        changed = await _mark_qq_image(store, ref, scope, url, "$.expired_image_url_hash", fingerprint(url))
    except sqlite3.Error:
        log.warning("llm.media.log.cacheFailed")
        return True
    if changed:
        log.debug("llm.media.log.expired")
    return True


def sniff(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def image_part(url: str) -> dict:
    return {"type": "image_url", "image_url": {"url": url}}


def view_marker(key: str) -> str:
    return t("markers.stickerImage", key=key)


def prepare_image(data: bytes, *, limit_dimensions: bool = False) -> bytes | None:
    mime = sniff(data)
    if mime is None:
        return None
    animated = mime == "image/gif" or (mime == "image/webp" and b"ANIM" in data[:64])
    if not animated and len(data) <= MAX_IMAGE_BYTES and not limit_dimensions:
        return data

    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as image:
            if not animated and len(data) <= MAX_IMAGE_BYTES and max(image.size) <= 2048:
                image.verify()
                return data
            image.thumbnail((2048, 2048))
            frame = ImageOps.exif_transpose(image).convert("RGBA")
            out = io.BytesIO()
            frame.save(out, "PNG", optimize=True)
            if out.tell() <= MAX_IMAGE_BYTES:
                return out.getvalue()
            # Keep transparency for ordinary images, flatten it only if lossless output is too big.
            rgb = Image.new("RGB", frame.size, "white")
            rgb.paste(frame, mask=frame.getchannel("A"))
            rgb.thumbnail((2048, 2048))
            for quality in (85, 65):
                out = io.BytesIO()
                rgb.save(out, "JPEG", quality=quality, optimize=True)
                if out.tell() <= MAX_IMAGE_BYTES:
                    return out.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        pass
    return None


def model_image(data: bytes) -> str | None:
    """A data URL for model input, or None when the bytes are not a supported image."""
    prepared = prepare_image(data)
    if prepared is None:
        return None
    return f"data:{sniff(prepared)};base64,{base64.b64encode(prepared).decode()}"


def cache_image(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_bytes(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _stage_image(path: Path, data: bytes) -> None:
    """Bound disk use for passive images and originals larger than the model limit."""
    staged = path.parent / "prefetch"
    cache_image(staged / path.name, data)
    files = []
    for item in staged.glob("[0-9a-f]" * 32):
        with suppress(FileNotFoundError):  # Another reader may have promoted the file.
            info = item.stat()
            files.append((info.st_mtime_ns, item, info.st_size))
    # Keep originals for file and sticker tools, within the same aggregate byte budget.
    size = 0
    for index, (_, item, length) in enumerate(sorted(files, reverse=True)):
        size += length
        if index >= MAX_PREFETCHED_IMAGES or size > MAX_PREFETCHED_IMAGES * MAX_IMAGE_BYTES:
            item.unlink(missing_ok=True)


def read_qq_original(path: Path, row: dict) -> bytes | None:
    """File tools must never present a resized model preview as the original attachment."""
    for candidate in (path.parent / "prefetch" / path.name, path):
        with suppress(OSError):
            data = candidate.read_bytes()
            preview = row.get("image_preview_hash")
            if not preview or hashlib.sha256(data).hexdigest() != preview:
                return data
    return None


def _read_image(path: Path, *, promote: bool) -> tuple[bytes | None, bool]:
    """Return the cached bytes and whether a staged original still needs a preview."""
    staged = path.parent / "prefetch" / path.name
    with suppress(OSError):
        # Feishu and older versions also keep originals here. Never rewrite them.
        return path.read_bytes(), False
    try:
        data = staged.read_bytes()
    except OSError:
        return None, False
    if promote:
        if len(data) > MAX_IMAGE_BYTES:
            return data, True
        try:
            staged.replace(path)
        except OSError:
            log.warning("llm.media.log.cacheFailed")
    return data, False


def retained(refs: list[str], limit: int) -> set[str]:
    """The images sent as pixels: the newest `limit`, evicted in batches.

    Evicting one image whenever a new one arrives turns an earlier message from image into
    caption text on every new picture, invalidating the cached prefix from there on.
    Letting the count grow up to limit + batch - 1 and then dropping the oldest batch keeps
    the rendered history unchanged between evictions.
    """
    newest = list(dict.fromkeys(reversed(refs)))
    if limit <= 0:
        return set()
    batch = max(1, (limit + 1) // 2)
    evicted = (len(newest) - limit) // batch * batch if len(newest) > limit else 0
    return set(newest[: len(newest) - evicted])


class ImageResolver:
    """One session's image refs for one call; downloads and captions persist across calls."""

    def __init__(self, llm, scope: str, settings):
        self.llm, self.scope, self.cfg = llm, scope, settings
        self.images: dict[str, str | None] = {}
        self.captions: dict[str, str | None] = {}

    @staticmethod
    def present(messages: list[dict]) -> bool:
        return any(
            isinstance(m.get("content"), str)
            and (
                (ImageResolver.qq_message(m) and IMAGE_REF.search(m["content"]))
                or (m["role"] == "tool" and (
                    MEME_VIEW.search(m["content"]) or FILE_IMAGE_VIEW.search(m["content"])
                ))
            )
            for m in messages
        )

    @staticmethod
    def qq_message(message: dict) -> bool:
        return message["role"] == "user" or (
            message["role"] == "tool" and message.get("_tool_name") == "group_context_query"
        )

    async def meme(self, key: str) -> str | None:
        """A stored meme as a model-ready data URL; memes are global, not session-bound."""
        if key not in self.images:
            try:
                data = await asyncio.to_thread((self.llm.store.home / "memes" / key).read_bytes)
            except OSError:
                data = None
            self.images[key] = await asyncio.to_thread(model_image, data) if data else None
        return self.images[key]

    async def image(self, ref: str) -> str | None:
        """A data URL, or None when the ref is foreign, expired or not an image."""
        if ref not in self.images:
            data = await self.load_bytes(ref)
            self.images[ref] = await asyncio.to_thread(model_image, data) if data else None
        return self.images[ref]

    async def load_bytes(self, ref: str, *, prefetch: bool = False) -> bytes | None:
        # Refs stay bound to their session even after the bytes are cached.
        local = ref.startswith("file:")
        key = ref.removeprefix("file:")
        row = await self.llm.store.get("file_image" if local else "qq_file", key)
        if not row or row["scope"] != self.scope:
            return None
        path = self.llm.store.home / "media" / key
        if local:
            try:
                return await asyncio.to_thread(path.read_bytes)
            except OSError:
                return None
        async with locked_qq_file(self.llm.store, path, row) as current:
            if not current:
                return None
            return await self._load_qq(ref, path, current, prefetch)

    async def _load_qq(self, ref: str, path: Path, row: dict, prefetch: bool) -> bytes | None:
        data, preview = await asyncio.to_thread(_read_image, path, promote=not prefetch)
        if data is not None and not preview:
            return data
        url = row.get("data", {}).get("url")
        failure_key = None
        original = None
        if data is None:
            if not isinstance(url, str) or not qq_download_url(url):
                return None
            url_hash = fingerprint(url)
            failure_key = (ref, url_hash)
            if (
                row.get("expired_image_url_hash") == url_hash
                or _failed_downloads.get(failure_key, 0) > monotonic()
            ):
                return None
            _failed_downloads.pop(failure_key, None)
            data = await self._download(ref, url, prefetch)
            if data is not None and not prefetch and len(data) > MAX_IMAGE_BYTES:
                original, preview = data, True
        if preview and data is not None:
            data = await asyncio.to_thread(prepare_image, data)
        if data is None:
            # A speculative failure must not spend the first real turn's retry.
            if failure_key and not prefetch:
                _failed_downloads[failure_key] = monotonic() + DOWNLOAD_FAILURE_TTL
                if len(_failed_downloads) > MAX_DOWNLOAD_FAILURES:
                    _failed_downloads.popitem(last=False)
            return None

        # A large original stays in bounded staging. Only its model-sized copy is permanent.
        try:
            if preview:
                changed = await _mark_qq_image(
                    self.llm.store, ref, self.scope, url, "$.image_preview_hash", hashlib.sha256(data).hexdigest(),
                )
                if not changed:
                    return None
            else:
                current = await self.llm.store.get("qq_file", ref)
                if not current or current["scope"] != self.scope or current["data"].get("url") != url:
                    return None
            await asyncio.to_thread(_stage_image if prefetch else cache_image, path, data)
            if original is not None:
                await asyncio.to_thread(_stage_image, path, original)
        except (OSError, sqlite3.Error):
            log.warning("llm.media.log.cacheFailed")
        return data

    async def _download(self, ref: str, url: str, prefetch: bool) -> bytes | None:
        report = log.debug if prefetch else log.warning
        chunks, size = [], 0
        try:
            async with self.llm.client.stream("GET", url, timeout=30) as response:
                if await record_qq_expiry(response, self.llm.store, ref, self.scope, url):
                    return None
                response.raise_for_status()
                async for chunk in response.aiter_bytes(65536):
                    size += len(chunk)
                    if size > MAX_DOWNLOAD_BYTES:
                        report("llm.media.log.tooLarge")
                        return None
                    chunks.append(chunk)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            response = exc.response if isinstance(exc, httpx.HTTPStatusError) else None
            report(
                Text(
                    "llm.media.log.downloadFailed",
                    name=response.reason_phrase if response else describe_error(exc, endpoint=False).partition("?")[0],
                    status=f" HTTP {response.status_code}" if response else "",
                    url=url.partition("?")[0].partition("#")[0][:200],
                )
            )
            return None
        data = b"".join(chunks)
        if sniff(data) is None:
            report("llm.media.log.unsupported")
            return None
        return data

    async def caption(self, ref: str) -> str | None:
        if not self.cfg.vision.caption or not self.cfg.routes.get("vision"):
            return None
        if ref not in self.captions:
            self.captions[ref] = await self._caption(ref)
        return self.captions[ref]

    async def _caption(self, ref: str) -> str | None:
        # Captions are written in the conversation's language (docs/I18N.md).
        locale = active_locale()
        cached = await self.llm.store.get("image_caption", ref)
        if (
            cached
            and cached["scope"] == self.scope
            and cached.get("locale", DEFAULT_LOCALE) == locale
        ):
            if ref.startswith("file:"):
                source = await self.llm.store.get("file_image", ref.removeprefix("file:"))
                if not source or source["scope"] != self.scope:
                    return None
            return cached["text"]
        url = await self.image(ref)
        if url is None:
            return None
        try:
            reply = await self.llm.complete(
                "vision",
                prompt("IMAGE_CAPTION", locale),
                [
                    {
                        "role": "user",
                        "content": [
                            image_part(url),
                            {"type": "text", "text": prompt("IMAGE_CAPTION_REQUEST", locale)},
                        ],
                    }
                ],
                [],
                settings=self.cfg,
            )
        except PublicError as exc:
            log.warning(Text("llm.media.log.captionFailed", exc=describe_error(exc)), "vision")
            return None
        text = " ".join(reply.text.split())[:1000]
        if text:
            await self.llm.store.put(
                "image_caption", ref, {"text": text, "locale": locale}, self.scope
            )
        return text or None

    async def render(self, messages: list[dict], model) -> list[dict]:
        native = "image" in model.modalities
        refs, views = [], []
        for message in messages:
            content = message.get("content")
            if not isinstance(content, str):
                continue
            if self.qq_message(message):
                refs.extend(IMAGE_REF.findall(content))
            if message["role"] == "tool":
                refs.extend("file:" + key for key in FILE_IMAGE_VIEW.findall(content))
                views.extend(MEME_VIEW.findall(content))
        limit = self.cfg.vision.max_images
        recent = retained(refs, limit) if native else set()
        recent_views = retained(views, limit) if native else set()
        result: list[dict] = []
        # Viewed memes follow the whole tool-result group as one user message, so
        # providers still see every tool result right after its call.
        attached: list[dict] = []
        rendered_refs: set[str] = set()

        def flush() -> None:
            if attached:
                result.append({"role": "user", "content": list(attached)})
                attached.clear()

        async def render_text(content: str, tool_result: bool = False) -> str | list[dict]:
            parts, text, end = [], "", 0
            for match in IMAGE_REF.finditer(content):
                ref = match[1]
                text += content[end : match.start()]
                end = match.end()
                label = t("markers.imageLabel", ref=ref)
                if ref in rendered_refs:
                    text += label
                    continue
                url = await self.image(ref) if ref in recent else None
                if url:
                    rendered_refs.add(ref)
                    if tool_result:
                        attached.extend([{"type": "text", "text": label}, image_part(url)])
                        text += label
                    else:
                        parts.extend([{"type": "text", "text": text + label}, image_part(url)])
                        text = ""
                    continue
                caption = await self.caption(ref)
                text += t("markers.imageCaption", ref=ref, caption=caption or t("llm.media.noImage"))
            text += content[end:]
            if not parts:
                return text
            if text.strip():
                parts.append({"type": "text", "text": text})
            return parts

        for message in messages:
            content = message.get("content")
            if message["role"] != "tool":
                flush()
            if message["role"] == "tool" and isinstance(content, str) and FILE_IMAGE_VIEW.search(content):
                replacements = {}
                for key in dict.fromkeys(FILE_IMAGE_VIEW.findall(content)):
                    ref = "file:" + key
                    url = await self.image(ref) if ref in recent else None
                    if url:
                        label = t("markers.fileImage", key=key)
                        if ref not in rendered_refs:
                            attached.extend([{"type": "text", "text": label}, image_part(url)])
                            rendered_refs.add(ref)
                        replacements[key] = label
                    else:
                        note = await self.caption(ref) or t("llm.media.noImage" if native else "llm.media.fileNoVision")
                        # Tool content is serialized JSON, including the caption string.
                        replacements[key] = json.dumps(note, ensure_ascii=False)[1:-1]
                content = FILE_IMAGE_VIEW.sub(lambda m: replacements[m[1]], content)
                message = {**message, "content": content}
            if message["role"] == "tool" and isinstance(content, str) and MEME_VIEW.search(content):
                if not native:
                    result.append({**message, "content": canonical({"error": t("llm.media.noVision")})})
                    continue
                notes: dict[str, str] = {}
                for key in dict.fromkeys(MEME_VIEW.findall(content)):
                    url = await self.meme(key) if key in recent_views else None
                    if url:
                        notes[key] = t("markers.stickerAttached", key=key)
                        attached += [
                            {"type": "text", "text": t("markers.stickerViewed", key=key)},
                            image_part(url),
                        ]
                    else:
                        notes[key] = t("markers.stickerDropped", key=key)
                # Replace the stored marker in whichever language it was written.
                content = MEME_VIEW.sub(lambda match: notes[match[1]], content)
                result.append({**message, "content": content})
                continue
            if (
                not self.qq_message(message)
                or not isinstance(content, str)
                or not IMAGE_REF.search(content)
            ):
                result.append(message)
                continue
            if message["role"] == "tool":
                try:
                    payload = json.loads(content)
                except json.JSONDecodeError:
                    result.append(message)
                    continue
                for row in payload.get("messages", []):
                    row["text"] = await render_text(row["text"], tool_result=True)
                result.append({**message, "content": canonical(payload)})
                continue
            result.append({**message, "content": await render_text(content)})
        flush()
        return result
