"""Per-turn memory injection (docs/MEMORY.md §4)."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

from shiritaibot.core import Context, fingerprint, now
from shiritaibot.core.logs import describe_session, get_logger
from shiritaibot.i18n import Text, join_list
from shiritaibot.memory.judge import INSTRUCTS, RECALL, RECALL_SKIP, RELEVANT
from shiritaibot.memory.longterm import (
    MemoryManager,
    is_live,
    keywords,
    ref,
)
from shiritaibot.memory.times import minute
from shiritaibot.prompts import prompt as prompt_text
from shiritaibot.store import visible_turns

log = get_logger("memory.recall.log.source")
RRF_K = 60
EVENT_HALF_LIFE = 90 * 86400
# Below these, keyword and vector hits alone do not justify injecting anything.
VECTOR_GATE, VECTOR_KEEP = 0.55, 0.4
VECTOR_STRONG = 0.72
CHAT_VECTOR_GATE = 0.68
ASK_AGAIN = 7 * 86400
RERANK = 20
# Internal section IDs, in the order memories are shown.
SECTIONS = ("person", "thing", "fact", "event", "pending")


@dataclass
class MemoryDelivery:
    """Changes to persist once the final injection is selected."""
    items: dict[str, str] = field(default_factory=dict)
    asked: dict[int, float] = field(default_factory=dict)
    candidates: tuple[dict[str, float], set[str], dict[str, dict]] | None = None
    judgments: dict[str, tuple[float, float] | None] = field(default_factory=dict)


class MemoryRecall:
    def __init__(self, memory: MemoryManager):
        self.memory = memory

    async def candidates(
        self, text: str, hint: float | None = None, *, chat_mode: bool = False
    ) -> tuple[dict[str, float], set[str]]:
        """Fused scores, and refs that came from direct entity links (always kept).

        `hint` is the decision model's P(the message relies on the past / new topic needing memory),
        when the router already asked it; otherwise it is asked here if a decision model serves memory.
        """
        memory = self.memory
        if hint is None and memory.judge.available():
            hint = await memory.judge.recall(text)

        # Decision-model gate first: skip retrieval when the judge says no memory is needed.
        if hint is not None:
            if chat_mode and hint < RECALL:
                return {}, set()
            if not chat_mode and hint < RECALL_SKIP:
                return {}, set()

        scores: dict[str, float] = {}

        def add(refs: list[str]) -> None:
            for rank, key in enumerate(refs):
                scores[key] = scores.get(key, 0) + 1 / (RRF_K + rank)

        linked = memory.link(text)
        pinned = {ref("e", e) for e in linked}
        link_route = [ref("e", e) for e in linked]
        for entity in linked:
            link_route += await memory.card_facts(entity)
        link_route += await memory.entity_events(linked)
        add(link_route)
        words = keywords(await memory.tokens(text))
        hits = await memory.bm25(words)
        # One keyword is enough for a one-word question; otherwise ask for two.
        need = min(2, len(words))
        strong = [key for key, matched in hits if matched >= need]
        vectors = [(k, s) for k, s in await memory.vectors.search(text) if s >= VECTOR_KEEP]

        if hint is not None and hint < RECALL:
            # Uncertain band in Work mode (RECALL_SKIP <= hint < RECALL): require a strong signal.
            if not linked and not any(s >= VECTOR_STRONG for _, s in vectors):
                return {}, set()
        elif hint is None:
            # No decision model configured: apply stricter gating in Chat mode to avoid per-turn bloat.
            if chat_mode:
                if not linked and not any(s >= CHAT_VECTOR_GATE for _, s in vectors):
                    return {}, set()
            elif not linked and not strong and not any(s >= VECTOR_GATE for _, s in vectors):
                return {}, set()

        add([key for key, matched in hits if matched >= 1][:10])
        add([key for key, _ in vectors][:10])
        if not scores and hint is not None and hint >= RECALL:
            # Only the decision model saw a reference to the past: offer recent events and
            # let its rerank keep the relevant ones.
            rows = await memory.rows(
                "SELECT id FROM mem_event WHERE status='active' "
                "ORDER BY COALESCE(occurred_at,created) DESC LIMIT 10"
            )
            add([ref("v", row["id"]) for row in rows])
        return scores, pinned

    async def render(
        self,
        ctx: Context,
        text: str,
        budget: int,
        hint: float | None = None,
        *,
        shared: bool = False,
        chat_mode: bool = False,
        cutoff: int | None = None,
        delivery: MemoryDelivery | None = None,
    ) -> str:
        """The <memory> block for this turn, or an empty string."""
        if budget <= 0:
            return ""
        memory = self.memory
        if delivery is not None:
            delivery.items.clear()
            delivery.asked.clear()
        if delivery is None or delivery.candidates is None:
            scores, pinned = await self.candidates(text, hint, chat_mode=chat_mode)
            items = await memory.load(list(scores)) if scores else {}
            if delivery is not None:
                delivery.candidates = scores.copy(), pinned, items
        else:
            previous, pinned, items = delivery.candidates
            scores = previous.copy()
        if not scores:
            return ""
        shown = await self.shown(ctx, cutoff=cutoff)
        digests: dict[str, str] = {}
        for key in list(scores):
            item = items.get(key)
            if item is None or not is_live(item):
                del scores[key]
                continue
            digest = fingerprint(memory.plain(item))
            if shown.get(key) == digest:
                del scores[key]
                continue
            digests[key] = digest
        if not scores:
            return ""
        await self.rerank(
            text, scores, pinned, items=items,
            judgments=delivery.judgments if delivery is not None else None,
        )
        if not scores:
            return ""
        stamp = now().timestamp()
        for key in scores:
            item = items[key]
            if item["type"] == "event":
                age = max(0.0, stamp - (item["occurred_at"] or item["created"]))
                scores[key] *= 0.5 + 0.5 * math.pow(2, -age / EVENT_HALF_LIFE)
        order = sorted(scores, key=lambda k: (k not in pinned, -scores[k]))
        corrections = {
            key: [old for old in olds if old in shown]
            for key, olds in (await self.corrections(order)).items()
        }
        # slot -> (section, entity or None, facts); a card gathers its entity's facts.
        slots: dict[str, tuple[str, dict | None, list[dict]]] = {}
        lines: dict[str, str] = {}
        delivered: dict[str, str] = {}
        conflicts: set[str] = set()
        used = 0
        for key in order:
            item = items[key]
            digest = digests[key]
            entity = item if item["type"] == "entity" else item.get("entity")
            if entity is not None:
                slot = entity["ref"]
                section = (
                    "person"
                    if entity["role"] == "owner"
                    else entity["kind"] if entity["kind"] in ("person", "thing") else "thing"
                )
                facts = slots.get(slot, ("", None, []))[2]
                if item["type"] == "fact":
                    facts = [*facts, item]
                line = memory.line(entity, facts)
            else:
                slot, facts = key, []
                section = "fact" if item["type"] == "fact" else "event"
                line = memory.line(item)
            fixed = corrections.get(key, [])
            if fixed:
                line = prompt_text("MEMORY_CORRECTION", ids=join_list(fixed)) + line
            size = len(line) - len(lines.get(slot, ""))
            if used + size > budget:
                continue
            used += size
            lines[slot] = line
            slots[slot] = (section, entity, facts)
            delivered[key] = digest
            if entity is not None:
                delivered[entity["ref"]] = fingerprint(memory.plain(entity))
            if item["type"] == "fact" and item["status"] == "conflicted":
                conflicts.add(key)
            if entity is not None and entity["status"] == "candidate":
                conflicts.add(entity["ref"])  # A new name may be someone already known.
        if not lines:
            return ""
        defer = delivery is not None
        if delivery is None:
            delivery = MemoryDelivery()
        asks = {} if shared else await self.conflict_lines(conflicts, delivery)
        body = [
            lines[slot] for section in SECTIONS[:-1] for slot in lines if slots[slot][0] == section
        ] + list(asks.values())
        delivery.items.update(delivered)
        if not defer:
            await self.record_delivery(ctx, delivery)
        log.debug(Text("memory.recall.log.injected", count=len(body)), describe_session(ctx.session, self.memory.history_store))
        return "\n".join(
            [
                f'<memory retrieved_at="{minute(stamp, memory.zone)}">',
                prompt_text("MEMORY_HEADER_IDS"),
                *body,
                "</memory>",
            ]
        )

    async def rerank(
        self,
        text: str,
        scores: dict[str, float],
        pinned: set[str],
        *,
        items: dict[str, dict] | None = None,
        judgments: dict[str, tuple[float, float] | None] | None = None,
    ) -> None:
        """Blend in the decision model's relevance; drop off-topic or instructive items."""
        judge = self.memory.judge
        if not judge.available():
            return
        top = sorted(scores, key=lambda k: -scores[k])[:RERANK]
        loaded = items if items is not None else await self.memory.load(top)
        refs = [key for key in top if key in loaded]
        if not refs or (len(refs) == 1 and refs[0] in pinned):
            return
        if judgments is None:
            judgments = {}
        missing = [key for key in refs if key not in judgments]
        if missing:
            answers = await judge.rerank(text, [self.memory.plain(loaded[k]) for k in missing])
            judgments.update(dict.fromkeys(missing))
            if answers is not None:
                judgments.update(zip(missing, answers))
        refs = [key for key in refs if judgments[key] is not None]
        if not refs:
            return
        best = max(scores[k] for k in refs)
        for key in refs:
            relevant, instructs = judgments[key]
            if key not in pinned and (relevant < RELEVANT or instructs > INSTRUCTS):
                del scores[key]
            else:
                scores[key] = 0.5 * scores[key] / best + 0.5 * relevant
        for key in set(scores) - set(refs):
            scores[key] = 0.5 * scores[key] / best  # Not reranked: below every reranked item.

    async def corrections(self, refs: list[str]) -> dict[str, list[str]]:
        """Items that replaced something, so the model drops what it saw earlier."""
        result: dict[str, list[str]] = {}
        for prefix, table in (("f", "mem_fact"), ("v", "mem_event")):
            keys = [int(k[1:]) for k in refs if k[0] == prefix]
            if not keys:
                continue
            marks = ",".join("?" * len(keys))
            rows = await self.memory.rows(
                f"SELECT id,superseded_by FROM {table} WHERE superseded_by IN ({marks}) "
                "AND updated>?",
                (*keys, now().timestamp() - 30 * 86400),
            )
            for row in rows:
                result.setdefault(ref(prefix, row["superseded_by"]), []).append(
                    ref(prefix, row["id"])
                )
        return result

    async def conflict_lines(self, wanted: set[str], delivery: MemoryDelivery) -> dict[str, str]:
        """Open conflicts touching shown conflicted facts or new entities."""
        if not wanted:
            return {}
        rows = await self.memory.rows("SELECT * FROM mem_conflict WHERE status='open'")
        stamp = now().timestamp()
        result = {}
        for row in rows:
            items = set(json.loads(row["items"]))
            if not items & wanted:
                continue
            key = ref("c", row["id"])
            if row["asked_at"] and stamp - row["asked_at"] < ASK_AGAIN:
                result[key] = prompt_text("MEMORY_PENDING_ASKED", key=key, note=row['note'])
                continue
            result[key] = (
                prompt_text("MEMORY_PENDING_ASK", key=key, note=row['note'])
            )
            delivery.asked[row["id"]] = stamp
        return result

    async def record_delivery(self, ctx: Context, delivery: MemoryDelivery) -> None:
        await self.remember(ctx, delivery.items)
        for conflict_id, stamp in delivery.asked.items():
            await self.memory.store.execute(
                "UPDATE mem_conflict SET asked_at=? WHERE id=?", (stamp, conflict_id)
            )

    async def shown(self, ctx: Context, *, cutoff: int | None = None) -> dict[str, str]:
        """Items injected earlier in this session that are still in the model's context."""
        record = await self.memory.store.get("memory_injected", ctx.session)
        if not record:
            return {}
        visible = await visible_turns(
            self.memory.history_store, ctx.session, ctx.memory_profile,
            (item["turn"] for item in record["items"].values()), cutoff=cutoff,
        )
        return {
            key: entry["hash"] for key, entry in record["items"].items() if entry["turn"] in visible
        }

    async def remember(self, ctx: Context, delivered: dict[str, str]) -> None:
        if not ctx.turn or not delivered:
            return
        record = await self.memory.store.get("memory_injected", ctx.session) or {"items": {}}
        record["items"].update(
            {key: {"hash": digest, "turn": ctx.turn} for key, digest in delivered.items()}
        )
        # Bounded: older entries fall out of the context window long before this.
        record["items"] = dict(list(record["items"].items())[-300:])
        await self.memory.store.put("memory_injected", ctx.session, record)
