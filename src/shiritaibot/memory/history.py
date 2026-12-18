"""Keyword search over the raw chat archive, like searching a QQ chat's history.

Long-term memory keeps what extraction picked out; this finds what was actually said,
including turns that context compression, trimming or /new has taken out of the window.
"""

from __future__ import annotations

import asyncio
import json
from zoneinfo import ZoneInfo

from shiritaibot.core import Context, now
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import get_logger
from shiritaibot.i18n import Text
from shiritaibot.memory.longterm import keywords, tokenize_sync
from shiritaibot.memory.times import minute
from shiritaibot.prompts import prompt as prompt_text
from shiritaibot.store import context_window, owner_memory_scope

log = get_logger("memory.history.log.source")
BATCH = 500
CANDIDATES = 200
MAX_WORDS = 16
# A turn-time catch-up indexes at most this many messages; the rest go to the background.
TURN_SYNC = 200
HINT_HITS = 3
HINT_CHARS = 80


def message_text(message: dict) -> str:
    """What someone said in a message: no <context> block, tool data or commands."""
    if message.get("role") not in ("user", "assistant") or message.get("_command"):
        return ""
    if message.get("_goal_continuation"):
        return ""
    content = message.get("_original_content", message.get("content"))
    if isinstance(content, list):
        content = " ".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    if not isinstance(content, str):
        return ""
    return content.split("\n<context ")[0].strip()


def snippet(text: str, words: list[str], width: int) -> str:
    """A one-line excerpt of ``text`` around the first keyword it contains."""
    text = " ".join(text.split())
    if len(text) <= width:
        return text
    folded = text.casefold()
    found = [index for word in words if (index := folded.find(word)) >= 0]
    start = max(0, min(found, default=0) - width // 3)
    start = min(start, len(text) - width)
    end = start + width
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


async def query_words(text: str) -> list[str]:
    return keywords(await asyncio.to_thread(tokenize_sync, text))[:MAX_WORDS]


async def team_history_sessions(store, settings, profile: str) -> set[str]:
    """A turn must have been shared when written and its source must still belong."""
    if settings is None or profile != settings.team_memory:
        return set()
    rows = await store.query(
        "SELECT DISTINCT t.scope AS session,s.channel_ref,s.deleted,s.user_id,u.tier,i.user_id AS bound_user,"
        "json_extract(p.data,'$.collaboration') AS boundary "
        "FROM (SELECT DISTINCT scope FROM records WHERE kind='turn' "
        "AND json_extract(data,'$.memory_scope')=? AND json_extract(data,'$.loop')='main') t "
        "LEFT JOIN chat_sessions s ON t.scope=s.id "
        "LEFT JOIN users u ON u.id=s.user_id "
        "LEFT JOIN user_identities i ON i.channel_ref=s.channel_ref "
        "LEFT JOIN dm_policy_overrides p ON p.session=t.scope",
        (owner_memory_scope(profile),),
    )
    allowed = set()
    for row in rows:
        session = row["session"]
        channel = row["channel_ref"] or session
        if row["deleted"] or row["bound_user"] != row["user_id"]:
            continue
        if not session.startswith(("web:", "group:", "private:", "sess:")):
            continue
        if session.startswith("group:"):
            group_id = session.rpartition(":")[2].rpartition("/")[2]
            if not any(
                adapter.enabled and adapter.session(group_id, group=True) == session
                and settings.access.group_allowed(adapter, group_id)
                for adapter in settings.adapters
            ):
                continue
        ctx = Context(
            session, "", group=session.startswith("group:"), channel_ref=channel,
            owner=row["user_id"] == "owner" or settings.is_owner_session(channel),
            user_id=row["user_id"] or "", user_tier=row["tier"] or "",
            collaboration_override=row["boundary"] or "inherit",
        )
        if settings.collaborative(ctx):
            allowed.add(session)
    return allowed


class HistoryIndex:
    """An FTS5 index of the messages table, filled incrementally from a seq cursor."""

    def __init__(self, store):
        self.store = store
        self.lock = asyncio.Lock()
        self.background: asyncio.Task | None = None

    async def cursor(self) -> int:
        row = await self.store.get("history_index", "cursor")
        return row["seq"] if row else 0

    async def sync(self, limit: int | None = None) -> bool:
        """Index messages archived since the last run. True once fully caught up."""
        async with self.lock:
            done = 0
            while limit is None or done < limit:
                start = await self.cursor()
                rows = await self.store.query(
                    "SELECT seq,data FROM messages WHERE seq>? ORDER BY seq LIMIT ?",
                    (start, BATCH),
                )
                if not rows:
                    return True
                texts = [(row["seq"], message_text(json.loads(row["data"]))) for row in rows]
                entries = await asyncio.to_thread(
                    lambda: [(seq, " ".join(tokenize_sync(text))) for seq, text in texts if text]
                )
                stamp = now().timestamp()
                last = rows[-1]["seq"]
                async with self.store.lock:
                    db = self.store.db
                    try:
                        # Delete first: re-running a batch after a crash must not duplicate rows.
                        await db.executemany(
                            "DELETE FROM message_fts WHERE rowid=?", [(seq,) for seq, _ in entries]
                        )
                        await db.executemany(
                            "INSERT INTO message_fts(rowid,tokens) VALUES(?,?)", entries
                        )
                        await db.execute(
                            "INSERT INTO records VALUES('history_index','cursor','',?,?,?) "
                            "ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data,updated=excluded.updated",
                            (json.dumps({"id": "cursor", "scope": "", "seq": last}), stamp, stamp),
                        )
                        await db.commit()
                    except BaseException:
                        await db.rollback()
                        raise
                done += len(rows)
                if len(rows) < BATCH:
                    return True
            return False

    async def run(self) -> None:
        """Backfill the archive once at startup; later messages are indexed on demand."""
        try:
            await self.sync()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # Search falls back to the part already indexed.
            log.warning(Text("memory.history.log.indexFailed", name=describe_error(exc)))

    async def catch_up(self) -> None:
        """Bounded sync for a turn; a long backlog continues in the background."""
        if self.lock.locked():
            return
        if not await self.sync(TURN_SYNC) and (self.background is None or self.background.done()):
            self.background = asyncio.create_task(self.run())

    async def window_start(self, session: str, memory_profile: str, *, dialogue_only: bool = False) -> int:
        """Messages of ``session`` after this seq are still in the model's context."""
        _, _, cutoff = await context_window(self.store, session, memory_profile, dialogue_only=dialogue_only)
        return cutoff

    async def search(
        self,
        session: str,
        memory_profile: str,
        words: list[str],
        *,
        need: int = 1,
        limit: int = 5,
        before_seq: int = 0,
        phrase: str = "",
        hidden_only: bool = False,
        cutoff: int | None = None,
        newest_first: bool = False,
        user_id: str = "",
        settings=None,
    ) -> list[dict]:
        """Owner messages matching at least ``need`` of ``words``.

        Searches the current session and the owner's other private and WebUI chats that
        use the same memory profile; ``hidden_only`` skips what the context window still
        shows. Best keyword coverage first, then newest, unless ``newest_first``.
        """
        if limit <= 0 or (not words and not phrase):
            return []
        if not hidden_only:
            cutoff = 1 << 62
        elif cutoff is None:
            cutoff = await self.window_start(session, memory_profile)
        scope = (
            "COALESCE(json_extract(m.data,'$._memory_profile'),'default')=? "
            "AND NOT (m.session=? AND m.seq>?) "
        )
        args = (memory_profile, session, cutoff)
        if memory_profile.startswith("team:"):
            sessions = await team_history_sessions(self.store, settings, memory_profile)
            scope += (
                "AND m.session IN (SELECT value FROM json_each(?)) "
                "AND EXISTS (SELECT 1 FROM records t WHERE t.kind='turn' AND t.id=m.turn "
                "AND t.scope=m.session AND json_extract(t.data,'$.memory_scope')=?)"
            )
            args += (json.dumps(sorted(sessions)), owner_memory_scope(memory_profile))
        elif user_id:
            scope += "AND EXISTS (SELECT 1 FROM chat_sessions s WHERE s.id=m.session AND s.user_id=? AND s.deleted=0)"
            args += (user_id,)
        else:
            scope += (
                "AND (m.session=? OR ((m.session GLOB 'private:*' OR m.session GLOB 'web:*' OR m.session GLOB 'sess:*') "
                "AND EXISTS (SELECT 1 FROM records t WHERE t.kind='turn' AND t.id=m.turn "
                "AND json_extract(t.data,'$.memory_scope')=?)))"
            )
            args += (session, owner_memory_scope(memory_profile))
        hits = []
        if words:
            match = " OR ".join('"' + word.replace('"', '""') + '"' for word in words)
            order = "message_fts.rowid DESC" if newest_first else "bm25(message_fts)"
            cursor = before_seq
            batch_size = min(limit, CANDIDATES) if newest_first else CANDIDATES
            while True:
                before = "AND message_fts.rowid < ?" if cursor else ""
                bounds = (cursor,) if cursor else ()
                rows = await self.store.query(
                    "SELECT m.seq,m.session,m.data,m.created,message_fts.tokens AS tokens "
                    "FROM message_fts JOIN active_messages m ON m.seq=message_fts.rowid "
                    f"WHERE message_fts MATCH ? AND {scope} {before} "
                    f"ORDER BY {order} LIMIT ?",
                    (match, *args, *bounds, batch_size),
                )
                for row in rows:
                    present = set(row["tokens"].casefold().split())
                    matched = sum(word in present for word in words)
                    if matched >= need:
                        hits.append((matched, row))
                if not newest_first or len(hits) >= limit or len(rows) < batch_size:
                    break
                # FTS can match fewer distinct keywords than requested. Keep looking
                # behind this batch rather than dropping older qualifying matches.
                cursor = rows[-1]["seq"]
                batch_size = CANDIDATES
        if not hits and phrase:
            # Tokenization can split a name differently over time; fall back to a substring.
            rows = await self.store.query(
                "SELECT m.seq,m.session,m.data,m.created FROM active_messages m "
                "WHERE json_extract(m.data,'$.role') IN ('user','assistant') "
                "AND COALESCE(json_extract(m.data,'$._command'),0)=0 "
                "AND instr(lower(COALESCE(json_extract(m.data,'$._original_content'),"
                f"json_extract(m.data,'$.content'),'')),lower(?))>0 AND {scope} "
                "AND (?=0 OR m.seq<?) "
                "ORDER BY m.seq DESC LIMIT ?",
                (phrase, *args, before_seq, before_seq, limit),
            )
            hits = [(1, row) for row in rows]
        if not newest_first:
            hits.sort(key=lambda hit: (-hit[0], -hit[1]["seq"]))
        result = []
        for matched, row in hits:
            message = json.loads(row["data"])
            text = message_text(message)
            if not text:
                continue
            result.append(
                {
                    "seq": row["seq"],
                    "session": row["session"],
                    "created": row["created"],
                    "role": message["role"],
                    "speaker": message.get("_speaker", ""),
                    "text": text,
                    "matched": matched,
                }
            )
            if len(result) >= limit:
                break
        return result

    async def hint(
        self,
        session: str,
        memory_profile: str,
        text: str,
        *,
        recall: float | None,
        judge=None,
        zone: ZoneInfo,
        names: dict[str, str],
        shown: set[int],
        cutoff: int | None = None,
        verdicts: list[float | None] | None = None,
        user_id: str = "",
        settings=None,
    ) -> tuple[str, list[int]]:
        """Excerpts of earlier chats this message seems to refer to, for the <context> block.

        Costs no model call of its own: it opens only when the router already judged that
        the message relies on the past (or, without that verdict, when two or more
        keywords match one old message and a decision model, if any, agrees).
        """
        from shiritaibot.memory.judge import RECALL

        if recall is not None and recall < RECALL:
            return "", []
        words = await query_words(text)
        need = min(2, len(words)) if recall is not None else 2
        if not words or len(words) < need:
            return "", []
        await self.catch_up()
        hits = [
            hit
            for hit in await self.search(
                session,
                memory_profile,
                words,
                need=need,
                limit=HINT_HITS + len(shown),
                hidden_only=True,
                cutoff=cutoff,
                user_id=user_id,
                settings=settings,
            )
            if hit["seq"] not in shown
        ][:HINT_HITS]
        if not hits:
            return "", []
        if recall is None and judge is not None and judge.available():
            if verdicts:
                recall = verdicts[0]
            else:
                recall = await judge.recall(text)
                if verdicts is not None:
                    verdicts.append(recall)
            if recall is not None and recall < RECALL:
                return "", []
        lines = [
            prompt_text(
                "HISTORY_HINT_LINE",
                seq=hit["seq"],
                time=minute(hit["created"], zone),
                speaker=hit["speaker"] or names.get(hit["role"], hit["role"]),
                text=snippet(hit["text"], words, HINT_CHARS),
            )
            for hit in sorted(hits, key=lambda hit: hit["seq"])
        ]
        block = "\n".join(["<history>", prompt_text("HISTORY_HINT_HEAD"), *lines, "</history>"])
        return block, [hit["seq"] for hit in hits]
