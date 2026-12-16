"""Bounded, read-only projection of one long-term memory profile."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from itertools import pairwise

import numpy as np

from shiritaibot.memory.longterm import MemoryManager
from shiritaibot.memory.vectors import VectorIndex
from shiritaibot.store import MEMORY_PROFILE_FILTER

VECTOR_LIMIT = 768
SIMILARITY = 0.82


def similar_edges(rows: list[dict]) -> list[dict]:
    refs, matrix = VectorIndex._matrix(rows)
    if len(refs) < 2:
        return []
    scores = matrix @ matrix.T
    np.fill_diagonal(scores, -1)
    pairs = set()
    for index, scores_for_node in enumerate(scores):
        for neighbor in np.argpartition(-scores_for_node, 1)[:2]:
            if scores_for_node[neighbor] >= SIMILARITY:
                pairs.add(tuple(sorted((refs[index], refs[neighbor]))))
    return [{"source": source, "target": target, "type": "similar"} for source, target in sorted(pairs)]


async def timeline_edges(memory: MemoryManager, profile: str, refs: str) -> list[dict]:
    sources = await memory.rows(
        "SELECT target,source FROM mem_evidence WHERE id IN ("
        "SELECT (SELECT id FROM mem_evidence WHERE target=value ORDER BY id LIMIT 1) "
        "FROM json_each(?))",
        (refs,),
    )
    sessions: dict[str, list[tuple[int, str]]] = defaultdict(list)
    turns: dict[str, list[str]] = defaultdict(list)
    for row in sources:
        kind, _, key = row["source"].partition(":")
        session, _, seq = key.rpartition(":")
        if kind in {"msg", "tool"} and session and seq.isdecimal():
            sessions[session].append((int(seq), row["target"]))
        elif kind in {"owner", "tool"} and key:
            turns[key].append(row["target"])
    if turns:
        messages = await memory.history_store.query(
            "SELECT turn,MIN(session) AS session,MIN(seq) AS seq FROM messages "
            f"WHERE turn IN (SELECT value FROM json_each(?)) AND {MEMORY_PROFILE_FILTER} "
            "GROUP BY turn HAVING COUNT(DISTINCT session)=1",
            (json.dumps(list(turns)), profile),
        )
        for row in messages:
            sessions[row["session"]].extend((row["seq"], ref) for ref in turns[row["turn"]])
    return [
        {"source": source, "target": target, "type": "timeline"}
        for items in sessions.values()
        for (_, source), (_, target) in pairwise(sorted(items))
    ]


async def memory_graph(memory: MemoryManager, profile: str) -> dict:
    nodes = []
    edges = []
    entities = await memory.rows(
        "SELECT 'e'||id AS id, 'entity' AS type, name AS text, status, seen_count AS weight, "
        "created AS time FROM mem_entity WHERE status!='archived' AND role='' "
        "ORDER BY seen_count DESC, updated DESC, id LIMIT 401"
    )
    nodes.extend(entities[:400])
    truncated = len(entities) > 400
    entity_ids = {row["id"] for row in nodes}
    for kind, prefix, timestamp, subject in (
        ("fact", "f", "created", "subject"),
        ("event", "v", "COALESCE(occurred_at,created)", "NULL"),
    ):
        rows = await memory.rows(
            f"SELECT '{prefix}'||id AS id, '{kind}' AS type, content AS text, status, "
            f"{timestamp} AS time, {subject} AS subject, "
            f"(SELECT COUNT(*) FROM mem_evidence WHERE target='{prefix}'||mem_{kind}.id) AS weight "
            f"FROM mem_{kind} WHERE status IN ('active','conflicted') "
            "ORDER BY weight DESC, updated DESC, id LIMIT 801"
        )
        truncated |= len(rows) > 800
        for row in rows[:800]:
            parent = f"e{row.pop('subject')}"
            if parent in entity_ids:
                edges.append({"source": parent, "target": row["id"], "type": "subject"})
            nodes.append(row)
    if not nodes:
        return {"nodes": [], "edges": [], "truncated": False}

    refs = json.dumps([node["id"] for node in nodes])
    participants = await memory.rows(
        "SELECT 'e'||entity AS source,'v'||event AS target,'participant' AS type "
        "FROM mem_participant WHERE event IN (SELECT substr(value,2) FROM json_each(?) "
        "WHERE value LIKE 'v%') AND 'e'||entity IN (SELECT value FROM json_each(?)) "
        "ORDER BY event,entity LIMIT 4001",
        (refs, refs),
    )
    edges.extend(participants[:4000])
    edges.extend(await timeline_edges(memory, profile, refs))
    vectors = await memory.rows(
        "SELECT id,vec FROM mem_vector WHERE id IN (SELECT value FROM json_each(?)) "
        "AND model=COALESCE(?, (SELECT model FROM mem_vector GROUP BY model "
        "ORDER BY COUNT(*) DESC,model LIMIT 1)) AND typeof(vec)='blob' "
        "AND length(vec) BETWEEN 4 AND 65536 AND length(vec)%4=0 "
        "ORDER BY rowid DESC LIMIT ?",
        (refs, memory.vectors.key(), VECTOR_LIMIT),
    )
    edges.extend(await asyncio.to_thread(similar_edges, vectors))
    return {"nodes": nodes, "edges": edges, "truncated": truncated or len(participants) > 4000}
