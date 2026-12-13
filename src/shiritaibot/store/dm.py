from __future__ import annotations

import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

from shiritaibot.core import Context, PublicError, now, session_dir


def reset_hint(stamp: float) -> str:
    """Local clock time of the next UTC-midnight quota reset, e.g. 08:00."""
    reset = stamp - stamp % 86400 + 86400
    return datetime.fromtimestamp(reset).astimezone().strftime("%H:%M")


def quota_window(stamp: float, period: str) -> tuple[float, float]:
    local = datetime.fromtimestamp(stamp).astimezone()
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        start -= timedelta(days=start.weekday())
    elif period == "month":
        start = start.replace(day=1)
    if period == "month":
        reset = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    else:
        reset = start + timedelta(days=7 if period == "week" else 1)
    return start.timestamp(), reset.timestamp()


ULID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def ulid() -> str:
    value = (int(now().timestamp() * 1000) << 80) | secrets.randbits(80)
    return "".join(ULID_ALPHABET[(value >> shift) & 31] for shift in range(125, -1, -5))


class DirectChats:
    def __init__(self, store):
        self.store = store
        self.session_labels: dict[str, dict] = {}

    async def load_labels(self, channel: str = "") -> None:
        """Keep display metadata available to synchronous loggers, per bot instance."""
        rows = await self.store.query(
            "SELECT s.id, s.number, s.title, s.user_id=i.user_id AS bound, "
            "i.platform, i.adapter_id, i.platform_user_id, i.nickname_cache "
            "FROM chat_sessions s JOIN user_identities i USING(channel_ref) WHERE s.deleted=0"
            + (" AND s.channel_ref=?" if channel else ""),
            (channel,) if channel else (),
        )
        if not channel:
            self.session_labels.clear()
        for row in rows:
            if row["bound"]:
                self.session_labels[row["id"]] = row
            else:
                self.session_labels.pop(row["id"], None)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator:
        async with self.store.lock:
            db = self.store.db
            await db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                await db.commit()
            except BaseException:
                await db.rollback()
                raise

    async def identity(
        self, channel: str, platform: str, actor: str, name: str, *, owner: bool,
        tier: str, seen: bool = True,
    ) -> tuple[dict, bool]:
        stamp = int(now().timestamp())
        adapter = channel.split(":", 2)[1]
        first_seen = refresh_labels = False
        async with self.transaction() as db:
            row = await (await db.execute(
                "SELECT * FROM user_identities JOIN users ON users.id=user_id WHERE channel_ref=?",
                (channel,),
            )).fetchone()
            if row is None or (row["user_id"] == "owner") != owner:
                first_seen = seen
                refresh_labels = True
                user = "owner" if owner else "u_" + ulid()
                await db.execute(
                    "INSERT OR IGNORE INTO users(id,display_name,tier,created,updated) VALUES(?,?,?,?,?)",
                    (user, name, "owner" if owner else tier, stamp, stamp),
                )
                active = channel if row is None else "sess:" + ulid()
                await db.execute(
                    "INSERT INTO chat_sessions(id,user_id,channel_ref,number,last_message_at,created,updated) "
                    "SELECT ?,?,?,COALESCE(MAX(number),0)+1,COALESCE((SELECT MAX(created) FROM messages "
                    "WHERE session=?),0),?,? FROM chat_sessions WHERE channel_ref=?",
                    (active, user, channel, active, stamp, stamp, channel),
                )
                await db.execute(
                    "INSERT INTO user_identities VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(channel_ref) "
                    "DO UPDATE SET user_id=excluded.user_id,active_session=excluded.active_session,"
                    "nickname_cache=excluded.nickname_cache,last_seen=excluded.last_seen",
                    (channel, adapter, platform, actor, user, active, name, stamp if seen else 0),
                )
            elif seen:
                first_seen = not row["last_seen"]
                refresh_labels = bool(name) and name != row["nickname_cache"]
                await db.execute(
                    "UPDATE user_identities SET last_seen=?,nickname_cache=COALESCE(NULLIF(?,''),nickname_cache) "
                    "WHERE channel_ref=?", (stamp, name, channel),
                )
                if name and not owner:
                    await db.execute(
                        "UPDATE users SET display_name=?,updated=? WHERE id=? AND display_name<>?",
                        (name, stamp, row["user_id"], name),
                    )
            current = await (await db.execute(
                "SELECT i.*, u.tier FROM user_identities i JOIN users u ON u.id=i.user_id WHERE channel_ref=?",
                (channel,),
            )).fetchone()
        if refresh_labels:
            await self.load_labels(channel)
        return dict(current), first_seen

    async def for_channel(self, channel: str) -> dict:
        rows = await self.store.query(
            "SELECT i.*,u.tier FROM user_identities i JOIN users u ON u.id=i.user_id WHERE channel_ref=?",
            (channel,),
        )
        return rows[0] if rows else {}

    async def session(self, session: str) -> dict:
        rows = await self.store.query(
            "SELECT s.*, u.tier, i.platform, i.platform_user_id, i.nickname_cache, "
            "i.user_id AS bound_user, i.active_session FROM chat_sessions s "
            "JOIN users u ON u.id=s.user_id JOIN user_identities i USING(channel_ref) WHERE s.id=?",
            (session,),
        )
        return rows[0] if rows else {}

    async def sessions(self, ctx: Context) -> list[dict]:
        return await self.store.query(
            "SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session=s.id "
            "AND json_extract(m.data,'$.role') IN ('user','assistant')) AS messages "
            "FROM chat_sessions s WHERE user_id=? AND channel_ref=? AND archived=0 AND deleted=0 ORDER BY number",
            (ctx.user_id, ctx.channel),
        )

    async def change(self, ctx: Context, action: str, argument: str, *, max_sessions: int = 0) -> dict:
        async with self.transaction() as db:
            identity = await (await db.execute(
                "SELECT active_session FROM user_identities WHERE channel_ref=? AND user_id=?",
                (ctx.channel, ctx.user_id),
            )).fetchone()
            if not identity:
                raise PublicError("commands.dm.unavailable")
            active = identity["active_session"]
            rows = await (await db.execute(
                "SELECT * FROM chat_sessions WHERE channel_ref=? AND user_id=? AND archived=0 "
                "AND deleted=0 ORDER BY number", (ctx.channel, ctx.user_id),
            )).fetchall()
            stamp = int(now().timestamp())
            if action == "new":
                count = await (await db.execute(
                    "SELECT COUNT(*) FROM chat_sessions WHERE user_id=? AND archived=0 AND deleted=0",
                    (ctx.user_id,),
                )).fetchone()
                if max_sessions and count[0] >= max_sessions:
                    raise PublicError("commands.dm.limit", limit=max_sessions)
                session = "sess:" + ulid()
                await db.execute(
                    "INSERT INTO chat_sessions(id,user_id,channel_ref,number,title,created,updated) "
                    "SELECT ?,?,?,COALESCE(MAX(number),0)+1,?,?,? FROM chat_sessions WHERE channel_ref=?",
                    (session, ctx.user_id, ctx.channel, argument[:100], stamp, stamp, ctx.channel),
                )
                selected = await (await db.execute("SELECT * FROM chat_sessions WHERE id=?", (session,))).fetchone()
            else:
                if action in {"switch", "delete"} and not argument or action == "rename" and not argument:
                    raise PublicError("commands.dm.argument", command=action)
                if action == "rename" or not argument:
                    matches = [row for row in rows if row["id"] == active]
                elif argument.isascii() and argument.isdecimal():
                    matches = [row for row in rows if str(row["number"]) == argument]
                else:
                    matches = [row for row in rows if argument.casefold() in row["title"].casefold()]
                if len(matches) != 1:
                    raise PublicError("commands.dm.ambiguous" if matches else "commands.dm.missing")
                selected = matches[0]
            result = dict(selected)
            if action in {"switch", "new"}:
                active = result["id"]
            elif action == "rename":
                result["title"] = argument[:100]
                await db.execute(
                    "UPDATE chat_sessions SET title=?,updated=? WHERE id=?",
                    (result["title"], stamp, result["id"]),
                )
            elif action in {"archive", "delete"}:
                if len(rows) == 1:
                    raise PublicError("commands.dm.last")
                await db.execute(
                    "UPDATE chat_sessions SET archived=1,deleted=?,updated=? WHERE id=?",
                    (int(action == "delete"), stamp, result["id"]),
                )
                if active == result["id"]:
                    active = max(
                        (row for row in rows if row["id"] != active),
                        key=lambda row: (row["last_message_at"], row["number"]),
                    )["id"]
            await db.execute("UPDATE user_identities SET active_session=? WHERE channel_ref=?", (active, ctx.channel))
        if action == "delete":
            self.session_labels.pop(result["id"], None)
        elif action in {"new", "rename"}:
            await self.load_labels(ctx.channel)
        return result

    async def reserve_request(self, user_id: str, quota, models=()) -> None:
        stamp = now().timestamp()
        midnight, reset = quota_window(stamp, quota.limit_period)
        day_start = stamp - (stamp % 86400)
        async with self.transaction() as db:
            await db.execute("DELETE FROM dm_requests WHERE created<?", (midnight - 60,))
            counts = await (await db.execute(
                "SELECT SUM(created>=?) AS minute, SUM(created>=?) AS day FROM dm_requests "
                "WHERE user_id=? AND created>=?", (stamp - 60, day_start, user_id, min(day_start, stamp - 60)),
            )).fetchone()
            if quota.max_requests_per_minute and (counts["minute"] or 0) >= quota.max_requests_per_minute:
                raise PublicError("commands.dm.rateMinute")
            if quota.max_requests_per_day and (counts["day"] or 0) >= quota.max_requests_per_day:
                raise PublicError("commands.dm.rateQuota", time=datetime.fromtimestamp(reset).astimezone().strftime("%Y-%m-%d %H:%M %Z"))
            if quota.limit_kind == "tokens":
                limit = quota.limit_value or (quota.max_tokens_per_day if quota.limit_period == "day" else 0)
                used = await (await db.execute(
                    "SELECT SUM(COALESCE(json_extract(data,'$.total_tokens'),0)) FROM records "
                    "WHERE kind='usage' AND created>=? AND json_extract(data,'$.user_id')=?",
                    (midnight, user_id),
                )).fetchone()
                if limit and (used[0] or 0) >= limit:
                    raise PublicError("commands.dm.rateQuota", time=datetime.fromtimestamp(reset).astimezone().strftime("%Y-%m-%d %H:%M %Z"))
            elif quota.limit_kind == "cost" and quota.limit_value:
                from shiritaibot.store.statistics import cost, tokens
                rows = await (await db.execute(
                    "SELECT data FROM records WHERE kind='usage' AND created>=? "
                    "AND json_extract(data,'$.user_id')=?", (midnight, user_id)
                )).fetchall()
                spent = 0.0
                for row in rows:
                    data = json.loads(row["data"])
                    model = next((item for item in models if item.id == data.get("model")), None)
                    if model:
                        spent += cost(tokens(data.get("usage") or {}, data.get("protocol", "")), model) or 0
                if spent >= quota.limit_value:
                    raise PublicError("commands.dm.rateQuota", time=datetime.fromtimestamp(reset).astimezone().strftime("%Y-%m-%d %H:%M %Z"))
            elif quota.limit_kind == "turns" and quota.limit_value:
                used = await (await db.execute(
                    "SELECT COUNT(*) FROM dm_requests WHERE user_id=? AND created>=?", (user_id, midnight)
                )).fetchone()
                if used[0] >= quota.limit_value:
                    raise PublicError("commands.dm.rateQuota", time=datetime.fromtimestamp(reset).astimezone().strftime("%Y-%m-%d %H:%M %Z"))
            await db.execute("INSERT INTO dm_requests VALUES(?,?)", (user_id, stamp))

    async def usage(self, user_id: str, quota, models=()) -> dict:
        stamp = now().timestamp()
        start, reset = quota_window(stamp, quota.limit_period)
        rows = await self.store.query(
            "SELECT kind,data FROM records WHERE created>=? AND kind='usage' "
            "AND json_extract(data,'$.user_id')=?",
            (start, user_id),
        )
        requests = await self.store.query(
            "SELECT COUNT(*) AS count FROM dm_requests WHERE user_id=? AND created>=?", (user_id, start)
        )
        tokens_used = 0
        cost_used = 0.0
        for row in rows:
            if row["kind"] != "usage":
                continue
            data = json.loads(row["data"])
            usage = data.get("usage") or {}
            tokens_used += data.get("total_tokens") or usage.get("total_tokens") or 0
            model = next((item for item in models if item.id == data.get("model")), None)
            if model:
                from shiritaibot.store.statistics import cost, tokens
                cost_used += cost(tokens(usage, data.get("protocol", "")), model) or 0
        used = {"tokens": tokens_used, "turns": requests[0]["count"], "cost": cost_used}.get(quota.limit_kind, 0)
        limit = quota.limit_value or (quota.max_tokens_per_day if quota.limit_kind == "tokens" and quota.limit_period == "day" else 0)
        return {
            "kind": quota.limit_kind,
            "period": quota.limit_period,
            "used": used,
            "limit": limit,
            "reset_at": datetime.fromtimestamp(reset).astimezone().isoformat(),
        }

    def workspace(self, ctx: Context) -> Path:
        legacy = session_dir(self.store.home, "workspaces", ctx.session)
        if not ctx.user_id or not ctx.channel_ref or legacy.exists():
            return legacy
        safe_id = ctx.session.removeprefix("sess:") if ctx.session.startswith("sess:") else legacy.name
        return self.store.home / "workspaces" / "users" / ctx.user_id / "sessions" / safe_id

    async def user_routines(self, user_id: str, statuses: tuple[str, ...]) -> list[dict]:
        rows = await self.store.query(
            "SELECT r.data FROM records r JOIN chat_sessions s ON s.id=r.scope "
            "WHERE r.kind='routine' AND s.user_id=? AND s.deleted=0 "
            "AND json_extract(r.data,'$.status') IN (SELECT value FROM json_each(?)) "
            "ORDER BY r.updated DESC", (user_id, json.dumps(statuses)),
        )
        return [json.loads(row["data"]) for row in rows]

    async def list_users(self) -> list[dict]:
        return await self.store.query(
            "SELECT u.*, COALESCE((SELECT MAX(i.last_seen) FROM user_identities i WHERE i.user_id=u.id),0) AS last_seen "
            "FROM users u WHERE EXISTS (SELECT 1 FROM user_identities i WHERE i.user_id=u.id) "
            "ORDER BY u.id<>'owner', last_seen DESC, u.id"
        )

    async def set_tier(self, user: str, tier: str) -> bool:
        return bool(await self.store.execute(
            "UPDATE users SET tier=?,updated=? WHERE id=? AND id<>'owner'",
            (tier, int(now().timestamp()), user),
        ))
