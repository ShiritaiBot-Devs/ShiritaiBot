"""Resolve verified platform actors independently of their private delivery endpoints."""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from shiritaibot.core import PublicError, now

ULID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
POINTER = "binding=? AND scope=? AND actor_id=?"


def ulid() -> str:
    value = (int(now().timestamp() * 1000) << 80) | secrets.randbits(80)
    return "".join(ULID_ALPHABET[(value >> shift) & 31] for shift in range(125, -1, -5))


def decode_user(row) -> dict:
    user = dict(row)
    for key in ("grants", "autonomy"):
        user[key] = json.loads(user[key])
    if "reachable" in user:
        user["reachable"] = bool(user["reachable"])
    return user


def pointer(channel: str, platform: str, actor: str) -> tuple[str, str, str]:
    kind, _, target = channel.split(":", 2)
    binding, _, group = target.partition("/")
    if platform == "qq_official":
        return binding, f"group:{group}" if kind == "group" else "c2c", actor
    if platform == "feishu":
        return f"feishu.{binding}", "*", actor
    return "onebot11", "*", actor


async def one(db, query, args=()):
    return await (await db.execute(query, args)).fetchone()


async def ensure_user(db, user, name, tier, stamp):
    await db.execute(
        "INSERT OR IGNORE INTO users(id,display_name,tier,created,updated) VALUES(?,?,?,?,?)",
        (user, name, "owner" if user == "owner" else tier, stamp, stamp),
    )


async def endpoint(db, channel, platform, actor, name, user, seen, stamp):
    """Rotate the session on reassignment so the previous user's history stays private."""
    active = "sess:" + ulid() if await one(db, "SELECT 1 FROM chat_sessions WHERE id=?", (channel,)) else channel
    await db.execute(
        "INSERT INTO chat_sessions(id,user_id,channel_ref,number,last_message_at,created,updated) "
        "SELECT ?,?,?,COALESCE(MAX(number),0)+1,COALESCE((SELECT MAX(created) FROM messages "
        "WHERE session=?),0),?,? FROM chat_sessions WHERE channel_ref=?",
        (active, user, channel, active, stamp, stamp, channel),
    )
    await db.execute(
        "INSERT INTO user_identities(channel_ref,adapter_id,platform,platform_user_id,user_id,"
        "active_session,nickname_cache,last_seen,reachable) VALUES(?,?,?,?,?,?,?,?,"
        "COALESCE((SELECT json_extract(data,'$.active_messages') FROM records "
        "WHERE kind='qq_official_chat' AND id=?),1)) ON CONFLICT(channel_ref) DO UPDATE SET "
        "user_id=excluded.user_id,active_session=excluded.active_session,"
        "nickname_cache=excluded.nickname_cache,last_seen=excluded.last_seen",
        (channel, channel.split(":", 2)[1], platform, actor, user, active, name, stamp if seen else 0, channel),
    )


async def revoke_links(db, user):
    await db.execute("DELETE FROM identity_link_codes WHERE user_id=?", (user,))
    await db.execute("DELETE FROM identity_link_requests WHERE target_uid=? OR source_uid=?", (user, user))


async def merge(db, target: str, source: str, reason: str):
    from shiritaibot.memory.longterm import merge_user_entities

    if not source or source == target or source == "owner":
        raise PublicError("identity.invalidMerge")
    users = await db.execute_fetchall("SELECT id,tier FROM users WHERE id IN (?,?)", (target, source))
    if len(users) != 2 or any(row["tier"] == "blocked" for row in users):
        raise PublicError("identity.invalidMerge")
    await revoke_links(db, target)
    await revoke_links(db, source)
    await db.execute("UPDATE user_pointers SET user_id=?,source=? WHERE user_id=?", (target, reason, source))
    for table in ("user_identities", "chat_sessions", "dm_requests"):
        await db.execute(f"UPDATE {table} SET user_id=? WHERE user_id=?", (target, source))
    for key in ("user_id", "creator_id"):
        await db.execute(
            f"UPDATE records SET data=json_set(data,'$.{key}',?) WHERE kind IN ('usage','routine','session') "
            f"AND json_extract(data,'$.{key}')=?", (target, source),
        )
    await db.execute(
        "UPDATE messages SET data=json_set(data,'$._memory_profile',?) "
        "WHERE session IN (SELECT id FROM chat_sessions WHERE user_id=?) AND json_extract(data,'$._memory_profile')=?",
        ("default" if target == "owner" else f"user:{target}", target, f"user:{source}"),
    )
    await db.execute(
        "UPDATE records SET data=json_set(data,'$.target',?) WHERE kind='routine' "
        "AND scope='team' AND json_extract(data,'$.target')=?", (target, source),
    )
    await merge_user_entities(db, target, source)
    await db.execute("DELETE FROM users WHERE id=?", (source,))


class IdentityResolver:
    """Shared endpoint and actor directory for a single bot installation."""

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
            db.merge_locks = []
            await db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
            finally:
                try:
                    for schema in getattr(db, "merge_schemas", ()):
                        await db.execute(f"DETACH DATABASE {schema}")
                finally:
                    db.merge_schemas = []
                    for lock in db.merge_locks:
                        lock.release()
                    db.merge_locks = []

    async def for_channel(self, channel: str) -> dict:
        rows = await self.store.query(
            "SELECT i.*,u.tier,u.grants,u.autonomy,u.preferred_channel,u.display_name FROM user_identities i JOIN users u ON u.id=i.user_id WHERE channel_ref=?",
            (channel,),
        )
        return decode_user(rows[0]) if rows else {}

    async def identity(
        self, channel: str, platform: str, actor: str, name: str, *, owner: bool,
        tier: str, seen: bool = True, union_id: str = "",
    ) -> tuple[dict, bool]:
        key = pointer(channel, platform, actor)
        binding = key[0]
        stamp = int(now().timestamp())
        group = channel.startswith("group:")
        first = refresh = False
        union = None
        if platform != "onebot11" and isinstance(union_id, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,256}", union_id):
            union = ("feishu_union" if platform == "feishu" else binding.replace("qqofficial.", "qq_union."), "*", union_id)
        async with self.transaction() as db:
            ptr = await one(db, f"SELECT * FROM user_pointers WHERE {POINTER}", key)
            dm = None if group else await one(db, "SELECT * FROM user_identities WHERE channel_ref=?", (channel,))
            user = ptr["user_id"] if ptr else dm["user_id"] if dm else ""
            source = ptr["source"] if ptr else "auto"
            if owner:
                user, source = "owner", "owner_config"
                await ensure_user(db, user, name, tier, stamp)
            elif source == "owner_config":
                user, source = "", "detached"
            if source == "detached":
                union = None
            if union:
                alias = await one(db, f"SELECT * FROM user_pointers WHERE {POINTER}", union)
                if alias and alias["source"] == "detached":
                    union = None
                elif alias:
                    linked = alias["user_id"]
                    if user and user != linked:
                        target, other = (user, linked) if user == "owner" else (linked, user)
                        await merge(db, target, other, "union_id")
                        refresh = True
                    if user != "owner":
                        user = linked
                        if source == "auto":
                            source = "union_id"
            user = user or "u_" + ulid()
            await ensure_user(db, user, name, tier, stamp)
            if dm and dm["user_id"] != user and user != "owner" and dm["user_id"] != "owner" and not refresh:
                await merge(db, user, dm["user_id"], "union_id")
                refresh = True
            if refresh and dm:
                dm = await one(db, "SELECT * FROM user_identities WHERE channel_ref=?", (channel,))
            for item, origin in [(key, source), (union, "union_id")]:
                if item:
                    await db.execute(
                        "INSERT INTO user_pointers VALUES(?,?,?,?,?,?,?) ON CONFLICT(binding,scope,actor_id) "
                        "DO UPDATE SET user_id=excluded.user_id,source=excluded.source,"
                        "nickname=COALESCE(NULLIF(excluded.nickname,''),nickname),last_seen=MAX(last_seen,excluded.last_seen)",
                        (*item, user, name, origin, stamp if seen else 0),
                    )
            if group:
                await db.execute(
                    "INSERT OR REPLACE INTO identity_group_activity VALUES(?,?,?,?,?)", (channel, *key, stamp),
                )
                result = await one(db, "SELECT *,id AS user_id FROM users WHERE id=?", (user,))
            else:
                if not dm or dm["user_id"] != user:
                    first = seen
                    refresh = True
                    await endpoint(db, channel, platform, actor, name, user, seen, stamp)
                elif seen:
                    first = not dm["last_seen"]
                    refresh |= bool(name) and name != dm["nickname_cache"]
                    await db.execute(
                        "UPDATE user_identities SET last_seen=?,nickname_cache=COALESCE(NULLIF(?,''),nickname_cache) "
                        "WHERE channel_ref=?", (stamp, name, channel),
                    )
                if name and not owner and seen:
                    await db.execute(
                        "UPDATE users SET display_name=?,updated=? WHERE id=? AND "
                        "(display_name='' OR (display_name<>? AND (SELECT COUNT(*) FROM user_pointers WHERE user_id=?)=1))",
                        (name, stamp, user, name, user),
                    )
                result = await one(db, "SELECT i.*,u.tier,u.display_name,u.grants,u.autonomy,u.preferred_channel "
                                   "FROM user_identities i JOIN users u ON u.id=i.user_id WHERE channel_ref=?", (channel,))
        if refresh:
            await self.load_labels("" if union or group else channel)
        return decode_user(result), first

    async def context_valid(self, ctx) -> bool:
        if ctx.group:
            rows = await self.store.query(
                "SELECT p.user_id,u.* FROM identity_group_activity a JOIN user_pointers p USING(binding,scope,actor_id) "
                "JOIN users u ON u.id=p.user_id WHERE a.session=? AND a.actor_id=?", (ctx.channel, ctx.actor),
            )
            identity = decode_user(rows[0]) if rows else {}
        else:
            identity = await self.for_channel(ctx.channel)
            if identity.get("platform_user_id") != ctx.actor:
                return False
        return (
            identity.get("user_id") == ctx.user_id and identity.get("tier") == ctx.user_tier != "blocked"
            and (ctx.user_id == "owner") == ctx.owner
            and identity.get("grants") == ctx.user_grants and identity.get("autonomy") == ctx.user_autonomy
        )

    async def merge_users(self, target_uid: str, source_uid: str):
        async with self.transaction() as db:
            await merge(db, target_uid, source_uid, "admin_merge")
        await self.load_labels()

    async def unlink(self, user: str, key: tuple[str, str, str], tier: str):
        async with self.transaction() as db:
            row = await one(db, f"SELECT * FROM user_pointers WHERE {POINTER} AND user_id=?", (*key, user))
            if not row or row["source"] == "owner_config":
                raise PublicError("identity.invalidMerge")
            await revoke_links(db, user)
            stamp = int(now().timestamp())
            separate = "u_" + ulid()
            await ensure_user(db, separate, row["nickname"], tier, stamp)
            await db.execute(f"UPDATE user_pointers SET user_id=?,source='detached' WHERE {POINTER}", (separate, *key))
            endpoints = await db.execute_fetchall("SELECT * FROM user_identities WHERE user_id=?", (user,))
            for dm in endpoints:
                channel, platform, actor = dm["channel_ref"], dm["platform"], dm["platform_user_id"]
                if pointer(channel, platform, actor) == key:
                    await endpoint(db, channel, platform, actor, row["nickname"], separate, False, stamp)
                    await db.execute("UPDATE users SET preferred_channel='' WHERE id=? AND preferred_channel=?",
                                     (user, channel))
        await self.load_labels()

    async def link_code(self, user: str, created_by: str) -> dict:
        stamp = int(now().timestamp())
        async with self.transaction() as db:
            if not await one(db, "SELECT 1 FROM users WHERE id=? AND tier<>'blocked'", (user,)):
                raise PublicError("identity.unavailable")
            await db.execute("DELETE FROM identity_link_codes WHERE expires_at<=? OR user_id=?", (stamp, user))
            for _ in range(10):
                code = f"{secrets.randbelow(1000000):06d}"
                cur = await db.execute("INSERT OR IGNORE INTO identity_link_codes VALUES(?,?,?,?)",
                                       (code, user, created_by, stamp + 300))
                if cur.rowcount:
                    return {"code": code, "expires_at": stamp + 300}
            raise PublicError("identity.unavailable")

    async def consume_link_code(self, source_uid: str, code: str) -> str:
        stamp = int(now().timestamp())
        async with self.transaction() as db:
            await db.execute("DELETE FROM identity_link_attempts WHERE expires_at<=?", (stamp,))
            if await one(db, "SELECT 1 FROM identity_link_attempts WHERE user_id=? AND attempts>=5", (source_uid,)):
                raise PublicError("identity.limited")
            row = await one(db, "SELECT user_id FROM identity_link_codes WHERE code=? AND expires_at>?", (code, stamp))
            if not row:
                await db.execute("INSERT INTO identity_link_attempts VALUES(?,1,?) "
                                 "ON CONFLICT(user_id) DO UPDATE SET attempts=attempts+1", (source_uid, stamp + 300))
            else:
                target_uid = row["user_id"]
                await db.execute("DELETE FROM identity_link_codes WHERE code=?", (code,))
                if target_uid != source_uid:
                    await merge(db, target_uid, source_uid, "link_code")
        if not row:
            raise PublicError("identity.invalidCode")
        await self.load_labels()
        return target_uid

    async def request_link(self, source: str, target: str) -> dict:
        stamp = int(now().timestamp())
        async with self.transaction() as db:
            await db.execute("DELETE FROM identity_link_requests WHERE expires_at<=?", (stamp,))
            dm = await one(db,
                "SELECT i.* FROM user_identities i JOIN users u ON i.user_id=u.id "
                "WHERE i.user_id=? AND i.last_seen>0 AND i.reachable=1 AND u.tier<>'blocked' "
                "ORDER BY i.channel_ref=u.preferred_channel DESC,i.last_seen DESC LIMIT 1", (target,))
            if not dm or source == "owner" or target == source or not await one(db, "SELECT 1 FROM users WHERE id=? AND tier<>'blocked'", (source,)):
                raise PublicError("identity.unavailable")
            receipt = ulid()
            cur = await db.execute(
                "INSERT OR IGNORE INTO identity_link_requests(channel_ref,target_uid,source_uid,expires_at,receipt) "
                "VALUES(?,?,?,?,?)", (dm["channel_ref"], target, source, stamp + 300, receipt),
            )
            if not cur.rowcount:
                raise PublicError("identity.busy")
        return dict(dm, receipt=receipt)

    async def confirm_link(self, channel: str, user: str, accept: bool) -> bool:
        async with self.transaction() as db:
            row = await one(db, "SELECT r.source_uid FROM identity_link_requests r "
                            "JOIN user_identities i USING(channel_ref) WHERE channel_ref=? AND target_uid=? "
                            "AND i.user_id=target_uid AND expires_at>? AND EXISTS (SELECT 1 FROM records "
                            "WHERE kind='outbox' AND id=r.receipt AND json_extract(data,'$.status')='sent' "
                            "AND json_extract(data,'$.user_id')=r.target_uid AND json_extract(data,'$.channel_ref')=r.channel_ref)",
                            (channel, user, now().timestamp()))
            if not row:
                return False
            await db.execute("DELETE FROM identity_link_requests WHERE channel_ref=?", (channel,))
            if accept:
                await merge(db, user, row["source_uid"], "confirm")
        if accept:
            await self.load_labels()
        return True
