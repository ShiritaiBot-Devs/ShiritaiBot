from __future__ import annotations

import json
from collections.abc import Iterator, Sized
from dataclasses import dataclass

from shiritaibot.core import PublicError, canonical, fingerprint
from shiritaibot.core.logs import describe_session, get_logger
from shiritaibot.i18n import LOCALES, Text, t
from shiritaibot.prompts import prompt as prompt_text
from shiritaibot.store import MEMORY_PROFILE_FILTER, context_window, memory_context_key
from shiritaibot.store import visible_turns as visible_turns
from shiritaibot.tokens import (
    count_messages_tokens,
    count_text_tokens,
    split_text_chunks,
    truncate_to_tokens,
)

log = get_logger("agent.context.log.source")


def context_tokens(messages: list[dict]) -> int:
    # Archive metadata (including the exact user text) is never sent to providers.
    return count_messages_tokens(
        [
            {k: v for k, v in message.items() if not k.startswith("_") or k == "_opaque"}
            for message in messages
        ]
    )


async def context_usage(store, session: str, token_limit: int) -> dict | None:
    row = await store.get("web_context", session)
    if row is None:
        return None
    if "modes" in row:
        modes = {key: usage_units(value, token_limit) for key, value in row["modes"].items()}
        return {**modes[row["latest_mode"]], "modes": modes, "latest_mode": row["latest_mode"]}
    # Older snapshots have no route attribution.
    return usage_units(row, token_limit)


def usage_units(row: dict, token_limit: int) -> dict:
    has_window = bool(row.get("limit"))
    limit_source = row.get("limit_source") or ("window" if has_window else "budget")
    used = row["used"]
    cache = row.get("cache") or {}
    cache_input = cache.get("input") or 0
    return {
        **row,
        "unit": "tokens",
        "used": used,
        "limit": row["limit"] if has_window else token_limit,
        "limit_source": limit_source,
        "input_tokens": used,
        "input_estimated": row["estimated"],
        # Share of the previous call's input that the provider served from cache.
        "cache_hit_rate": cache.get("cached", 0) / cache_input if cache_input else None,
    }


def dialogue_message(message: dict) -> dict:
    role, content = message["role"], message["content"]
    original = message.get("_original_content")
    if role == "user" and isinstance(original, str) and isinstance(content, str):
        if content.startswith(original + "\n<context "):
            context = content[len(original) :]
            # Stored history may hold the recall header in any language.
            for locale in LOCALES:
                context = context.replace(
                    f"\n{prompt_text('MEMORY_HEADER_IDS', locale)}\n",
                    f"\n{prompt_text('MEMORY_HEADER', locale)}\n",
                ).replace(
                    f"\n{prompt_text('HISTORY_HINT_HEAD', locale)}\n",
                    f"\n{prompt_text('HISTORY_HINT_HEAD_CHAT', locale)}\n",
                )
            content = original + context
    return {"role": role, "content": content}


def _reference_values(value) -> Iterator[str | int]:
    """Match values across schemas, excluding property names and boolean flags."""
    if isinstance(value, (list, dict)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _reference_values(item)
    elif type(value) in (str, int) and value != "":
        yield value


@dataclass(frozen=True, slots=True)
class ReviewHistory:
    """A lazy view of the turn and its live queue of unprocessed corrections."""

    messages: list[dict]
    start: int
    pending_input: Sized = ()

    def select(self, arguments: dict) -> Iterator[dict]:
        history, start = self.messages, self.start
        # An argument can refer to a record anywhere in an earlier result. Keep the
        # latest matching result per value, regardless of the tool or field name.
        references = set(_reference_values(arguments))
        dialogue = {"user": 4, "assistant": 4, "note": 1}
        tools: set[str] = set()
        pending: set[str] = set()
        selected = []
        for i in reversed(range(len(history))):
            message = history[i]
            # Runtime notes have their own slot so they cannot displace user instructions.
            role = "note" if message.get("_runtime_note") else message["role"]
            keep = i >= len(history) - 12 or (i >= start and role == "user")
            if dialogue.get(role, 0) and message.get("content"):
                keep = True
                dialogue[role] -= 1
            if role == "tool":
                content = message.get("content")
                if references and isinstance(content, str):
                    try:
                        content = json.loads(content)
                    except ValueError:
                        pass
                    matches = references.intersection(_reference_values(content))
                    if matches:
                        references -= matches
                        message = {**message, "_referenced": True}
                        keep = True
                # Repeated calls should not displace the last result from other tools.
                name = message.get("_tool_name")
                if i >= start and name and name not in tools and len(tools) < 6:
                    tools.add(name)
                    keep = True
                if keep and message.get("tool_call_id"):
                    pending.add(message["tool_call_id"])
            elif calls := message.get("tool_calls"):
                # The pending proposal is already supplied separately with its full arguments.
                paired = [call for call in calls if call.get("id") in pending]
                pending.difference_update(call["id"] for call in paired)
                message = {**message, "tool_calls": paired}
                keep = bool(paired or (keep and message.get("content")))
            if keep:
                selected.append({**message, "_current_turn": i >= start})
        yield from reversed(selected)


def transcript(
    messages: list[dict], assistant_name: str, owner_name: str, *, include_group_context: bool = False,
) -> list[dict]:
    """Name speakers without changing provider roles or storing internal reasoning."""
    def content(message):
        original = message.get("_original_content", message.get("content", ""))
        if include_group_context and message.get("_group_context"):
            return f"{message['_group_context']}\n{original}"
        return original

    return [
        {
            **{k: v for k, v in message.items() if not k.startswith("_")},
            "content": content(message),
            "speaker": message.get("_speaker")
            or (
                assistant_name
                if message["role"] == "assistant"
                else owner_name
                if message["role"] == "user"
                else prompt_text("CONTEXT_ROLE_TOOL")
            ),
        }
        for message in messages
    ]


def clip_tool_records(records: list[dict], limit: int) -> list[dict]:
    """Keep the head and tail of long tool results in summarization material (0 = keep)."""
    for record in records:
        if record["role"] != "tool" or not limit:
            continue
        content = record["content"]
        if not isinstance(content, str):
            content = canonical(content)
        if len(content) > limit:
            marker = "…"
            tail = (limit - len(marker)) // 2
            record["content"] = (
                content[: limit - tail - 1] + marker + (content[-tail:] if tail else "")
            )
    return records


# Dropping one turn whenever a session reaches its limit changes the first message of
# every later request, so no part of the history ever hits the provider's prompt cache.
# Trimming instead drops down to a low watermark, leaving room for several turns to be
# appended to an unchanged prefix before the window moves again.
TRIM_TURNS = 0.2
TRIM_TOKENS = 0.75


def trim_split(groups: list[list[dict]], size, max_turns: int, budget: int, extra: int = 0) -> int:
    """Index of the first turn group to keep once the window is over its limits."""
    if (max_turns == 0 or len(groups) + 1 <= max_turns) and size(groups) + extra <= budget:
        return 0
    split = 0
    if max_turns > 0:
        target = max(0, max_turns - 1 - max(1, int(max_turns * TRIM_TURNS)))
        split = max(0, len(groups) - target)
    # Token counts decrease as we drop groups. Find the first suffix that fits
    # without recounting the entire remaining history for every discarded turn.
    end = len(groups)
    while split < end:
        mid = (split + end) // 2
        if size(groups[mid:]) + extra > budget * TRIM_TOKENS:
            split = mid + 1
        else:
            end = mid
    return split


async def summarize_text(llm, cfg, system, material, limit, *, cache=None, save_chunks=None):
    settings = cfg.model_copy(deep=True)
    candidates = dict.fromkeys([cfg.context.compression_model, *cfg.routes.get("light", [])])

    async def summarize(content):
        for model_id in filter(None, candidates):
            settings.routes["light"] = [model_id]
            for _ in range(2):
                try:
                    reply = await llm.complete(
                        "light", system, [{"role": "user", "content": content}], [], settings=settings,
                    )
                except PublicError:
                    break
                if reply.text.strip() and not reply.calls:
                    return truncate_to_tokens(reply.text.strip(), limit)
        raise PublicError("agent.context.compressFailed")

    if cache is None:
        cache = {}
    while count_text_tokens(material) > 6000:
        chunks = []
        for chunk in split_text_chunks(material, 6000):
            digest = fingerprint([system, limit, chunk])
            if digest not in cache:
                cache[digest] = await summarize(chunk)
                if save_chunks:
                    await save_chunks()
            chunks.append(cache[digest])
        material = "\n".join(chunks)
    return await summarize(material)


class ContextManager:
    """A durable model-facing projection; the messages table is an immutable archive."""

    def __init__(self, store, llm):
        self.store, self.llm = store, llm
        self.dialogue_start = 0
        self.compacted_turns = 0

    async def prepare(
        self,
        session: str,
        cfg,
        incoming: dict | None,
        *,
        owner: bool,
        current_turn: str = "",
        memory_profile: str = "default",
        dialogue_only: bool = False,
        history_budget: int | None = None,
        history_query: bool | None = None,
    ) -> list[dict]:
        """Build the next turn's history, or summarize the whole window when called without an input."""
        force_compact = incoming is None
        self.compacted_turns = 0
        key = memory_context_key(session, memory_profile)
        epoch_seq, state, start = await context_window(
            self.store, session, memory_profile, dialogue_only=dialogue_only
        )
        query = (
            "SELECT seq,turn,data FROM active_messages AS messages WHERE session=? AND seq>? AND turn!=? "
            f"AND {MEMORY_PROFILE_FILTER} AND COALESCE(json_extract(data,'$._command'),0)=0"
        )
        args = (session, start, current_turn, memory_profile)
        if force_compact and current_turn:
            # Keep the cursor before the active turn, even if another message
            # (such as a handoff) was appended after its first archived row.
            query += (
                " AND seq < COALESCE((SELECT MIN(seq) FROM active_messages AS messages WHERE session=? AND turn=?),"
                " messages.seq + 1)"
            )
            args = (*args, session, current_turn)
        max_turns = cfg.context.max_turns
        if dialogue_only:
            limit = max_turns * 4 if max_turns > 0 else 400
            rows = await self.store.query(
                query
                + " AND (json_extract(data,'$.role')='user' OR (json_extract(data,'$.role')='assistant'"
                + " AND length(trim(json_extract(data,'$.content')))>0)) ORDER BY seq DESC LIMIT ?",
                (*args, limit + 1),
            )
            # The SQL row cap can cut off history before turn/token trimming runs.
            dialogue_start = rows.pop()["seq"] if len(rows) > limit else start
            rows.reverse()
        else:
            rows = await self.store.query(query + " ORDER BY seq", args)
            if force_compact and not rows:
                return []
        summaries = {}
        if not dialogue_only and rows:
            # Only use projections for turns present in the current memory epoch.
            projections = await self.store.query(
                "SELECT id,data FROM records WHERE kind='turn_context' AND scope=? "
                "AND json_extract(data,'$.seq')>?",
                (session, max(epoch_seq, state.get("seq", 0))),
            )
            summaries = {row["id"]: json.loads(row["data"]) for row in projections}
        groups: list[list[dict]] = []
        last_seq: list[int] = []
        previous = None
        for row in rows:
            if row["turn"] != previous:
                groups.append([])
                last_seq.append(row["seq"])
                previous = row["turn"]
            last_seq[-1] = row["seq"]
            data = json.loads(row["data"])
            projection = summaries.get(row["turn"])
            if projection and row["seq"] <= projection["seq"]:
                if data["role"] != "user":
                    if row["seq"] == projection["seq"]:
                        groups[-1].append({
                            "role": "user",
                            "content": t("agent.execution.summary", summary=projection["summary"]),
                            "_seq": row["seq"],
                        })
                    continue
            if dialogue_only:
                groups[-1].append(dialogue_message(data))
            else:
                groups[-1].append({**data, "_seq": row["seq"]})
        summary = state.get("summary", "")
        incoming_cost = context_tokens([incoming]) + 200 if incoming is not None else 0
        budget = cfg.policy.max_context_tokens - incoming_cost
        if budget < 100:
            raise PublicError("agent.context.limit")
        if history_budget is not None:
            budget = min(budget, max(100, history_budget - incoming_cost))

        def size(items):
            return context_tokens([m for group in items for m in group])

        if dialogue_only:
            # Read the last saved summary without running compression or advancing Work's cursor.
            summary = truncate_to_tokens(summary, min(1500, budget // 4))
            split = trim_split(groups, size, max_turns, budget, count_text_tokens(summary))
            if split:
                dialogue_start = last_seq[split - 1]
            if not summary:
                # repair_history drops orphan assistant replies up to the first user.
                # A summary supplies that first user message and preserves the replies.
                for row in rows:
                    if row["seq"] <= dialogue_start:
                        continue
                    if json.loads(row["data"])["role"] == "user":
                        break
                    dialogue_start = row["seq"]
            if dialogue_start > start:
                await self.store.put(
                    "dialogue_window", key, {"seq": dialogue_start, "epoch_seq": epoch_seq}
                )
            self.dialogue_start = dialogue_start
            groups = groups[split:]
        elif (
            force_compact
            or (max_turns > 0 and len(groups) + 1 > max_turns)
            or size(groups) + count_text_tokens(summary) > budget
        ):
            if force_compact or cfg.context.strategy == "compress":
                # Always leave room for the incoming turn. Tight token budgets can
                # require compressing more than the configured recent-turn target.
                keep = min(cfg.context.keep_recent_turns, len(groups))
                split = len(groups) if force_compact else len(groups) - keep
                summary_limit = min(1500, budget // 4)
                while split < len(groups) and size(groups[split:]) + summary_limit > budget:
                    split += 1
                if split or count_text_tokens(summary) > summary_limit:
                    records = clip_tool_records(
                        transcript(
                            [m for group in groups[:split] for m in group],
                            cfg.assistant_name,
                            cfg.owner_name if owner else prompt_text("CONTEXT_ROLE_USER"),
                            include_group_context=True,
                        ),
                        cfg.context.compression_tool_chars,
                    )
                    material = canonical({"previous_summary": summary, "messages": records})
                    system = prompt_text(
                        "CONTEXT_COMPRESS", assistant_name=cfg.assistant_name,
                        value=cfg.owner_name if owner else prompt_text("CONTEXT_ROLE_USER"),
                    )
                    cache = state.setdefault("chunks", {})

                    async def save_chunks():
                        await self.store.put("context_state", key, {**state, "epoch_seq": epoch_seq})

                    try:
                        summary = await summarize_text(
                            self.llm, cfg, system, material, summary_limit,
                            cache=cache, save_chunks=save_chunks,
                        )
                    except PublicError:
                        if force_compact or cfg.context.compression_failure == "error":
                            raise
                        summary = ""
                        log.warning(
                            "agent.context.log.compressFailed", describe_session(session, self.store)
                        )
                    if summary:
                        log.log(
                            Text("agent.context.log.compressed", count=split, chars=len(summary)),
                            describe_session(session, self.store),
                        )
            else:
                summary = ""
                split = trim_split(groups, size, max_turns, budget)
            if split or summary != state.get("summary", ""):
                await self.store.put(
                    "context_state",
                    key,
                    {
                        "seq": last_seq[split - 1] if split else state.get("seq", epoch_seq),
                        "summary": summary,
                        "epoch_seq": epoch_seq,
                        "assistant_name": cfg.assistant_name,
                    },
                )
                self.compacted_turns = split
                groups = groups[split:]
        messages = [m for group in groups for m in group]
        if summary:
            messages.insert(
                0,
                {
                    "role": "user",
                    "content": (
                        prompt_text("CONTEXT_SUMMARY_HEAD")
                        if dialogue_only or history_query is False
                        else prompt_text("CONTEXT_SUMMARY_HEAD_QUERY")
                    )
                    + summary,
                },
            )
        return messages
