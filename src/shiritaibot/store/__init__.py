from __future__ import annotations

import asyncio
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite

from shiritaibot.api.proactive import PREPARE_SESSION
from shiritaibot.config import RuntimeLimits
from shiritaibot.core import Context, EventBus, PublicError, canonical, now, session_dir, uid
from shiritaibot.core.logs import get_logger
from shiritaibot.i18n import LOCALES, Locale, Text, normalize, t
from shiritaibot.store.dm import DirectChats
from shiritaibot.store.identity import backfill_endpoints

# Call sites log a readable line themselves; this keeps the raw activity kind for debugging.
log = get_logger("chats.log.source")
GROUP_MESSAGES_KEPT = RuntimeLimits().group_messages
WEB_WORKSPACE_LIMIT = 50
PUT_RECORD = (
    "INSERT INTO records VALUES(?,?,?,?,?,?) ON CONFLICT(kind,id) DO UPDATE SET "
    "data=excluded.data,scope=excluded.scope,updated=excluded.updated"
)
MEMORY_PROFILE_FILTER = "COALESCE(json_extract(data,'$._memory_profile'),'default')=?"
FINISH_WEB_RECEIPTS = (
    "UPDATE records SET data=json_remove(json_set(data,'$.status',?),'$.payload'),updated=? "
    "WHERE kind='web_receipt' AND scope=? "
)
ACTIVE_WEB_RECEIPT = "AND json_extract(data,'$.status') IN ('waiting','dispatching','executing','queued','steering') "

# Keep title generation and the sidebar excerpt on the same visible message.
WEB_OPENING = """
    json_extract(data,'$.role')='user'
    AND (coalesce(json_extract(data,'$._command'),0)=0
         OR NOT is_settings_command(json_extract(data,'$.content')))
"""


def is_settings_command(text: str | None) -> bool:
    if not text:
        return False
    parts = text.strip().split(maxsplit=1)
    if len(parts) != 2:
        return False
    name, argument = parts
    name = name.lower()
    if name in {"/permission", "/permissions", "/tools"}:
        # A single group name requests details in the chat, without changing policy.
        return argument == "reset" or len(argument.split(maxsplit=1)) > 1
    return name in {"/model", "/persona", "/lang", "/mode"} or (
        name == "/grants" and argument.startswith(("revoke", "撤销"))  # i18n: ok
    )


def memory_context_key(session: str, profile: str) -> str:
    return session if profile == "default" else f"memory:{profile}:{session}"


async def context_window(
    store, session: str, memory_profile: str, *, dialogue_only: bool = False
) -> tuple[int, dict, int]:
    """Return the epoch, its Work projection, and the last excluded message sequence."""
    key = memory_context_key(session, memory_profile)
    epoch = await store.get("session_epoch", key)
    epoch_seq = epoch["seq"] if epoch else 0
    state = await store.get("context_state", key) or {}
    if state.get("epoch_seq", 0) != epoch_seq:
        state = {}
    cutoff = max(epoch_seq, state.get("seq", 0))
    if dialogue_only:
        window = await store.get("dialogue_window", key) or {}
        if window.get("epoch_seq", 0) == epoch_seq:
            cutoff = max(cutoff, window.get("seq", 0))
    return epoch_seq, state, cutoff


async def visible_turns(
    store, session: str, memory_profile: str, turns, *, cutoff: int | None = None,
    dialogue_only: bool = False,
) -> set[str]:
    """Turns of the session whose messages are still inside the model-facing window."""
    turns = [turn for turn in dict.fromkeys(turns) if turn]
    if not turns:
        return set()
    if cutoff is None:
        _, _, cutoff = await context_window(store, session, memory_profile, dialogue_only=dialogue_only)
    marks = ",".join("?" * len(turns))
    rows = await store.query(
        f"SELECT turn, MIN(seq) AS seq FROM active_messages WHERE session=? AND turn IN ({marks}) "
        f"AND {MEMORY_PROFILE_FILTER} GROUP BY turn",
        (session, *turns, memory_profile),
    )
    return {row["turn"] for row in rows if row["seq"] is not None and row["seq"] > cutoff}


def owner_memory_scope(profile: str) -> str:
    return "owner" if profile == "default" else f"memory:{profile}"


def proactive_trace_step(trace: dict | None, stamp: str, stage: str, detail: str, **fields) -> dict:
    row = trace or {"created": stamp}
    row.update(fields, stage=stage, updated=stamp)
    step = {"at": stamp, "stage": stage, "detail": detail[:1000]}
    row["steps"] = [*row.get("steps", []), step]
    return row


def web_input_text(payload: dict, *, locale: Locale | None = None) -> str:
    text = payload["text"]
    if files := payload.get("attachments"):
        paths = "\n".join("- " + canonical(file["path"]) for file in files)
        attachments = t("web.chatAttachedFiles", locale=locale) + "\n" + paths
        text = "\n\n".join(filter(None, (text.strip(), attachments)))
    return text


_UPLOAD_LINE = re.compile(r'^- "\.shiritaibot-uploads/([a-f0-9]{32})/([^"\\/\x00-\x1f]+)"$', re.MULTILINE)


def web_input_parts(text: str, *, merged: bool = False) -> tuple[str, list[dict[str, str]]]:
    """Split the model-facing suffix for display only, including previously stored turns."""
    if ".shiritaibot-uploads/" not in text:
        return text, []
    headings = {t("web.chatAttachedFiles", locale=locale) for locale in LOCALES}
    lines = text.split("\n")
    body: list[str] = []
    files: list[dict[str, str]] = []
    i = 0
    while i < len(lines):
        # Several steering messages may have been joined with a single newline.
        if lines[i] in headings and (merged or not i or not lines[i - 1]):
            end = i + 1
            block = []
            while end < len(lines) and (match := _UPLOAD_LINE.fullmatch(lines[end])):
                block.append({"id": match[1], "name": match[2]})
                end += 1
            if block and (merged or end == len(lines)):
                if body and not body[-1]:
                    body.pop()
                files.extend(block)
                i = end
                continue
        body.append(lines[i])
        i += 1
    return "\n".join(body), files


class Store:
    memory_context_key = staticmethod(memory_context_key)
    owner_memory_scope = staticmethod(owner_memory_scope)
    context_window = context_window
    visible_turns = visible_turns

    async def fork_input(self, ctx: Context, text: str) -> int:
        from .branches import fork

        return await fork(self, ctx, text)

    async def complete_input(self, ctx: Context, seq: int, user: dict) -> None:
        from .branches import complete_input

        await complete_input(self, ctx, seq, user)

    async def user_sessions(self, user_id: str) -> set[str]:
        rows = await self.query("SELECT id FROM chat_sessions WHERE user_id=?", (user_id,))
        return {row["id"] for row in rows}

    async def last_assistant_text(self, session: str, epoch_seq: int, profile: str) -> str:
        rows = await self.query(
            "SELECT json_extract(data,'$.content') AS text FROM messages WHERE session=? "
            f"AND seq>? AND {MEMORY_PROFILE_FILTER} AND json_extract(data,'$.role')='assistant' "
            "AND json_type(data,'$.content')='text' AND length(trim(json_extract(data,'$.content')))>0 "
            "ORDER BY seq DESC LIMIT 1", (session, epoch_seq, profile),
        )
        return rows[0]["text"] if rows else ""

    async def turn_projections(self, session: str, after: int) -> dict[str, dict]:
        rows = await self.query(
            "SELECT id,data FROM records WHERE kind='turn_context' AND scope=? "
            "AND json_extract(data,'$.seq')>?",
            (session, after),
        )
        return {row["id"]: json.loads(row["data"]) for row in rows}

    async def context_messages(
        self, session: str, start: int, current_turn: str, memory_profile: str,
        *, before_turn: bool, dialogue_limit: int | None,
    ) -> list[dict]:
        rows = await self._context_rows(
            session, start, current_turn, memory_profile, before_turn, dialogue_limit
        )
        for row in rows:
            row["data"] = json.loads(row["data"])
        return rows

    async def _context_rows(
        self, session: str, start: int, current_turn: str, memory_profile: str,
        before_turn: bool, limit: int | None,
    ) -> list[dict]:
        query = (
            "SELECT seq,turn,data FROM active_messages AS messages WHERE session=? AND seq>? AND turn!=? "
            f"AND {MEMORY_PROFILE_FILTER} AND COALESCE(json_extract(data,'$._command'),0)=0"
        )
        args = (session, start, current_turn, memory_profile)
        if before_turn and current_turn:
            # Keep the cursor before the active turn, even if another message
            # (such as a handoff) was appended after its first archived row.
            query += (
                " AND seq < COALESCE((SELECT MIN(seq) FROM active_messages AS messages WHERE session=? AND turn=?),"
                " messages.seq + 1)"
            )
            args = (*args, session, current_turn)
        if limit is not None:
            return await self.query(
                query
                + " AND (json_extract(data,'$.role')='user' OR (json_extract(data,'$.role')='assistant'"
                + " AND length(trim(json_extract(data,'$.content')))>0)) ORDER BY seq DESC LIMIT ?",
                (*args, limit),
            )
        return await self.query(query + " ORDER BY seq", args)

    def __init__(self, home: Path, bus: EventBus, *, config=None):
        self.home, self.bus = home, bus
        self.config = config
        self.lock = asyncio.Lock()
        self.dm = DirectChats(self)
        self.db: aiosqlite.Connection

    @property
    def group_messages_kept(self) -> int:
        return self.config.value.limits.group_messages if self.config else GROUP_MESSAGES_KEPT

    async def open(self, *, recover: bool = True) -> None:
        await asyncio.to_thread(self.home.mkdir, parents=True, exist_ok=True)
        self.db = await aiosqlite.connect(self.home / "state.sqlite3")
        self.db.row_factory = aiosqlite.Row
        await self.db.create_function("casefold", 1, str.casefold, deterministic=True)
        await self.db.create_function("is_settings_command", 1, is_settings_command, deterministic=True)
        await self.db.execute("PRAGMA journal_mode=WAL")
        await self.db.execute("PRAGMA busy_timeout=5000")
        # Every migration is idempotent (IF NOT EXISTS) and runs in file order.
        for path in sorted((Path(__file__).parent / "migrations").glob("*.sql")):
            await self.db.executescript(await asyncio.to_thread(path.read_text, encoding="utf-8"))
        # SQLite lacks ADD COLUMN IF NOT EXISTS. Older databases must stay
        # readable even if an upgrade was interrupted between two additions.
        for table, additions in {
            "users": {"preferred_channel": "TEXT NOT NULL DEFAULT ''", "grants": "TEXT NOT NULL DEFAULT '{}'",
                      "autonomy": "TEXT NOT NULL DEFAULT '{}'"},
            "user_identities": {"reachable": "INTEGER NOT NULL DEFAULT 1"},
            "identity_link_requests": {"receipt": "TEXT NOT NULL DEFAULT ''"},
        }.items():
            existing = {row["name"] for row in await self.db.execute_fetchall(f"PRAGMA table_info({table})")}
            for column, definition in additions.items():
                if column not in existing:
                    await self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        await backfill_endpoints(self.db)
        await self.db.commit()
        await self.dm.load_labels()
        if not recover:
            return
        for kind in ["turn", "subagent_run", "approval"]:
            while rows := await self.with_status(
                kind, ("running", "waiting_approval", "pending", "queued")
            ):
                for row in rows:
                    row["status"] = "interrupted"
                    log.debug(Text("chats.log.interrupted", kind=kind, value=row['id'][:8]))
                    await self.put(kind, row["id"], row, row.get("scope", ""))
        await self._recover_proactive_events()

    async def _recover_proactive_events(self) -> None:
        # A turn may have been cancelled on shutdown, interrupted above, or never started.
        # These events can no longer receive prepared() and must not time out into a notification.
        for row in await self.with_status("event", ("running", "preparing"), limit=-1):
            key = row["id"]
            if row.get("loop_started") is None and row.get("prepare_started") is None:
                # Rows written before attempts were stamped keep the old turn-based check.
                turns = await self.list("turn", scope=PREPARE_SESSION + key, limit=1)
                if turns and turns[0].get("status") not in {
                    "cancelled", "interrupted", "preparing", "pruning", "compacting", "wrapping_up",
                }:
                    continue
            # With an attempt timestamp, every turn started by that attempt is already over
            # (running turns were interrupted above). Earlier turns such as the waiting_input
            # left by a resolved interaction belong to a previous round and cannot vouch for it.
            stamp = now()
            timestamp = stamp.timestamp()
            event = row.get("event") or {}
            reason = t("proactive.interrupted")
            # The engine persists a notification before it marks the event processed.
            queued = await self.get("notification", key) is not None
            resend = (
                not queued
                and event.get("source") == "routine"
                and event.get("kind") == "routine.reminder"
            )
            row.update(
                status="interrupted",
                processed_at=stamp.isoformat(),
                reason=reason,
                loop_failed=True,
                notification_queued=queued or resend,
            )
            if resend:
                # A one-off reminder whose run was cut off before queueing still owes the
                # original target its delivery; tools already executed are not re-run.
                await self.insert("notification", key, await self._recovered_reminder(row, event, stamp))
            trace = proactive_trace_step(
                await self.get("proactive_trace", key),
                row["processed_at"], "interrupted", reason, id=key, scope="owner",
            )
            # A second restart must not leave the trace running after its event has ended.
            async with self.transaction() as db:
                for kind, data in (("event", row), ("proactive_trace", trace)):
                    await db.execute(
                        PUT_RECORD,
                        (kind, key, data.get("scope", ""), canonical(data), timestamp, timestamp),
                    )
            log.debug(Text("chats.log.interrupted", kind="event", value=key[:8]))

    async def _recovered_reminder(self, row: dict, event: dict, stamp) -> dict:
        payload = event.get("payload") or {}
        target = row.get("routine_session", "")
        if not target and isinstance(payload.get("routine_id"), str):
            routine = await self.get("routine", payload["routine_id"])
            if routine and routine.get("scope") != "team":
                target = routine.get("scope", "")
        note = {
            "importance": 4,
            "decision": "notify",
            "message": t("proactive.fallback.reminder", title=event.get("title", "")),
            "reason": t("proactive.reason.reminder"),
            "urgency": "critical",
            "source": "routine",
            "status": "pending",
            "created": stamp.timestamp(),
        }
        if target:
            note["target_session"] = target
        return note

    async def close(self) -> None:
        await self.db.close()

    async def execute(self, sql: str, args: tuple = ()) -> int:
        async with self.lock:
            cur = await self.db.execute(sql, args)
            await self.db.commit()
            return cur.rowcount

    async def query(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        async with self.lock:
            async with self.db.execute(sql, args) as cur:
                return [dict(row) for row in await cur.fetchall()]

    async def put(self, kind: str, key: str, data: dict, scope: str = "") -> dict:
        stamp = now().timestamp()
        body = {**data, "id": key, "scope": scope}
        await self.execute(PUT_RECORD, (kind, key, scope, canonical(body), stamp, stamp))
        self.bus.emit({"kind": kind, "id": key})
        return body

    async def finish_subagent(self, row: dict, record: dict) -> None:
        """Publish the terminal state only after both records are durable."""
        key = row["id"]
        turn = f"{key}:{record['round']}"
        stamp = now().timestamp()
        async with self.transaction() as db:
            await db.executemany(PUT_RECORD, [
                ("subagent_round", turn, key, canonical({**record, "id": turn, "scope": key}), stamp, stamp),
                ("subagent_run", key, row["scope"], canonical(row), stamp, stamp),
            ])
        self.bus.emit({"kind": "subagent_round", "id": turn})
        self.bus.emit({"kind": "subagent_run", "id": key})

    async def subagent_rounds(self, key: str, start: int) -> list[dict]:
        rows = await self.query(
            "SELECT data FROM records WHERE kind='subagent_round' AND scope=? "
            "AND json_extract(data, '$.round') >= ? ORDER BY json_extract(data, '$.round')",
            (key, start),
        )
        return [json.loads(row["data"]) for row in rows]

    @asynccontextmanager
    async def transaction(self):
        async with self.lock:
            try:
                yield self.db
                await self.db.commit()
            except BaseException:
                await self.db.rollback()
                raise

    async def insert(self, kind: str, key: str, data: dict, scope: str = "", *, on_insert=None) -> bool:
        stamp = now().timestamp()
        async with self.transaction() as db:
            result = await db.execute(
                "INSERT OR IGNORE INTO records VALUES(?,?,?,?,?,?)",
                (kind, key, scope, canonical({**data, "id": key, "scope": scope}), stamp, stamp),
            )
            if result.rowcount and on_insert:
                await on_insert(db)
            return bool(result.rowcount)

    async def get(self, kind: str, key: str) -> dict | None:
        rows = await self.query("SELECT data FROM records WHERE kind=? AND id=?", (kind, key))
        return json.loads(rows[0]["data"]) if rows else None

    async def list(self, kind: str, scope: str | None = None, limit: int = 500) -> list[dict]:
        sql, args = "SELECT data FROM records WHERE kind=?", (kind,)
        if scope is not None:
            sql += " AND scope=?"
            args += (scope,)
        rows = await self.query(sql + " ORDER BY updated DESC LIMIT ?", (*args, limit))
        return [json.loads(row["data"]) for row in rows]

    async def delete(self, kind: str, key: str) -> None:
        await self.execute("DELETE FROM records WHERE kind=? AND id=?", (kind, key))

    async def page(
        self, kind: str, page: int, page_size: int, approval_filter: str = "", *,
        mode: str = "", status: str = "",
    ) -> dict:
        where = "kind=?"
        args = [kind]
        if kind == "subagent_run":
            if mode:
                where += " AND COALESCE(json_extract(data,'$.mode'),'delegated')=?"
                args.append(mode)
            if status:
                where += " AND json_extract(data,'$.status')=?"
                args.append(status)
        if kind == "approval":
            # Pending self-reviews must never appear as actions in the owner's inbox.
            where += " AND NOT (json_extract(data,'$.status')='pending' AND COALESCE(json_extract(data,'$.boundary'),'')='workspace')"
        if kind == "approval" and approval_filter == "pending":
            where += " AND json_extract(data,'$.status')='pending' AND COALESCE(json_extract(data,'$.reviewer'),'')!='model'"
        elif kind == "approval" and approval_filter == "history":
            where += " AND (COALESCE(json_extract(data,'$.status'),'')!='pending' OR json_extract(data,'$.reviewer')='model')"
        # Count and read under one lock so a concurrent approval cannot empty the last page.
        async with self.lock:
            async with self.db.execute(
                f"SELECT COUNT(*) FROM records WHERE {where}", args
            ) as cursor:
                count_row = await cursor.fetchone()
                assert count_row is not None
                total = count_row[0]
            page = min(page, max(1, (total + page_size - 1) // page_size))
            async with self.db.execute(
                f"SELECT data FROM records WHERE {where} ORDER BY updated DESC,id DESC LIMIT ? OFFSET ?",
                (*args, page_size, (page - 1) * page_size),
            ) as cursor:
                items = [json.loads(row[0]) for row in await cursor.fetchall()]
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    async def with_status(
        self, kind: str, statuses: tuple[str, ...], limit: int = 1000, *, scope: str | None = None
    ) -> list[dict]:
        marks = ",".join("?" for _ in statuses)
        sql = (
            f"SELECT data FROM records WHERE kind=? AND json_extract(data,'$.status') IN ({marks})"
        )
        args = (kind, *statuses)
        if scope is not None:
            sql += " AND scope=?"
            args += (scope,)
        rows = await self.query(sql + " ORDER BY created LIMIT ?", (*args, limit))
        return [json.loads(row["data"]) for row in rows]

    async def append(
        self,
        session: str,
        turn: str,
        message: dict,
        *,
        memory_profile: str | None = None,
        require_turn: bool = False,
        group_cursor: tuple[int, int] | None = None,
    ) -> int | None:
        if memory_profile is not None:
            message = {**message, "_memory_profile": memory_profile}
        sql = "INSERT INTO messages(session,turn,data,created) SELECT ?,?,?,?"
        stamp = now().timestamp()
        args = (session, turn, canonical(message), stamp)
        if require_turn:
            # A delayed plugin reply must not recreate a chat deleted since dispatch.
            sql += " WHERE EXISTS (SELECT 1 FROM messages WHERE session=? AND turn=?)"
            args += (session, turn)
        ids = message.get("_client_ids") if session.startswith("web:") and message.get("role") == "user" else None
        async with self.lock:
            try:
                cur = await self.db.execute(sql, args)
                if cur.rowcount and session.startswith(("private:", "sess:")) and message.get("role") == "user":
                    await self.db.execute(
                        "UPDATE chat_sessions SET last_message_at=? WHERE id=?", (int(stamp), session)
                    )
                if cur.rowcount and group_cursor:
                    seq, epoch_seq = group_cursor
                    key = memory_context_key(session, memory_profile or "default")
                    cursor = {"id": key, "scope": session, "seq": seq, "epoch_seq": epoch_seq}
                    await self.db.execute(
                        "INSERT INTO records VALUES('group_context_cursor',?,?,?,?,?) "
                        "ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data,updated=excluded.updated",
                        (key, session, canonical(cursor), stamp, stamp),
                    )
                if cur.rowcount and isinstance(ids, (list, tuple)) and ids:
                    await self.db.execute(
                        FINISH_WEB_RECEIPTS + ACTIVE_WEB_RECEIPT + "AND id IN (SELECT value FROM json_each(?))",
                        ("archived", stamp, session, canonical([f"{session}/{key}" for key in ids])),
                    )
                if require_turn and cur.rowcount:
                    # Delayed plugin follow-ups belong to the path of the originating command.
                    await self.db.execute(
                        "INSERT INTO web_hidden SELECT ?,h.root,h.turn FROM web_hidden h "
                        "JOIN web_versions v ON v.seq=h.root WHERE h.turn=? AND v.session=? LIMIT 1",
                        (cur.lastrowid, turn, session),
                    )
                await self.db.commit()
                return cur.lastrowid if cur.rowcount else None
            except BaseException:
                await self.db.rollback()
                raise

    async def has_web_message(self, session: str, client_id: str) -> bool:
        rows = await self.query(
            "SELECT 1 FROM messages m WHERE m.session=? AND json_extract(m.data,'$.role')='user' "
            "AND json_type(m.data,'$._client_ids')='array' "
            "AND EXISTS (SELECT 1 FROM json_each(m.data,'$._client_ids') WHERE value=?) "
            "ORDER BY m.seq DESC LIMIT 1",
            (session, client_id),
        )
        return bool(rows)

    async def queued_web_receipts(self, session: str | None = None) -> list[dict]:
        sql = (
            "SELECT data FROM records WHERE kind='web_receipt' AND json_type(data,'$.payload')='object' "
            "AND json_extract(data,'$.status')='waiting'"
        )
        if session is not None:
            sql += " AND scope=?"
        rows = await self.query(sql + " ORDER BY rowid", () if session is None else (session,))
        return [json.loads(row["data"]) for row in rows]

    async def recoverable_web_receipts(self) -> list[dict]:
        rows = await self.query(
            "SELECT data FROM records WHERE kind='web_receipt' AND json_extract(data,'$.status')!='waiting' "
            "AND json_type(data,'$.payload')='object' ORDER BY created,rowid"
        )
        return [json.loads(row["data"]) for row in rows]

    async def cancel_web_queue(self, session: str, client_id: str | None = None) -> bool:
        sql = FINISH_WEB_RECEIPTS
        args: tuple = ("cancelled", now().timestamp(), session)
        if client_id is not None:
            sql += "AND json_extract(data,'$.status')='waiting' AND id=?"
            args += (f"{session}/{client_id}",)
        else:
            sql += "AND json_extract(data,'$.status') IN ('waiting','queued','steering')"
        changed = await self.execute(sql, args)
        if changed:
            self.bus.emit({"kind": "chat_queue", "session": session})
        return bool(changed)

    async def fail_web_receipt(self, row: dict, notice: str, status: str = "failed") -> bool:
        if not (payload := row.get("payload")):
            return False
        session, key = row["scope"], row["id"]
        turn, stamp = uid(), now().timestamp()
        profile = payload.get("memory_profile", "default")
        user = {
            "role": "user", "content": web_input_text(payload, locale=normalize(payload.get("locale"))),
            "_client_ids": [key.removeprefix(session + "/")], "_memory_profile": profile,
        }
        reply = {"role": "assistant", "content": notice, "_memory_profile": profile}
        async with self.lock:
            try:
                cur = await self.db.execute(
                    FINISH_WEB_RECEIPTS + ACTIVE_WEB_RECEIPT + "AND id=?", (status, stamp, session, key)
                )
                # A failed edit has no new path yet. Never append its input to the original.
                if cur.rowcount and not payload.get("edit_seq"):
                    await self.db.executemany(
                        "INSERT INTO messages(session,turn,data,created) VALUES(?,?,?,?)",
                        [(session, turn, canonical(item), stamp) for item in (user, reply)],
                    )
                await self.db.commit()
            except BaseException:
                await self.db.rollback()
                raise
        if cur.rowcount:
            self.bus.emit({"kind": "chat_history", "session": session})
            self.bus.emit({"kind": "chat_queue", "session": session})
        return bool(cur.rowcount)

    async def history(
        self,
        session: str,
        limit: int = 200,
        *,
        include_commands: bool = True,
        memory_profile: str = "default",
        timeline: bool = False,
        hide_settings_commands: bool = False,
        message_seq: int | None = None,
    ) -> list[dict]:
        epoch = await self.get("session_epoch", memory_context_key(session, memory_profile))
        condition = "" if include_commands else " AND COALESCE(json_extract(data,'$._command'),0)=0"
        if hide_settings_commands:
            condition += """ AND (
                COALESCE(json_extract(data,'$._command'),0)=0 OR NOT EXISTS (
                    SELECT 1 FROM messages c
                    WHERE c.session=messages.session AND c.turn=messages.turn
                    AND json_extract(c.data,'$._command')=1
                    AND json_extract(c.data,'$.role')='user'
                    AND is_settings_command(json_extract(c.data,'$.content'))
                )
            )"""
        args: tuple = (session, epoch["seq"] if epoch else 0, memory_profile)
        if message_seq is not None:
            condition += " AND seq=?"
            args += (message_seq,)
        recent = (
            "SELECT seq,turn,data FROM active_messages AS messages WHERE session=? AND seq>?"
            f" AND {MEMORY_PROFILE_FILTER}" + condition + " ORDER BY seq DESC LIMIT ?"
        )
        args += (limit,)
        if not timeline:
            rows = await self.query(f"SELECT data FROM ({recent}) ORDER BY seq", args)
            return [json.loads(row["data"]) for row in rows]

        if session.startswith("web:") and message_seq is None:
            # Keep the navigation points reachable even after a long tool-heavy turn.
            recent = (
                f"SELECT * FROM ({recent}) UNION SELECT seq,turn,data FROM active_messages "
                f"WHERE session=? AND seq>? AND {MEMORY_PROFILE_FILTER} "
                "AND seq IN (SELECT seq FROM web_versions WHERE session=?)"
            )
            args += (session, epoch["seq"] if epoch else 0, memory_profile, session)
        return await self._timeline(session, recent, args)

    async def proactive_timeline(self, session: str, tool_session: str) -> list[dict]:
        # This session belongs to a single event and may span multiple attempts.
        return await self._timeline(
            session,
            "SELECT seq,turn,data FROM messages WHERE session=? "
            "AND json_extract(data,'$.role') IN ('assistant','tool')",
            (session,),
            tool_session=tool_session,
        )

    async def _timeline(
        self, session: str, recent: str, args: tuple, *, tool_session: str = ""
    ) -> list[dict]:
        tool_session = tool_session or session
        rows = await self.query(
            "SELECT m.seq,m.turn,m.data,d.data AS diff,json_extract(t.data,'$.status') AS status,"
            "(julianday(json_extract(t.data,'$.finished')) - "
            "julianday(json_extract(t.data,'$.started'))) * 86400 AS elapsed "
            f"FROM ({recent}) m LEFT JOIN records t ON t.kind='turn' AND t.id=m.turn "
            "AND t.scope=? LEFT JOIN records d ON d.kind='tool_diff' AND d.scope=? "
            "AND d.id=m.turn||':'||json_extract(m.data,'$.tool_call_id') ORDER BY m.seq DESC",
            (*args, session, tool_session),
        )
        messages, finished = [], set()
        for row in rows:
            message = {**json.loads(row["data"]), "_seq": row["seq"], "_turn_id": row["turn"]}
            if session.startswith("web:") and message.get("role") == "user":
                text = message.get("_original_content")
                if text is None:
                    text = (message.get("content") or "").split("\n<context", 1)[0]
                body, files = web_input_parts(text, merged=len(message.get("_client_ids") or []) > 1)
                if files:
                    message.update(_display_content=body, _attachments=files)
            if row["diff"]:
                message["_file_diffs"] = json.loads(row["diff"])["files"]
            if (
                row["turn"] not in finished
                and message.get("role") == "assistant"
                and message.get("content")
                and row["elapsed"] is not None
            ):
                message["_elapsed_seconds"] = max(0, round(row["elapsed"]))
                message["_turn_status"] = row["status"]
                finished.add(row["turn"])
            messages.append(message)
        timeline_messages = messages[::-1]
        shell_calls = set()
        artifacts = {}
        for message in timeline_messages:
            for call in message.get("tool_calls") or ():
                if call.get("function", {}).get("name") == "shell":
                    shell_calls.add(call.get("id"))
            if message.get("role") == "tool" and message.get("tool_call_id") in shell_calls:
                try:
                    value = json.loads(message.get("content") or "{}")
                except ValueError:
                    continue
                if (
                    isinstance(value, dict)
                    and isinstance(value.get("artifact"), str)
                    and value.get("truncated")
                ):
                    artifacts[value["artifact"]] = message
        if artifacts:
            marks = ",".join("?" for _ in artifacts)
            for row in await self.query(
                f"SELECT id,json_extract(data,'$.content') AS content FROM records "
                f"WHERE kind='artifact' AND scope=? AND id IN ({marks})",
                (tool_session, *artifacts),
            ):
                try:
                    output = json.loads(row["content"])
                except (ValueError, TypeError):
                    continue
                if isinstance(output, dict) and isinstance(output.get("exit_code"), int):
                    out, err = output.get("stdout", ""), output.get("stderr", "")
                    if isinstance(out, str) and isinstance(err, str):
                        artifacts[row["id"]]["_shell_output"] = {
                            "exit_code": output["exit_code"],
                            "stdout": out[:16000],
                            "stderr": err[:16000],
                            "truncated": bool(output.get("truncated"))
                            or len(out) > 16000
                            or len(err) > 16000,
                        }
        return timeline_messages

    async def review_history(self, session: str, turn: str, memory_profile: str) -> list[dict]:
        epoch = await self.get("session_epoch", memory_context_key(session, memory_profile))
        # Keep recent tool evidence, but reserve space for the dialogue that prompted it.
        rows = await self.query(
            f"""WITH scoped AS NOT MATERIALIZED (
                SELECT seq,turn,data FROM active_messages AS messages WHERE session=? AND seq>?
                AND {MEMORY_PROFILE_FILTER} AND COALESCE(json_extract(data,'$._command'),0)=0
            ), recent AS (
                SELECT * FROM scoped ORDER BY seq DESC LIMIT 12
            ), user_inputs AS (
                SELECT * FROM scoped WHERE json_extract(data,'$.role')='user'
                ORDER BY seq DESC LIMIT 4
            ), replies AS (
                SELECT * FROM scoped WHERE json_extract(data,'$.role')='assistant'
                AND COALESCE(json_extract(data,'$.content'),'')!=''
                ORDER BY seq DESC LIMIT 4
            )
            SELECT * FROM recent UNION SELECT * FROM user_inputs UNION SELECT * FROM replies
            UNION SELECT * FROM scoped WHERE turn=? AND turn!='' AND json_extract(data,'$.role')='user'
            ORDER BY seq""",
            (session, epoch["seq"] if epoch else 0, memory_profile, turn),
        )
        return [
            {**json.loads(row["data"]), "_current_turn": bool(turn and row["turn"] == turn)}
            for row in rows
        ]

    async def reset_history(self, session: str, *, memory_profile: str = "default") -> None:
        key = memory_context_key(session, memory_profile)
        rows = await self.query(
            f"SELECT COALESCE(MAX(seq),0) AS seq FROM messages WHERE session=? AND {MEMORY_PROFILE_FILTER}",
            (session, memory_profile),
        )
        await self.put("session_epoch", key, {"seq": rows[0]["seq"]})
        await self.delete("context_state", key)
        await self.delete("session_tasks", key)
        self.bus.emit({"kind": "task_plan", "session": session})
        await self.delete("web_context", session)

    async def record_context_usage(self, session: str, mode: str, snapshot: dict) -> None:
        stamp = now().timestamp()
        data = canonical({"id": session, "scope": session, "latest_mode": mode, "modes": {mode: snapshot}})
        path = "$.modes." + mode
        await self.execute(
            """INSERT INTO records(kind,id,scope,data,created,updated) VALUES('web_context',?,?,?,?,?)
               ON CONFLICT(kind,id) DO UPDATE SET updated=excluded.updated,
               data=json_set(records.data,'$.latest_mode',?, ?,json_extract(excluded.data,?))""",
            (session, session, data, stamp, stamp, mode, path, path),
        )
        self.bus.emit({"kind": "web_context", "id": session})

    async def _web_workspace_history(self) -> list[dict[str, str]]:
        async with self.db.execute(
            "SELECT data FROM records WHERE kind='web_workspace_history' AND id='owner'"
        ) as cursor:
            if history := await cursor.fetchone():
                return json.loads(history["data"])["items"]
        # Seed older installations before replacing a chat's last reference to its directory.
        rows = await self.db.execute_fetchall(
            "SELECT id, json_extract(data,'$.path') AS path FROM records "
            "WHERE kind='web_workspace' AND id GLOB 'web:*' ORDER BY updated DESC, rowid DESC"
        )
        recent: dict[Path, dict[str, str]] = {}
        for row in rows:
            path = Path(row["path"] or "")
            if path.is_absolute() and path != session_dir(self.home, "workspaces", row["id"]):
                recent.setdefault(path, {"session": row["id"], "path": str(path)})
                if len(recent) == WEB_WORKSPACE_LIMIT:
                    break
        return list(recent.values())

    async def web_workspaces(self) -> list[dict[str, str]]:
        async with self.lock:
            return await self._web_workspace_history()

    async def set_web_workspace(self, session: str, path: Path | None) -> None:
        async with self.transaction() as db:
            recent = await self._web_workspace_history()
            # Bound future predictions even when switching back to the default directory.
            stamp = now().timestamp()
            default = session_dir(self.home, "workspaces", session)
            async with db.execute(
                "SELECT MAX(seq), (SELECT json_extract(data,'$.path') FROM records "
                "WHERE kind='web_workspace' AND id=?) FROM messages WHERE session=?", (session, session),
            ) as cursor:
                last = await cursor.fetchone()
            if last and last[0] and Path(last[1] or default) != (path or default):
                boundary = canonical({"id": session, "scope": session, "seq": last[0]})
                await db.execute(PUT_RECORD, ("web_prediction_boundary", session, session, boundary, stamp, stamp))
            if path is None:
                await db.execute("DELETE FROM records WHERE kind='web_workspace' AND id=?", (session,))
            else:
                data = canonical({"id": session, "scope": session, "path": str(path)})
                await db.execute(PUT_RECORD, ("web_workspace", session, session, data, stamp, stamp))
                if path != session_dir(self.home, "workspaces", session):
                    recent = [item for item in recent if Path(item["path"]) != path]
                    recent.insert(0, {"session": session, "path": str(path)})
            history = canonical({"id": "owner", "scope": "", "items": recent[:WEB_WORKSPACE_LIMIT]})
            await db.execute(PUT_RECORD, ("web_workspace_history", "owner", "", history, stamp, stamp))
        self.bus.emit({"kind": "web_workspace", "id": session})

    async def web_chats(self) -> list[dict]:
        rows = await self.query(f"""
            WITH ids(id) AS (
                SELECT 'web:owner' UNION SELECT id FROM web_chat
                UNION SELECT id FROM records WHERE kind='session' AND id GLOB 'web:*'
                UNION SELECT DISTINCT session FROM messages WHERE session GLOB 'web:*'
            )
            SELECT i.id, coalesce(c.title, a.title) AS title, coalesce(c.pinned,0) AS pinned,
                json_extract(w.data,'$.path') AS workspace,
                substr(coalesce(json_extract(m.data,'$._original_content'),
                                json_extract(m.data,'$.content')),1,320) AS opening
            FROM ids i LEFT JOIN web_chat c ON c.id=i.id
            LEFT JOIN messages m ON m.seq=(
                SELECT seq FROM active_messages WHERE session=i.id AND {WEB_OPENING}
                ORDER BY seq LIMIT 1
            )
            LEFT JOIN web_auto_title a ON a.seq=m.seq
            LEFT JOIN records w ON w.kind='web_workspace' AND w.id=i.id
            WHERE coalesce(c.deleted,0)=0 OR EXISTS (SELECT 1 FROM messages WHERE session=i.id)
            ORDER BY i.id
        """)
        for row in rows:
            opening = (row.pop("opening") or "").split("\n<context", 1)[0]
            # Later file paths can be cut off by the SQL excerpt. Only the first is needed.
            if match := _UPLOAD_LINE.search(opening):
                body, files = web_input_parts(opening[:match.end()])
                if files:
                    opening = body or files[0]["name"]
            opening = " ".join(opening.split())
            row["title"] = row["title"] or (
                t("chats.defaultChat") if row["id"] == "web:owner" else opening[:48] or t("chats.newChat")
            )
            row["pinned"] = bool(row["pinned"])
            if row["workspace"] and Path(row["workspace"]) == session_dir(self.home, "workspaces", row["id"]):
                row["workspace"] = None
        return rows

    async def needs_web_title(self, session: str, seq: int) -> bool:
        return bool(await self.query(f"""
            SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM web_chat WHERE id=? AND title IS NOT NULL)
            AND NOT EXISTS (SELECT 1 FROM web_auto_title WHERE seq=?)
            AND ? = (SELECT seq FROM active_messages WHERE session=? AND {WEB_OPENING}
                     ORDER BY seq LIMIT 1)
        """, (session, seq, seq, session)))

    async def save_web_title(self, session: str, seq: int, title: str) -> None:
        # A hidden version may finish late. Cache its result only for that message.
        changed = await self.execute("""
            INSERT INTO web_auto_title(seq,title)
            SELECT seq,? FROM messages WHERE session=? AND seq=?
            AND NOT EXISTS (SELECT 1 FROM web_chat WHERE id=? AND title IS NOT NULL)
            ON CONFLICT(seq) DO NOTHING
        """, (title, session, seq, session))
        if changed:
            self.bus.emit({"kind": "web_chat_title", "session": session})

    async def update_web_chat(self, session: str, title: str | None, pinned: bool | None) -> None:
        changed = await self.execute(
            "INSERT INTO web_chat(id,title,pinned) VALUES(?,?,coalesce(?,0)) "
            "ON CONFLICT(id) DO UPDATE SET title=coalesce(excluded.title,web_chat.title),"
            "pinned=coalesce(?,web_chat.pinned),deleted=0 "
            "WHERE web_chat.deleted=0 OR EXISTS (SELECT 1 FROM messages WHERE session=?)",
            (session, title, pinned, pinned, session),
        )
        if not changed:
            raise PublicError("chats.deleted")

    async def delete_web_chat(self, session: str) -> None:
        async with self.lock:
            try:
                await self.db.execute(
                    "DELETE FROM message_fts WHERE rowid IN (SELECT seq FROM messages WHERE session=?)",
                    (session,),
                )
                for table in ("web_hidden", "web_branch_state"):
                    await self.db.execute(
                        f"DELETE FROM {table} WHERE root IN (SELECT seq FROM web_versions WHERE session=?)",
                        (session,),
                    )
                await self.db.execute("DELETE FROM web_versions WHERE session=?", (session,))
                await self.db.execute(
                    "DELETE FROM web_auto_title WHERE seq IN (SELECT seq FROM messages WHERE session=?)",
                    (session,),
                )
                await self.db.execute("DELETE FROM messages WHERE session=?", (session,))
                await self.db.execute(
                    "DELETE FROM records WHERE kind IN "
                    "('tool_diff','artifact','help_image','chat_media','web_workspace','web_prediction_boundary','web_attachment','web_context','web_receipt',"
                    "'session_tasks','session_goals','goal_archive','task_plan_archive','turn_context') AND scope=?",
                    (session,),
                )
                await self.db.execute(
                    "DELETE FROM records WHERE (id=? AND kind IN ('session','session_model','session_persona')) "
                    "OR (kind IN ('session_epoch','context_state') AND (id=? OR id GLOB ?))",
                    (session, session, "memory:*:" + session),
                )
                await self.db.execute(
                    "INSERT INTO web_chat(id,deleted) VALUES(?,1) ON CONFLICT(id) "
                    "DO UPDATE SET title=NULL,pinned=0,deleted=1",
                    (session,),
                )
                await self.db.commit()
            except BaseException:
                await self.db.rollback()
                raise

    async def record_group(
        self,
        session: str,
        message_id: str,
        sender: str,
        name: str,
        text: str,
        triggered: bool,
        *,
        memory_profile: str = "default",
        new_only: bool = False,
    ) -> int:
        """Return the group sequence, or zero for a replay when only new rows matter."""
        session = memory_context_key(session, memory_profile)
        async with self.lock:
            try:
                cur = await self.db.execute(
                    "INSERT OR IGNORE INTO group_messages"
                    "(session,message_id,sender,name,text,triggered,created) VALUES(?,?,?,?,?,?,?)",
                    (session, message_id, sender, name, text, int(triggered), now().timestamp()),
                )
                if not cur.rowcount and new_only:
                    seq = 0
                elif not cur.rowcount:
                    async with self.db.execute(
                        "SELECT seq FROM group_messages WHERE session=? AND message_id=?",
                        (session, message_id),
                    ) as existing:
                        row = await existing.fetchone()
                    seq = row[0] if row else 0
                else:
                    seq = cur.lastrowid
                    assert seq is not None
                await self.db.execute(
                    "DELETE FROM group_messages WHERE session=? AND seq<=(SELECT seq FROM group_messages "
                    "WHERE session=? ORDER BY seq DESC LIMIT 1 OFFSET ?)",
                    (session, session, self.group_messages_kept),
                )
                await self.db.commit()
                return seq
            except BaseException:
                await self.db.rollback()
                raise

    async def group_messages_since(
        self, session: str, after_seq: int, *, limit: int | None = None,
        through_seq: int = 0, memory_profile: str = "default",
    ) -> list[dict]:
        if limit is None:
            limit = self.group_messages_kept
        return await self.query(
            "SELECT seq,message_id,sender,name,text,triggered,created FROM group_messages "
            "WHERE session=? AND seq>? AND (?=0 OR seq<=?) ORDER BY seq LIMIT ?",
            (memory_context_key(session, memory_profile), after_seq, through_seq, through_seq, limit),
        )

    async def group_sender_name(
        self, session: str, sender: str, *, memory_profile: str = "default"
    ) -> str:
        rows = await self.query(
            "SELECT name FROM group_messages WHERE session=? AND sender=? "
            "ORDER BY seq DESC LIMIT 1",
            (memory_context_key(session, memory_profile), sender),
        )
        return rows[0]["name"] if rows else ""

    async def group_messages(
        self,
        session: str,
        limit: int,
        *,
        before_seq: int = 0,
        query: str = "",
        exclude: str = "",
        memory_profile: str = "default",
    ) -> list[dict]:
        rows = await self.query(
            "SELECT seq,message_id,sender,name,text,triggered,created FROM group_messages WHERE session=? "
            "AND (?=0 OR seq<?) AND message_id!=? AND instr(lower(text),lower(?))>0 "
            "ORDER BY seq DESC LIMIT ?",
            (
                memory_context_key(session, memory_profile),
                before_seq,
                before_seq,
                exclude,
                query,
                limit,
            ),
        )
        return rows[::-1]

    async def activity(self, kind: str, detail: str, scope: str = "") -> None:
        log.debug(f"{kind} {detail}", scope)
        await self.put(
            "activity", uid(), {"kind": kind, "detail": detail, "at": now().isoformat()}, scope
        )
