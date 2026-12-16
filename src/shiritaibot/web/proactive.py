"""Chat disclosures for delivered Proactive Engine notifications."""

from __future__ import annotations

from collections import defaultdict
from itertools import groupby

from shiritaibot.core import canonical
from shiritaibot.proactive import PREPARE_SESSION
from shiritaibot.store import Store


async def _legacy_ids(store: Store, seqs: list[int], owner_session: str) -> dict[int, list[str]]:
    # Older handoffs had no event IDs. A notification is marked sent immediately
    # after the append. Require a single matching delivery in that narrow window.
    matches = await store.query(
        """
        SELECT m.seq,n.id FROM messages m
        JOIN records n ON n.kind='notification' AND n.scope=''
          AND n.updated BETWEEN m.created AND m.created+2
        WHERE m.seq IN (SELECT value FROM json_each(?))
          AND json_extract(n.data,'$.status')='sent'
          AND json_extract(n.data,'$.message')=json_extract(m.data,'$.content')
          AND COALESCE(NULLIF(NULLIF(json_extract(n.data,'$.target_session'),'owner'),''),?)=m.session
          AND NOT EXISTS (
            SELECT 1 FROM messages later WHERE later.session=m.session AND later.turn='handoff'
              AND later.seq>m.seq AND later.created BETWEEN m.created AND n.updated
          )
        """,
        (canonical(seqs), owner_session),
    )
    candidates = defaultdict(list)
    for row in matches:
        candidates[row["seq"]].append(row["id"])
    return {seq: ids for seq, ids in candidates.items() if len(ids) == 1}


async def notification_ids(store: Store, rows: list[dict], owner_session: str) -> dict[int, list[str]]:
    linked, legacy = {}, []
    for row in rows:
        if row.get("_turn_id") != "handoff" or not row.get("_proactive") or row["role"] != "assistant":
            continue
        if ids := row.get("_proactive_ids"):
            linked[row["_seq"]] = ids
        else:
            legacy.append(row["_seq"])
    if legacy:
        linked.update(await _legacy_ids(store, legacy, owner_session))
    return linked


async def add_trace_summaries(store: Store, rows: list[dict], owner_session: str) -> None:
    linked = await notification_ids(store, rows, owner_session)
    if not linked:
        return
    # Chat polls frequently. Fetch only event timings, in one indexed lookup.
    timings = await store.query(
        "SELECT id, (julianday(json_extract(data,'$.processed_at')) - "
        "julianday(json_extract(data,'$.received_at'))) * 86400 AS seconds "
        "FROM records WHERE kind='event' AND id IN (SELECT value FROM json_each(?))",
        (canonical([key for keys in linked.values() for key in keys]),),
    )
    elapsed = {item["id"]: item["seconds"] for item in timings}
    for row in rows:
        if keys := linked.get(row["_seq"]):
            times = [max(0, elapsed[key]) for key in keys if elapsed.get(key) is not None]
            total = round(sum(times)) if len(times) == len(keys) else None
            row["_proactive_trace"] = {"elapsed_seconds": total}


def _public_message(row: dict) -> dict:
    # Only the visible reply and the tool protocol belong in chat. Never send
    # provider state, injected context or the engine's prompts to the disclosure.
    message = {k: row[k] for k in ("role", "content", "_seq", "_turn_id") if k in row}
    if row["role"] == "tool":
        for key in ("tool_call_id", "_tool_elapsed_ms", "_shell_output", "_file_diffs"):
            if key in row:
                message[key] = row[key]
    elif calls := row.get("tool_calls"):
        message["tool_calls"] = [
            {"id": c["id"], "function": {k: c["function"][k] for k in ("name", "arguments")}}
            for c in calls
        ]
    return message


async def event_trace(store: Store, key: str, session: str) -> dict:
    trace = await store.get("proactive_trace", key) or {}
    record = await store.get("event", key) or {}
    event = record.get("event", {})
    steps = [
        {"at": step["at"], "stage": step["stage"], "detail": step["detail"]}
        for step in trace.get("steps", [])
    ]
    # Scoped jobs use their original workspace for tools, even though the agent
    # archives the model conversation in its own background session.
    note = await store.get("notification", key) or {}
    background = PREPARE_SESSION + key
    tool_session = session if note.get("target_session") == session else background
    messages = await store.proactive_timeline(background, tool_session)
    runs = [step for step in steps if step["stage"] == "running"]
    if messages and not runs:
        runs.append({"at": record.get("received_at"), "stage": "running", "detail": ""})
        steps.append(runs[0])
    for index, (_, turn) in enumerate(groupby(messages, key=lambda m: m["_turn_id"])):
        run = runs[min(index, len(runs) - 1)]
        run.setdefault("messages", []).extend(_public_message(m) for m in turn)
    return {
        "title": event.get("title", trace.get("title", "")),
        "source": event.get("source", trace.get("source", "")),
        "kind": event.get("kind", trace.get("kind", "")),
        "importance": trace.get("importance"),
        "failed": record.get("loop_failed", False),
        "steps": steps,
    }
