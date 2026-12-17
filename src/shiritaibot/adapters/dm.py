import re
from dataclasses import replace
from pathlib import Path
from time import monotonic

from shiritaibot.core import Context, PublicError
from shiritaibot.i18n import t


async def register_dm(
    store, settings, adapter, actor: str, name: str = "", *, seen: bool = True,
    group: str = "", union_id: str = "",
):
    directory = getattr(store, "dm", None)
    if directory is None:
        return {}, False
    owner = actor == adapter.owner_id and not (group and adapter.type == "qq_official")
    if adapter.type == "onebot11":
        owner = owner or any(a.type == "onebot11" and a.owner_id == actor for a in settings.adapters)
    return await directory.identity(
        adapter.session(group or actor, group=bool(group)), adapter.type, actor, name[:200],
        owner=bool(actor and owner), tier=settings.dm_access.default_tier, seen=seen, union_id=union_id,
    )


def thread_context(ctx: Context, identity: dict) -> Context:
    if not identity:
        return ctx
    owner = identity["user_id"] == "owner"
    return replace(
        ctx, session=identity.get("active_session", ctx.session), channel_ref=ctx.session,
        user_id=identity["user_id"], user_tier=identity["tier"], owner=owner, verified_owner=owner,
        user_grants=identity.get("grants", {}), user_autonomy=identity.get("autonomy", {}),
        user_name=identity.get("display_name", ""),
    )


async def link_reply(directory, ctx, text):
    """Consume secrets before logging, recording group history, or running plugin hooks."""
    if not directory or not ctx.user_id:
        return None
    try:
        if not (m := re.fullmatch(r"/link(?:\s+([\s\S]*))?", text.strip(), re.I)):
            return None
        if reply := re.fullmatch(r"confirm[ \t]+([12])", m[1] or "", re.I):
            if ctx.group:
                return t("identity.private")
            accept = reply[1] == "1"
            if not await directory.confirm_link(ctx.channel, ctx.user_id, accept):
                return t("identity.invalidCode")
            return t("identity.confirmed" if accept else "identity.rejected")
        if m[1]:
            user = await directory.consume_link_code(ctx.user_id, m[1].strip())
            return t("identity.linked", user=user)
        if ctx.group:
            return t("identity.private")
        generated = await directory.link_code(ctx.user_id, ctx.channel)
        return t("identity.code", code=generated["code"])
    except PublicError as exc:
        return str(exc)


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
