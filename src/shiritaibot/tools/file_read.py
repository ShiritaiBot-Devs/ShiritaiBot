"""Read files relative to the effective session workspace."""

from __future__ import annotations

import asyncio
import io
import mimetypes
import os
import re
import stat
from pathlib import Path

from PIL import Image

from shiritaibot.auth.guards import WORKSPACE_PROTECTED_PARTS, FileAccess, is_sensitive_relative
from shiritaibot.core import ActionAssessment, PublicError, Tool, session_dir, uid
from shiritaibot.core.logs import brief
from shiritaibot.i18n import t
from shiritaibot.knowledge.extract import OFFICE, decode_text, extension, sections_of
from shiritaibot.llm.media import MAX_DOWNLOAD_BYTES, cache_image, prepare_image, sniff
from shiritaibot.tools import schema

PROTECTED_PARTS = WORKSPACE_PROTECTED_PARTS
BINARY_CONTROLS = re.compile(r"[\x00-\x08\x0e-\x1f]")


def protected(relative: Path) -> bool:
    return bool(is_sensitive_relative(relative))


def page(text: str, start: int, end: int) -> dict:
    lines = []
    total = used = 0
    clipped = False
    for total, line in enumerate(io.StringIO(text, newline=None), 1):
        if start <= total <= min(end, start + 199) and used < 16000:
            line = f"{total}: " + line.removesuffix("\n")
            room = min(2000, 16000 - used)
            if len(line) > room:
                line = line[: room - 1] + "…"
                clipped = True
            lines.append(line)
            used += len(line) + 1
    last = start + len(lines) - 1 if lines else 0
    return {
        "content": "\n".join(lines),
        "total_lines": total,
        "start_line": start,
        "end_line": last,
        "truncated": clipped or start > 1 or last < total,
    }


def read(workspace: Path, args: dict, media: Path, access: FileAccess = FileAccess()) -> tuple[dict, str | None]:
    root = workspace.absolute()
    if not access.full_access and root.resolve() != root:
        raise PublicError("tools.workspaceRedirected")
    path = root / args["path"]
    if access.workspace_denied(root, path):
        raise PublicError("tools.fileRead.denied")
    path = path.resolve()
    if access.workspace_denied(root, path):
        raise PublicError("tools.fileRead.denied")
    result = {
        "path": (path.relative_to(root) if path.is_relative_to(root) else path).as_posix(),
        "total_lines": 0,
        "start_line": 0,
        "end_line": 0,
        "truncated": False,
    }
    if path == root and not root.exists():
        return {**result, "kind": "directory", "entries": []}, None
    if path.is_dir():
        entries = []
        with os.scandir(path) as items:
            for item in items:
                if not access.full_access and (protected(Path(item.name)) or item.is_symlink() or os.path.isjunction(item.path)):
                    continue
                if len(entries) == 100:
                    result["truncated"] = True
                    break
                info = item.stat(follow_symlinks=False)
                entries.append(
                    {
                        "name": item.name,
                        "kind": "directory" if stat.S_ISDIR(info.st_mode) else "file",
                        "bytes": info.st_size,
                    }
                )
        return {
            **result,
            "kind": "directory",
            "entries": sorted(entries, key=lambda e: e["name"]),
        }, None

    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or (not access.full_access and info.st_nlink > 1)
            or path.resolve() != path
            or not os.path.samestat(info, path.stat())
        ):
            raise PublicError("tools.fileRead.denied")
        if info.st_size > MAX_DOWNLOAD_BYTES:
            raise PublicError("tools.fileRead.tooLarge")
        data = stream.read(MAX_DOWNLOAD_BYTES + 1)
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise PublicError("tools.fileRead.tooLarge")
    result["bytes"] = len(data)
    if mime := sniff(data):
        prepared = prepare_image(data, limit_dimensions=True)
        if prepared is None:
            raise PublicError("tools.fileRead.badImage")
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
        key = uid()
        cache_image(media / key, prepared)
        return {
            **result,
            "kind": "image",
            "mime": mime,
            "width": width,
            "height": height,
            "image": t("markers.fileImage", key=key),
        }, key
    fmt = extension(path.name)
    if fmt in OFFICE or fmt == "pdf":
        sections = sections_of(data, fmt)
        text = "\n".join(
            line
            for s in sections
            for line in (f"[{s.label}]" if s.label else "", s.header, s.text)
            if line
        )
        if not text and fmt == "pdf":
            result["note"] = t("tools.fileRead.scanned")
        result["kind"] = "document"
    else:
        try:
            text = decode_text(data)
            if BINARY_CONTROLS.search(text):
                raise PublicError("knowledge.extract.notText")
        except PublicError:
            return {
                **result,
                "kind": "binary",
                "mime": mimetypes.guess_type(path.name)[0] or "application/octet-stream",
            }, None
        result["kind"] = "text"
    start = args.get("start_line", 1)
    end = args.get("end_line", start + 199)
    if end < start:
        raise PublicError("tools.fileRead.range")
    return {**result, **page(text, start, end)}, None


def file_read_tool(app) -> Tool:
    async def handler(ctx, args):
        workspace = session_dir(app.home, "workspaces", ctx.session)
        media = app.store.home / "media"
        try:
            result, key = await asyncio.to_thread(read, workspace, args, media, FileAccess(ctx.full_access))
        except (OSError, RuntimeError, ValueError):
            raise PublicError("tools.fileRead.unreadable") from None
        if key:
            try:
                await app.store.put("file_image", key, {"path": result["path"]}, ctx.session)
            except BaseException:
                (media / key).unlink(missing_ok=True)
                raise
        return result

    def assess_read(_ctx, args) -> ActionAssessment:
        path = str(args.get("path", "")).strip()
        summary = t("approvals.menu.summary.file", path=brief(path, 120)) if path else ""
        return ActionAssessment(summary=summary)

    line = {"type": "integer", "minimum": 1}
    return Tool(
        "file_read",
        "tools.fileRead.description",
        schema(
            {
                "path": {"type": "string", "minLength": 1, "maxLength": 2000},
                "start_line": line,
                "end_line": line,
            },
            ["path"],
        ),
        handler,
        risk="safe",
        category="files",
        assess=assess_read,
    )
