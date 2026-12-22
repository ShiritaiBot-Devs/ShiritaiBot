"""Web chat versions. Message sequences and turn IDs never change on a switch."""

from __future__ import annotations

import json

from shiritaibot.core import Context, PublicError, canonical, now
from shiritaibot.core.text import IMAGE_REF
from shiritaibot.store import FINISH_WEB_RECEIPTS, MEMORY_PROFILE_FILTER, Store, memory_context_key


def plain_text(text: str) -> bool:
    return (
        bool(text.strip()) and not text.lstrip().startswith("/")
        and ".shiritaibot-uploads/" not in text and not IMAGE_REF.search(text)
    )


def editable(message: dict) -> bool:
    text = message.get("_original_content", message.get("content"))
    return (
        message.get("role") == "user" and isinstance(text, str) and plain_text(text)
        and not any(message.get(key) for key in (
            "_command", "_media", "_attachments", "_quote", "_reply", "_reply_to",
            "_reference", "_reply_anchor", "_quoted", "_group_context", "_goal_continuation", "_proactive_ids",
        ))
        and len(message.get("_client_ids") or []) <= 1
    )


# Steering inputs inside a tool exchange are not independent turn boundaries.
TURN_START = """NOT EXISTS (SELECT 1 FROM active_messages p WHERE p.session=m.session
                           AND p.turn=m.turn AND p.seq<m.seq)"""


async def can_edit(db, session: str, profile: str, seq: int) -> bool:
    if not session.startswith("web:"):
        return False
    rows = await db.execute_fetchall(
        f"""SELECT data FROM active_messages m WHERE session=? AND seq=? AND {MEMORY_PROFILE_FILTER}
        AND seq>COALESCE((SELECT json_extract(data,'$.seq') FROM records
                          WHERE kind='session_epoch' AND id=?),0)
        AND {TURN_START}""",
        (session, seq, profile, memory_context_key(session, profile)),
    )
    return bool(rows and editable(json.loads(rows[0]["data"])))


async def park(db, session: str, profile: str, seq: int) -> None:
    await db.execute(
        f"""INSERT INTO web_hidden SELECT seq,?,turn FROM active_messages
        WHERE session=? AND seq>=? AND {MEMORY_PROFILE_FILTER}""",
        (seq, session, seq, profile),
    )
    await db.execute(
        """INSERT INTO web_branch_state SELECT ?,kind,id,scope,data,created,updated FROM records WHERE
        (id=? AND kind IN ('context_state','dialogue_window','context_injected','session_tasks','group_context_cursor'))
        OR (id=? AND kind IN ('web_context','session_goals'))""",
        (seq, memory_context_key(session, profile), session),
    )
    await db.execute(
        "DELETE FROM records WHERE (kind,id) IN (SELECT kind,id FROM web_branch_state WHERE root=?)",
        (seq,),
    )


def changed(store: Store, session: str) -> None:
    store.bus.emit({"kind": "chat_history", "session": session})
    store.bus.emit({"kind": "web_chat_title", "session": session})
    store.bus.emit({"kind": "task_plan", "session": session})
    store.bus.emit({"kind": "web_context", "id": session})


async def fork(store: Store, ctx: Context, text: str) -> int:
    """Publish the edited input atomically with the fork, before any context reads.

    The actor enriches this row in place once it has built the model input. Even
    a cancellation or crash during preparation leaves a selectable version.
    """
    seq, session, profile = ctx.web_edit_seq, ctx.session, ctx.memory_profile
    stamp = now().timestamp()
    user = {
        "role": "user", "content": text, "_original_content": text, "_turn_input": True,
        "_client_ids": list(ctx.web_message_ids), "_memory_profile": profile,
    }
    async with store.transaction() as db:
        if not await can_edit(db, session, profile, seq):
            raise PublicError("web.branchUnavailable")
        await db.execute("INSERT OR IGNORE INTO web_versions VALUES(?,?,?)", (seq, seq, session))
        await park(db, session, profile, seq)
        cur = await db.execute(
            "INSERT INTO messages(session,turn,data,created) VALUES(?,?,?,?)",
            (session, ctx.turn, canonical(user), stamp),
        )
        root = cur.lastrowid
        assert root is not None
        await db.execute(
            "INSERT INTO web_versions SELECT ?,family,session FROM web_versions WHERE seq=?", (root, seq)
        )
        await db.execute(
            FINISH_WEB_RECEIPTS + "AND id=?", ("archived", stamp, session, f"{session}/{ctx.web_message_ids[0]}")
        )
    changed(store, session)
    return root


async def complete_input(store: Store, ctx: Context, seq: int, user: dict) -> None:
    await store.execute(
        "UPDATE messages SET data=? WHERE seq=? AND turn=?",
        (canonical({**user, "_memory_profile": ctx.memory_profile}), seq, ctx.turn),
    )


async def select_version(store: Store, session: str, profile: str, seq: int, target: int) -> bool:
    async with store.transaction() as db:
        if not await can_edit(db, session, profile, seq):
            return False
        sibling = await db.execute_fetchall(
            """SELECT 1 FROM web_versions a JOIN web_versions b USING(session,family)
            JOIN web_hidden h ON h.root=b.seq AND h.seq=b.seq WHERE a.seq=? AND b.seq=?""",
            (seq, target),
        )
        if not sibling:
            return False
        await park(db, session, profile, seq)
        await db.execute("DELETE FROM web_hidden WHERE root=?", (target,))
        await db.execute(
            "INSERT INTO records SELECT kind,id,scope,data,created,updated FROM web_branch_state WHERE root=?",
            (target,),
        )
        await db.execute("DELETE FROM web_branch_state WHERE root=?", (target,))
    changed(store, session)
    return True


async def annotate(store: Store, session: str, messages: list[dict], busy: bool) -> None:
    users = {m["_seq"]: m for m in messages if editable(m)}
    if not users:
        return
    rows = await store.query(
        f"""SELECT m.seq,v.family FROM active_messages m LEFT JOIN web_versions v ON v.seq=m.seq
        WHERE m.session=? AND m.seq IN (SELECT value FROM json_each(?))
        AND {TURN_START}""",
        (session, canonical(list(users))),
    )
    versions: dict[int, list[int]] = {}
    if any(row["family"] for row in rows):
        for row in await store.query(
            "SELECT seq,family FROM web_versions WHERE session=? ORDER BY seq", (session,)
        ):
            versions.setdefault(row["family"], []).append(row["seq"])
    for row in rows:
        message = users[row["seq"]]
        message["_editable"] = not busy
        if siblings := versions.get(row["family"]):
            message["_versions"] = siblings
