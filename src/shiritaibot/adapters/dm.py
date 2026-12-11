import re
from dataclasses import replace
from pathlib import Path
from time import monotonic

from shiritaibot.core import Context, PublicError


async def register_dm(store, settings, adapter, actor: str, name: str = "", *, seen: bool = True):
    directory = getattr(store, "dm", None)
    if directory is None:
        return {}, False
    return await directory.identity(
        adapter.session(actor), adapter.type, actor, name[:200], owner=actor == adapter.owner_id,
        tier=settings.dm_access.default_tier, seen=seen,
    )


def thread_context(ctx: Context, identity: dict) -> Context:
    return replace(
        ctx, session=identity["active_session"], channel_ref=ctx.session,
        user_id=identity["user_id"], user_tier=identity["tier"],
    )


def rejection_text(recent: dict[str, float], template: str, channel: str, actor: str) -> str:
    if not template:
        return ""
    stamp = monotonic()
    if len(recent) >= 1024:
        for key in [key for key, deadline in recent.items() if deadline <= stamp]:
            del recent[key]
    if recent.get(channel, 0) > stamp or len(recent) >= 1024:
        return ""
    recent[channel] = stamp + 60
    # Treat templates as text and allow only the documented placeholder.
    return template.replace("{user_id}", actor)


def attachment_name(value: str) -> str:
    basename = value.replace("\\", "/").rsplit("/", 1)[-1]
    safe = re.sub(r"[^\w. -]", "_", basename).strip(" .")
    path = Path(safe)
    suffix = path.suffix[:16]
    stem = path.stem.encode("utf-8")[:120].decode("utf-8", errors="ignore").strip(" .")
    return (stem or "file") + suffix


def save_inbox(workspace: Path, key: str, filename: str, data: bytes) -> str:
    from shiritaibot.llm.media import cache_image

    inbox = workspace / "inbox"
    if inbox.resolve() != inbox.absolute():
        raise PublicError("tools.workspaceRedirected")
    target = inbox / f"{key[:12]}_{attachment_name(filename)}"
    cache_image(target, data)
    return target.relative_to(workspace).as_posix()
