"""Pictures and files that plugins send, and files they download (docs/PLUGINS.md).

A plugin may only send files from its own data folder. The type is read from the content,
never trusted from the name, and every read stops one byte past the limit.
"""

from __future__ import annotations

import asyncio
import codecs
import mimetypes
import re
import unicodedata
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from shiritaibot.core import PublicError, uid
from shiritaibot.i18n import t

MIB = 1024 * 1024
IMAGE_LIMIT = 5 * MIB
FILE_LIMIT = 16 * MIB
DOWNLOAD_DEFAULT = 16 * MIB
DOWNLOAD_LIMIT = 50 * MIB
DOWNLOAD_TIMEOUT = 60
NAME_LIMIT = 100
SNIFF_BYTES = 64 * 1024

IMAGE_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif"}
# Content type → file name extensions allowed for it. Anything else (executables, scripts,
# unknown binaries) cannot be sent, whatever it is called.
FILE_TYPES: dict[str, frozenset[str]] = {
    "text/plain": frozenset(
        ".txt .ics .csv .tsv .json .md .log .xml .yaml .yml .toml .srt .vcf".split()
    ),
    "application/zip": frozenset(".zip .docx .xlsx .pptx .odt .ods .odp .epub".split()),
    "application/pdf": frozenset({".pdf"}),
    "image/png": frozenset({".png"}),
    "image/jpeg": frozenset({".jpg", ".jpeg"}),
    "image/gif": frozenset({".gif"}),
    "application/gzip": frozenset({".gz", ".tgz"}),
}
UNSAFE_NAME = re.compile(r'[<>:"/\\|?*]')

# The data folder of the plugin whose handler is running; set by the hook dispatcher.
current_plugin_dir: ContextVar[Path | None] = ContextVar("current_plugin_dir", default=None)


@dataclass(frozen=True)
class Media:
    """A picture or file on its way out. Send hooks can read it but not replace it."""

    kind: str  # "image" | "file"
    name: str
    mime: str
    data: bytes = field(repr=False)
    key: str = field(default_factory=uid, repr=False, compare=False)

    @property
    def size(self) -> int:
        return len(self.data)


def media_label(caption: str, media: Media) -> str:
    """What history and the model keep instead of the bytes: the caption, then a marker
    in the bot language. Nothing parses these markers; the WebUI reads ``_media``."""
    marker = t("markers.sentImage" if media.kind == "image" else "markers.sentFile", name=media.name)
    return f"{caption}\n{marker}" if caption.strip() else marker


def media_fallback(caption: str, media: Media, reason: str = "") -> str:
    """Text sent instead when a platform cannot deliver the picture or file."""
    note = t(
        "markers.imageNotSent" if media.kind == "image" else "markers.fileNotSent",
        name=media.name,
    )
    if reason:
        note = t("common.withDetail", label=note, detail=reason)
    return f"{caption}\n{note}" if caption.strip() else note


def sniff(head: bytes) -> str | None:
    """Binary types recognized by their first bytes."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return "application/zip"
    if head.startswith(b"\x1f\x8b"):
        return "application/gzip"
    return None


def is_text(data: bytes, *, complete: bool) -> bool:
    """UTF-8 without NUL bytes. A prefix may end inside a character."""
    if b"\x00" in data:
        return False
    try:
        codecs.getincrementaldecoder("utf-8")().decode(data, final=complete)
    except UnicodeDecodeError:
        return False
    return True


def content_type(data: bytes, *, complete: bool) -> str | None:
    return sniff(data[:16]) or ("text/plain" if data and is_text(data, complete=complete) else None)


def human_size(size: int) -> str:
    """2 MiB, 512 KiB: units read the same in every language."""
    if size >= MIB and size % MIB == 0 or size >= 10 * MIB:
        return f"{size // MIB} MiB"
    if size >= MIB:
        return f"{size / MIB:.1f} MiB"
    return f"{max(1, size // 1024)} KiB"


def limit_of(kind: str) -> int:
    return IMAGE_LIMIT if kind == "image" else FILE_LIMIT


def clean_name(name: str) -> str:
    """The last path component, without control or reserved characters, at most 100 long."""
    name = re.split(r"[/\\]", str(name))[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")
    name = UNSAFE_NAME.sub("_", name).strip().rstrip(".").strip()
    if len(name) > NAME_LIMIT:
        stem, dot, suffix = name.rpartition(".")
        if dot and 0 < len(suffix) <= 10:
            name = stem[: NAME_LIMIT - len(suffix) - 1] + "." + suffix
        else:
            name = name[:NAME_LIMIT]
    if not name or name.startswith("."):
        raise PublicError("plugins.media.badName")
    return name


def resolve(path: str | Path, root: Path) -> Path:
    """``path`` inside ``root`` (relative paths start at ``root``), following symlinks."""
    base = root.resolve()
    try:
        target = (base / Path(path)).resolve(strict=True)
    except (OSError, RuntimeError):
        raise PublicError("plugins.media.missing", name=Path(path).name) from None
    if target == base or not target.is_relative_to(base):
        raise PublicError("plugins.media.outside")
    if not target.is_file():
        raise PublicError("plugins.media.missing", name=Path(path).name)
    return target


def _describe(kind: str, data: bytes, name: str, *, complete: bool) -> tuple[str, str]:
    """(mime, name) for content that may be sent as ``kind``; raises if it may not."""
    if not data:
        raise PublicError("plugins.media.empty", name=name)
    if kind == "image":
        mime = sniff(data[:16])
        if mime not in IMAGE_TYPES:
            raise PublicError("plugins.media.notImage", name=name)
        stem, dot, suffix = name.rpartition(".")
        if not dot or "." + suffix.lower() not in FILE_TYPES[mime]:
            name = (stem if dot else name) + IMAGE_TYPES[mime]
        return mime, name
    mime = content_type(data, complete=complete)
    if mime is None:
        raise PublicError("plugins.media.badType", name=name)
    suffix = Path(name).suffix.lower()
    if suffix not in FILE_TYPES[mime]:
        raise PublicError("plugins.media.extension", name=name)
    if mime == "text/plain":
        mime = mimetypes.guess_type(name)[0] or mime
    return mime, name


def check(kind: str, path: str | Path, root: Path, name: str = "") -> tuple[Path, str]:
    """Quick check when a reply is created: location, size and the first bytes."""
    target = resolve(path, root)
    name = clean_name(name or target.name)
    limit = limit_of(kind)
    size = target.stat().st_size
    if size > limit:
        raise PublicError("plugins.media.tooLarge", name=name, size=human_size(limit))
    with target.open("rb") as stream:
        head = stream.read(SNIFF_BYTES)
    _, name = _describe(kind, head, name, complete=len(head) >= size)
    return target, name


def _read(target: Path, limit: int) -> bytes:
    with target.open("rb") as stream:
        return stream.read(limit + 1)


async def load(kind: str, path: str | Path, root: Path, name: str = "") -> Media:
    """Read and check the whole file in a worker thread, as it is about to be sent."""
    target = await asyncio.to_thread(resolve, path, root)
    name = clean_name(name or target.name)
    limit = limit_of(kind)
    data = await asyncio.to_thread(_read, target, limit)
    if len(data) > limit:
        raise PublicError("plugins.media.tooLarge", name=name, size=human_size(limit))
    mime, name = _describe(kind, data, name, complete=True)
    return Media(kind, name, mime, data)


async def fetch(url: str, max_bytes: int) -> bytes:
    """HTTPS download that follows no redirects and stops once ``max_bytes`` is passed."""
    chunks, size = [], 0
    async with httpx.AsyncClient(timeout=DOWNLOAD_TIMEOUT, follow_redirects=False) as client:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            async for chunk in response.aiter_bytes(65536):
                size += len(chunk)
                if size > max_bytes:
                    raise PublicError("plugins.download.tooLarge", size=human_size(max_bytes))
                chunks.append(chunk)
    return b"".join(chunks)
