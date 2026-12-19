"""Resolve verified platform actors independently of their private delivery endpoints."""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace

from shiritaibot.config import ROLE_ALIASES, is_feishu_session, is_qq_official_session
from shiritaibot.core import PublicError, now

ULID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
POINTER = "binding=? AND scope=? AND actor_id=?"
GROUP_IDENTITY = """
    SELECT p.user_id, u.*, g.data AS group_autonomy
    FROM identity_group_activity a JOIN user_pointers p USING(binding,scope,actor_id)
    JOIN users u ON u.id=p.user_id
    LEFT JOIN group_user_autonomy g ON g.user_id=u.id AND g.session=a.session
    WHERE a.session=? AND a.actor_id=?
"""


def ulid() -> str:
    value = (int(now().timestamp() * 1000) << 80) | secrets.randbits(80)
    return "".join(ULID_ALPHABET[(value >> shift) & 31] for shift in range(125, -1, -5))


def decode_user(row) -> dict:
    user = dict(row)
    if (override := user.pop("group_autonomy", None)) is not None:
        user["autonomy"] = override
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
    if platform.startswith("ext_"):
        return f"{platform}:{channel.split(':', 2)[1]}", "*", actor
    return "onebot11", "*", actor


async def one(db, query, args=()):
    return await (await db.execute(query, args)).fetchone()


async def ensure_user(db, user, name, tier, stamp):
    await db.execute(
        "INSERT OR IGNORE INTO users(id,display_name,tier,created,updated) VALUES(?,?,?,?,?)",
        (user, name, "owner" if user == "owner" else tier, stamp, stamp),
    )


# Use both QQ delivery switches even when the event arrived before the first DM.
REACHABLE = """COALESCE((SELECT COALESCE(json_extract(data,'$.active_messages'),1)
    AND COALESCE(json_extract(data,'$.present'),1) FROM records
    WHERE kind='qq_official_chat' AND id={channel}),1)"""


async def backfill_endpoints(db):
    """Reuse the live resolver for valid legacy DMs. Explicit links always win."""
    rows = await db.execute_fetchall(
        "SELECT i.* FROM user_identities i JOIN users u ON u.id=i.user_id "
        "ORDER BY i.user_id<>'owner',i.last_seen DESC,i.channel_ref"
    )
    pointers = []
    for row in rows:
        channel, platform, actor = row["channel_ref"], row["platform"], row["platform_user_id"]
        prefix = f"private:{row['adapter_id']}:"
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", row["adapter_id"]) or not channel.startswith(prefix) or not actor:
            continue
        recipient = channel[len(prefix):]
        if platform == "onebot11":
            if recipient != actor or not actor.isdecimal():
                continue
        elif platform in ("qq_official", "feishu"):
            valid = is_qq_official_session if platform == "qq_official" else is_feishu_session
            if not valid(channel) or recipient.partition("/")[2] != actor:
                continue
        else:
            continue
        origin = "owner_config" if row["user_id"] == "owner" else "auto"
        pointers.append((
            *pointer(channel, platform, actor), row["user_id"], row["nickname_cache"], origin, row["last_seen"],
        ))
    await db.executemany(
        "INSERT OR IGNORE INTO user_pointers(binding,scope,actor_id,user_id,nickname,source,last_seen) "
        "VALUES(?,?,?,?,?,?,?)", pointers,
    )
    await db.execute(
        f"UPDATE user_identities SET reachable={REACHABLE.format(channel='user_identities.channel_ref')} "
        "WHERE platform='qq_official'"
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
        f"{REACHABLE.format(channel='?')}) ON CONFLICT(channel_ref) DO UPDATE SET reachable=excluded.reachable,"
        "user_id=excluded.user_id,active_session=excluded.active_session,"
        "nickname_cache=excluded.nickname_cache,last_seen=excluded.last_seen",
        (channel, channel.split(":", 2)[1], platform, actor, user, active, name, stamp if seen else 0, channel),
    )


async def revoke_links(db, user):
    await db.execute("DELETE FROM identity_link_codes WHERE user_id=?", (user,))
    await db.execute("DELETE FROM identity_link_requests WHERE target_uid=? OR source_uid=?", (user, user))


async def reassign_history(db, target: str, source: str):
    """Only rewrite identity metadata. Tool arguments, platform IDs and text are evidence."""
    from shiritaibot.store import owner_memory_scope

    old_profile = f"user:{source}"
    profile = "default" if target == "owner" else f"user:{target}"
    # A binding can appear in a subagent origin or a scheduled delivery as well
    # as directly on watches, turns, approvals, outbox items and usage records.
    for table, paths, old, new in (
        ("records", ("user_id", "creator_id", "origin.user_id", "team_target",
                     "event.payload.team_target", "event.payload.team_creator"), source, target),
        ("messages", ("user_id", "creator_id", "_user_id"), source, target),
        ("records", ("memory_profile", "origin.memory_profile"), old_profile, profile),
        ("messages", ("_memory_profile",), old_profile, profile),
        ("records", ("memory_scope",), owner_memory_scope(old_profile), owner_memory_scope(profile)),
    ):
        for path in paths:
            await db.execute(
                f"UPDATE {table} SET data=json_set(data,?,?) WHERE instr(data,?) AND json_extract(data,?)=?",
                (f"$.{path}", new, old, f"$.{path}", old),
            )
    await db.execute(
        "UPDATE records SET data=json_set(data,'$.target',?) WHERE kind='routine' "
        "AND scope='team' AND json_extract(data,'$.target')=?", (target, source),
    )
    await db.execute(
        "UPDATE records SET scope=?,data=json_set(data,'$.scope',?) WHERE kind='short_term' AND scope=?",
        (owner_memory_scope(profile), owner_memory_scope(profile), owner_memory_scope(old_profile)),
    )


async def merge(db, target: str, source: str, reason: str):
    from shiritaibot.memory.longterm import merge_user_entities

    if not source or source == target or source == "owner":
        raise PublicError("identity.invalidMerge")
    users = await db.execute_fetchall("SELECT id,tier FROM users WHERE id IN (?,?)", (target, source))
    if len(users) != 2 or any(row["tier"] == "blocked" for row in users):
        raise PublicError("identity.invalidMerge")
    await db.execute("UPDATE identity_link_sends SET source_uid=? WHERE source_uid=?", (target, source))
    await db.execute("DELETE FROM identity_link_attempts WHERE user_id=?", (source,))
    await revoke_links(db, target)
    await revoke_links(db, source)
    await db.execute("UPDATE user_pointers SET user_id=?,source=? WHERE user_id=?", (target, reason, source))
    for table in ("user_identities", "chat_sessions", "dm_requests"):
        await db.execute(f"UPDATE {table} SET user_id=? WHERE user_id=?", (target, source))
    await reassign_history(db, target, source)
    await merge_user_entities(db, target, source)
    # Linking must never carry a weaker approval policy into the target account.
    await db.execute("DELETE FROM group_user_autonomy WHERE user_id=?", (source,))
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
                result = await one(db, GROUP_IDENTITY, (channel, actor))
            else:
                if not dm or dm["user_id"] != user:
                    first = seen
                    refresh = True
                    await endpoint(db, channel, platform, actor, name, user, seen, stamp)
                elif seen:
                    first = not dm["last_seen"]
                    refresh |= bool(name) and name != dm["nickname_cache"]
                    await db.execute(
                        "UPDATE user_identities SET last_seen=?,nickname_cache=COALESCE(NULLIF(?,''),nickname_cache),"
                        f"reachable={REACHABLE.format(channel='?')} WHERE channel_ref=?", (stamp, name, channel, channel),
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

    async def lookup_ids(
        self, identifier: str, *, adapter: str = "", source_session: str = "", offset: int = 0,
    ) -> dict:
        """Resolve the source and its linked endpoints in the same SQLite snapshot."""
        page_size = 20
        identifier = identifier.strip()
        binding = ""
        if identifier.startswith("qqofficial.") and "/" in identifier:
            binding, _, identifier = identifier.partition("/")
        # Group activity is scoped to an actual channel. A union ID alone is never a recipient.
        rows = await self.store.query(
            """
            WITH endpoints(user_id, channel, session, platform, actor_id, last_seen) AS (
                SELECT user_id, channel_ref, active_session, platform, platform_user_id, last_seen
                FROM user_identities
                UNION ALL
                SELECT p.user_id, a.session, a.session,
                       CASE WHEN p.binding='onebot11' THEN 'onebot11'
                            WHEN p.binding LIKE 'qqofficial.%' THEN 'qq_official' ELSE 'feishu' END,
                       a.actor_id, a.last_seen
                FROM identity_group_activity a JOIN user_pointers p USING(binding,scope,actor_id)
            ), matched AS (
                SELECT DISTINCT user_id FROM endpoints
                WHERE (actor_id=?1 OR (user_id=?1 AND ?4=''))
                  AND (?2='' OR instr(channel, ':'||?2||':')>0)
                  AND (?3='' OR channel=?3 OR session=?3)
                  AND (?4='' OR (platform='qq_official' AND instr(channel, ':'||?4||'/')>0))
                LIMIT 2
            )
            SELECT e.*, (SELECT count(*) FROM matched) AS matches,
                   json_extract(r.data,'$.name') AS group_name
            FROM endpoints e JOIN matched USING(user_id)
            LEFT JOIN records r ON r.kind='qq_official_chat' AND r.id=e.channel AND e.channel LIKE 'group:%'
            ORDER BY e.last_seen DESC, e.channel, e.actor_id
            LIMIT ?5 OFFSET ?6
            """,
            (identifier, adapter, source_session, binding, page_size + 1, offset),
        )
        if not rows:
            return {"status": "not_found", "identities": []}
        if rows[0]["matches"] > 1:
            return {"status": "ambiguous", "identities": []}
        identities = []
        for row in rows[:page_size]:
            kind, instance, target = row["channel"].split(":", 2)
            item = {
                "adapter": instance, "platform": row["platform"], "target": kind,
                "session": row["session"], "actor_id": row["actor_id"],
            }
            if kind == "group":
                item["group_id"] = target.rsplit("/", 1)[-1]
                if row["group_name"]:
                    item["group_name"] = row["group_name"]
            identities.append(item)
        return {
            "status": "ok", "user_id": rows[0]["user_id"], "identities": identities,
            "next_offset": offset + page_size if len(rows) > page_size else None,
        }

    async def group_identity(self, session: str, actor: str) -> dict:
        rows = await self.store.query(GROUP_IDENTITY, (session, actor))
        return decode_user(rows[0]) if rows else {}

    async def refresh_group_autonomy(self, ctx):
        identity = await self.group_identity(ctx.channel, ctx.actor)
        current = replace(ctx, user_autonomy=identity.get("autonomy", {}))
        if not self._matches(current, identity):
            raise PublicError("approvals.bindingChanged")
        return current

    async def identity_valid(self, ctx) -> bool:
        if ctx.group:
            identity = await self.group_identity(ctx.channel, ctx.actor)
        else:
            identity = await self.for_channel(ctx.channel)
            if identity.get("platform_user_id") != ctx.actor:
                return False
        return self._matches(ctx, identity)

    @staticmethod
    def _matches(ctx, identity: dict) -> bool:
        return (
            identity.get("user_id") == ctx.user_id and identity.get("tier") == ctx.user_tier != "blocked"
            and (ctx.user_id == "owner") == ctx.owner
            and identity.get("grants") == ctx.user_grants and identity.get("autonomy") == ctx.user_autonomy
        )

    async def set_user_grant(self, ctx, user: str, key: str, action: str) -> None:
        async with self.transaction() as db:
            if not (ctx.owner and ctx.session.startswith("web:")):
                if ctx.group:
                    actor = await one(db, GROUP_IDENTITY, (ctx.channel, ctx.actor))
                else:
                    actor = await one(db, "SELECT i.user_id, u.* FROM user_identities i JOIN users u "
                                      "ON u.id=i.user_id WHERE i.channel_ref=? AND i.platform_user_id=?",
                                      (ctx.channel, ctx.actor))
                if not actor or not self._matches(ctx, decode_user(actor)):
                    raise PublicError("approvals.bindingChanged")
                if not ctx.owner and actor["tier"] != "admin":
                    raise PublicError("commands.access.adminOnly")
            target = await one(db, "SELECT tier, grants FROM users WHERE id=?", (user,))
            if not target:
                raise PublicError("commands.dm.missing")
            if user == "owner" or (target["tier"] == "admin" and not ctx.owner):
                raise PublicError("identity.invalidSettings")
            grants = json.loads(target["grants"])
            if action == "inherit":
                grants.pop(key, None)
            else:
                grants[key] = action == "on"
            await db.execute("UPDATE users SET grants=?,updated=? WHERE id=?",
                             (json.dumps(grants), int(now().timestamp()), user))

    async def set_group_autonomy(self, ctx, data: dict | None) -> dict:
        async with self.transaction() as db:
            row = await one(db, GROUP_IDENTITY, (ctx.channel, ctx.actor))
            if not row or not self._matches(ctx, decode_user(row)):
                raise PublicError("approvals.bindingChanged")
            key = (ctx.user_id, ctx.channel)
            if data is None:
                await db.execute("DELETE FROM group_user_autonomy WHERE user_id=? AND session=?", key)
                return json.loads(row["autonomy"])
            await db.execute(
                "INSERT INTO group_user_autonomy(user_id,session,data) VALUES(?,?,?) "
                "ON CONFLICT(user_id,session) DO UPDATE SET data=excluded.data",
                (*key, json.dumps(data)),
            )
            return data

    async def merge_users(self, target_uid: str, source_uid: str):
        async with self.transaction() as db:
            await merge(db, target_uid, source_uid, "admin_merge")
        await self.load_labels()

    async def unlink(self, user: str, key: tuple[str, str, str], default_tier: str):
        async with self.transaction() as db:
            row = await one(db, f"SELECT * FROM user_pointers WHERE {POINTER} AND user_id=?", (*key, user))
            if not row or row["source"] == "owner_config":
                raise PublicError("identity.invalidMerge")
            await revoke_links(db, user)
            stamp = int(now().timestamp())
            separate = "u_" + ulid()
            account = await one(db, "SELECT tier FROM users WHERE id=?", (user,))
            ranks = ("blocked", "guest", "member", "maintainer", "admin", "owner")
            tier = min(account["tier"], default_tier, key=lambda role: ranks.index(ROLE_ALIASES.get(role, role)))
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
            await db.execute("DELETE FROM identity_link_sends WHERE sent_at<=?", (stamp - 86400,))
            recent = await one(
                db, "SELECT COUNT(*) AS total, MAX(sent_at) AS latest FROM identity_link_sends WHERE source_uid=?",
                (source,),
            )
            if recent["total"] >= 5 or (recent["latest"] is not None and recent["latest"] > stamp - 300):
                raise PublicError("identity.requestLimited")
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
            await db.execute("INSERT INTO identity_link_sends VALUES(?,?)", (source, stamp))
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
