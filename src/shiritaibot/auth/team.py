"""Resolve people and groups inside the current collaboration boundary."""

from __future__ import annotations

from collections import OrderedDict

from shiritaibot.config import ROLE_ALIASES, is_qq_official_session
from shiritaibot.core import Context, PublicError
from shiritaibot.core.media import FILE_LIMIT, Media, clean_name, content_type
from shiritaibot.i18n import t

MAX_SENDS = 3


class TeamDirectory:
    def __init__(self, app):
        self.app = app
        self.sent: OrderedDict[tuple[str, str], int] = OrderedDict()

    def connected(self, channel: str) -> bool:
        kind, adapter_id, target = channel.split(":", 2)
        bot = self.app.adapters.instances.get(adapter_id)
        if not bot or bot.status != "connected":
            return False
        settings = self.app.config.value
        adapter = next((a for a in settings.adapters if a.enabled and a.id == adapter_id), None)
        if not adapter or adapter.session(target.rpartition("/")[2], group=kind == "group") != channel:
            return False
        if hasattr(bot, "can_deliver") and not bot.can_deliver(kind, target):
            return False
        if kind == "group":
            return settings.access.group_allowed(adapter, target.rpartition("/")[2])
        return settings.dm_allowed(adapter, target.rpartition("/")[2], friend=True)

    async def resolve(self, target: str) -> str:
        """Resolve to a stable identifier. A colliding name is never guessed."""
        name = target.strip()
        if not name:
            raise PublicError("tools.team.unavailable")
        settings = self.app.config.value
        members = await self.app.store.query(
            "SELECT DISTINCT u.id, u.tier FROM users u LEFT JOIN user_identities i ON i.user_id=u.id "
            "WHERE u.id=? OR u.display_name=? OR i.nickname_cache=? OR (u.id='owner' AND ?=?)",
            (name, name, name, name, settings.owner_name),
        )
        matches = {u["id"] for u in members if u["tier"] != "blocked" and (
            u["id"] == "owner" or self._member(u["tier"])
        )}
        if name in matches:
            return name
        for adapter in settings.adapters:
            if not adapter.enabled:
                continue
            groups = settings.access.rules(adapter).groups
            bot = self.app.adapters.instances.get(adapter.id)
            names = await bot.group_names(refresh=False) if groups and hasattr(bot, "group_names") else {}
            for group in groups:
                session = adapter.session(group, group=True)
                if not self.app.permissions.context(Context(session, "", group=True)).collaborative:
                    continue
                if name == session:
                    return session
                info = await self.app.store.get("qq_official_chat", session) or {}
                label = await self.app.store.get("session", session) or {}
                if name in (group, names.get(group), info.get("name"), label.get("title")):
                    matches.add(session)
        if len(matches) != 1:
            raise PublicError("tools.team.unavailable")
        return matches.pop()

    def _member(self, tier: str) -> bool:
        return ROLE_ALIASES.get(tier, tier) in self.app.config.value.collaboration.member_roles

    async def route(self, key: str, *, file: bool = False) -> str:
        if key.startswith("group:"):
            if self.connected(key) and self.app.permissions.context(Context(key, "", group=True)).collaborative:
                if not (file and is_qq_official_session(key)):
                    return key
        else:
            rows = await self.app.store.query(
                "SELECT i.channel_ref, i.active_session FROM user_identities i JOIN users u ON u.id=i.user_id "
                "JOIN chat_sessions s ON s.id=i.active_session AND s.user_id=u.id AND s.channel_ref=i.channel_ref "
                "WHERE u.id=? AND u.tier<>'blocked' AND i.reachable=1 AND s.archived=0 AND s.deleted=0 "
                "ORDER BY (i.channel_ref=u.preferred_channel) DESC, i.last_seen DESC, i.channel_ref", (key,),
            )
            for row in rows:
                channel = row["channel_ref"]
                if not self.connected(channel) or (file and is_qq_official_session(channel)):
                    continue
                ctx = await self.app.permissions.stored_target_context(row["active_session"])
                if ctx.user_id == key and self.app.permissions.context(ctx).collaborative:
                    return ctx.session
        raise PublicError("tools.team.unavailable")

    async def creator(self, row: dict) -> Context:
        """Run jobs with the creator's current authority, never the reminder recipient's."""
        session = row["origin"]
        ctx = await self.app.permissions.stored_target_context(session)
        if session.startswith("group:"):
            from shiritaibot.store.identity import decode_user

            rows = await self.app.store.query(
                "SELECT u.* FROM users u JOIN user_pointers p ON p.user_id=u.id "
                "JOIN identity_group_activity a USING(binding,scope,actor_id) "
                "WHERE a.session=? AND a.actor_id=? AND u.id=?", (session, row["actor"], row["creator_id"]),
            )
            if not rows:
                raise PublicError("routine.missing")
            user = decode_user(rows[0])
            ctx = Context(
                session, row["actor"], group=True, channel_ref=session, user_id=user["id"],
                owner=user["id"] == "owner", verified_owner=user["id"] == "owner",
                user_tier=user["tier"], user_grants=user["grants"], user_autonomy=user["autonomy"],
                user_name=user["display_name"],
            )
        ctx = self.app.permissions.context(ctx)
        if (
            (ctx.user_id or ("owner" if ctx.owner else "")) != row["creator_id"]
            or not ctx.collaborative or not self.app.config.value.adapter_context_valid(ctx)
            or (row["kind"] == "job" and not ctx.access.granted("job", "routine"))
            or (row.get("target") and not ctx.access.granted("team_send", "team"))
        ):
            raise PublicError("routine.missing")
        return ctx

    async def validate(self, ctx: Context, args: dict) -> str:
        if not ctx.collaborative or not ctx.access.granted("team_send", "team"):
            raise PublicError("approvals.policyDenied")
        if args.get("path") and ctx.access.files.request_denied(ctx.files(self.app.home).workspace, args["path"]):
            raise PublicError("tools.fileRead.denied")
        key = await self.resolve(args["target"])
        await self.route(key, file=bool(args.get("path")))
        return key

    async def send(self, ctx: Context, args: dict) -> dict:
        media = None
        if path := args.get("path"):
            data = await ctx.files(self.app.home).read_bytes(path, limit=FILE_LIMIT)
            media = Media("file", clean_name(path), content_type(data, complete=True) or "application/octet-stream", data)
        key = await self.resolve(args["target"])
        session = await self.route(key, file=bool(media))
        if not ctx.collaborative or not ctx.access.granted("team_send", "team"):
            raise PublicError("approvals.policyDenied")
        turn = (ctx.session, ctx.turn)
        count = self.sent.get(turn, 0)
        if count >= MAX_SENDS:
            raise PublicError("tools.team.limit")
        self.sent[turn] = count + 1
        if len(self.sent) > 4096:
            self.sent.popitem(last=False)
        sender = ctx.user_id or ("owner" if ctx.owner else ctx.actor)
        name = " ".join((ctx.user_name or ctx.actor_name or sender).split())[:80]
        message = t("tools.team.from", sender=sender, name=name, message=args["message"])
        await self.app.adapters.enqueue(session, message, decorate=False, media=media, team_target=key)
        return {"queued": True, "target": key}
