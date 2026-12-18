from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from shiritaibot.agent.context import clip_tool_records, transcript
from shiritaibot.config import RuntimeLimits
from shiritaibot.core import Context, PublicError, canonical, now, record_usage_for
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import brief, describe_session, get_logger
from shiritaibot.i18n import Text, t
from shiritaibot.memory.longterm import MemoryManager
from shiritaibot.memory.recall import MemoryRecall
from shiritaibot.prompts import prompt as prompt_text
from shiritaibot.store import MEMORY_PROFILE_FILTER, owner_memory_scope

__all__ = ["MemoryManager", "MemoryRecall", "ShortTermMemory"]
log = get_logger("memory.log.source")
# A completed plain exchange this short is stored verbatim instead of summarized.
DIRECT_SUMMARY_CHARS = 250


def direct_summary(status: str, records: list[dict]) -> str | None:
    """The exchange itself as its summary, when a model call would not shorten it."""
    if status != "completed" or not records:
        return None
    lines = []
    for record in records:
        content = record.get("content")
        if (
            record["role"] not in {"user", "assistant"}
            or record.get("tool_calls")
            or not isinstance(content, str)
        ):
            return None
        if content.strip():
            lines.append(t("memory.transcript.line", speaker=record["speaker"], text=content.strip()))
    if not lines or sum(len(record["content"]) for record in records) > DIRECT_SUMMARY_CHARS:
        return None
    return "\n".join(lines)


class ShortTermMemory:
    """Model-compressed turns; proactive stage traces are kept separately for audit."""

    def __init__(self, store, llm, days: int | None = None, config=None):
        self.store, self.llm, self._days = store, llm, days
        self.config = config
        self.wake = asyncio.Event()
        self.lock = asyncio.Lock()

    @property
    def limits(self) -> RuntimeLimits:
        return self.config.value.limits if self.config else RuntimeLimits()

    @property
    def days(self) -> int:
        return self._days if self._days is not None else self.limits.short_term_days

    async def record(self, key: str, stage: str, detail: str, **fields) -> dict:
        stamp = now().isoformat()
        row = await self.store.get("proactive_trace", key) or {"steps": [], "created": stamp}
        row.update(fields, stage=stage, updated=stamp)
        row["steps"] = [*row["steps"], {"at": stamp, "stage": stage, "detail": detail[:1000]}]
        return await self.store.put("proactive_trace", key, row, "owner")

    async def enqueue(self, ctx: Context, status: str) -> None:
        if not ctx.summary_eligible:
            return
        owner_scope = owner_memory_scope(ctx.memory_profile)
        turn = await self.store.get("turn", ctx.turn) or {}
        scope = turn.get("memory_scope") or (owner_scope if ctx.mode == "agent" or ctx.collaborative else ctx.session)
        cfg = self.config.value if self.config else None
        source = ""
        if ctx.collaborative:
            stamp = datetime.fromisoformat(turn["started"]) if turn.get("started") else now()
            if cfg:
                stamp = stamp.astimezone(ZoneInfo(cfg.proactive.timezone))
            speaker = turn.get("owner_name") or ctx.user_name or ctx.actor_name or ctx.actor
            label = describe_session(ctx.session, self.store)
            source = f"[{stamp:%H:%M} · {' '.join(label.split())[:100]} · {' '.join(speaker.split())[:32]}]"
        await self.store.insert(
            "memory_summary",
            ctx.turn,
            {
                "session": ctx.session,
                "turn_status": status,
                "status": "pending",
                "memory_scope": scope,
                "memory_profile": ctx.memory_profile,
                "source": source,
                "loop": "proactive" if ctx.background else "main",
                "assistant_name": turn.get(
                    "assistant_name", cfg.assistant_name if cfg else "ShiritaiBot"
                ),
                "owner_name": turn.get("owner_name", cfg.owner_name if cfg else t("memory.transcript.owner"))
                if scope == owner_scope
                else t("memory.transcript.user"),
            },
        )
        self.wake.set()

    async def recover(self) -> None:
        """Recover turns interrupted between their final state and summary submission."""
        rows = await self.store.query(
            "SELECT data FROM records WHERE kind='turn' "
            "AND json_extract(data,'$.memory_scope') IS NOT NULL "
            "AND COALESCE(json_extract(data,'$.summary_eligible'),1)=1 "
            "AND COALESCE(json_extract(data,'$.summary_enqueued'),0)=0"
        )
        for item in rows:
            row = json.loads(item["data"])
            profile = row.get("memory_profile", "default")
            private = row["memory_scope"] == owner_memory_scope(profile)
            if "summary_eligible" not in row:
                # Older turns recorded Agent ownership in the memory scope. Owner
                # Chat turns used the session scope, just like guest Chat turns.
                session = row["scope"]
                if session.startswith("group:") or not (
                    private
                    or row["loop"] == "proactive"
                    or (
                        row["memory_scope"] == session
                        and self.config
                        and self.config.value.personal_memory_session(session)
                    )
                ):
                    continue
            await self.enqueue(
                Context(
                    row["scope"],
                    row["actor"],
                    "agent" if private else "chat",
                    owner=True,
                    background=row["loop"] == "proactive",
                    turn=row["id"],
                    memory_profile=profile,
                    collaborative=bool(row.get("collaborative")),
                ),
                row["status"],
            )
            row["summary_enqueued"] = True
            await self.store.put("turn", row["id"], row, row["scope"])

    async def compress(self, row: dict) -> None:
        messages = await self.store.query(
            f"SELECT data FROM messages WHERE session=? AND turn=? AND {MEMORY_PROFILE_FILTER} ORDER BY seq",
            (row["session"], row["id"], row.get("memory_profile", "default")),
        )
        # Provider-specific opaque reasoning is not part of an episode summary.
        assistant_name = row.get("assistant_name", "ShiritaiBot")
        owner_name = row.get("owner_name", t("memory.transcript.owner"))
        records = transcript([json.loads(m["data"]) for m in messages], assistant_name, owner_name)
        background = row["session"].startswith("background:proactive:")
        summary = None if background else direct_summary(row["turn_status"], records)
        if summary is not None:
            await self.save(row, summary, assistant_name)
            return
        # Long tool output would otherwise split one turn into several summary calls.
        cfg = self.config.value.with_session_routes(row["session"]) if self.config else None
        clip_tool_records(records, cfg.context.compression_tool_chars if cfg else 4000)
        material_data = {"status": row["turn_status"], "messages": records}
        if background:
            event = await self.store.get(
                "event", row["session"].removeprefix("background:proactive:")
            )
            if event:
                material_data["outcome"] = {
                    key: event.get(key)
                    for key in ("decision", "result", "notification_queued", "loop_failed")
                }
        material = canonical(material_data)
        system = (
            prompt_text("MEMORY_COMPRESS", assistant_name=assistant_name, owner_name=owner_name)
        )

        async def summarize(content: str) -> str:
            async with asyncio.timeout(60):
                with record_usage_for(row["session"]):
                    reply = await self.llm.complete(
                        "light", system, [{"role": "user", "content": content}], [], settings=cfg
                    )
            if not reply.text.strip() or reply.calls:
                raise PublicError("memory.summaryInvalid")
            return reply.text.strip()[:4000]

        # Bound every request, including merges; a long turn gets multiple model calls.
        while len(material) > 16000:
            summaries = [
                await summarize(material[offset : offset + 16000])
                for offset in range(0, len(material), 16000)
            ]
            material = "\n".join(summaries)
        await self.save(row, await summarize(material), assistant_name)

    async def save(self, row: dict, summary: str, assistant_name: str) -> None:
        await self.store.put(
            "short_term",
            row["id"],
            {
                "summary": f"{row['source']} {summary}" if row.get("source") else summary,
                "source": row.get("source", ""),
                "session": row["session"],
                "loop": row["loop"],
                "turn_status": row["turn_status"],
                "created": now().isoformat(),
                "assistant_name": assistant_name,
            },
            row["memory_scope"],
        )
        await self.store.delete("memory_summary", row["id"])
        log.debug(Text("memory.log.summarized", brief=brief(summary, 100)), describe_session(row["session"], self.store))

    async def tick(self) -> None:
        async with self.lock:
            for row in await self.store.with_status("memory_summary", ("pending",)):
                if row.get("retry_at", 0) > now().timestamp():
                    continue
                try:
                    await self.compress(row)
                except Exception as exc:
                    log.warning(
                        Text("memory.log.summaryFailed", name=describe_error(exc)),
                        describe_session(row["session"], self.store),
                    )
                    row.update(retry_at=now().timestamp() + 60, error=describe_error(exc))
                    await self.store.put("memory_summary", row["id"], row)
            await self.store.execute(
                "DELETE FROM records WHERE kind='short_term' AND updated<?",
                (now().timestamp() - self.days * 86400,),
            )

    async def run(self) -> None:
        while True:
            self.wake.clear()
            try:
                await self.tick()
            except Exception as exc:
                log.error(Text("memory.log.loopError", name=describe_error(exc)), exc=exc)
                await self.store.activity("memory.summary_failed", describe_error(exc))
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=10)
            except TimeoutError:
                pass

    async def recent(
        self, query: str = "", limit: int = 20, *, memory_profile: str = "default"
    ) -> list[dict]:
        rows = await self.store.list(
            "short_term", scope=owner_memory_scope(memory_profile), limit=self.limits.short_term_candidates
        )
        cutoff = (now() - timedelta(days=self.days)).isoformat()
        rows = [r for r in rows if r.get("summary") and r["created"] >= cutoff]
        if rows:
            hidden = await self.store.query(
                "SELECT DISTINCT turn FROM web_hidden WHERE turn IN (SELECT value FROM json_each(?))",
                (canonical([row["id"] for row in rows]),),
            )
            excluded = {row["turn"] for row in hidden}
            rows = [row for row in rows if row["id"] not in excluded]
        if memory_profile.startswith("team:") and self.config:
            from shiritaibot.memory.history import team_history_sessions

            sessions = await team_history_sessions(self.store, self.config.value, memory_profile)
            rows = [row for row in rows if row["session"] in sessions or (
                row["session"].startswith("background:proactive:")
                and self.config.value.collaboration.paradigm == "resurrection"
            )]
        terms = query.lower().split()
        if terms:
            texts = [(r, canonical(r).lower()) for r in rows]
            matched = [r for r, text in texts if all(t in text for t in terms)]
            if not matched and len(terms) > 1:
                # Fall back to any-term matches, ranked by how many terms hit, newest first.
                hits = [(r, sum(t in text for t in terms)) for r, text in texts]
                hits = [(r, n) for r, n in hits if n]
                hits.sort(key=lambda item: (item[1], item[0]["created"]), reverse=True)
                matched = [r for r, _ in hits]
            rows = matched
        return rows[:limit]
