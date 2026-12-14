from __future__ import annotations

import json

from shiritaibot.core import canonical, fingerprint, now, uid


def sample_receipt(row, obs):
    identity = obs.event_id or (obs.cursor if row["probe"]["type"].startswith("plugin:") else "")
    return fingerprint([row["id"], row["probe"], "sample", identity]) if identity else ""


class WatchStorage:
    def __init__(self, app):
        self.app = app
        self.store = app.store
        self.routes = None

    async def subscriptions(self, db):
        if self.routes is None:
            rows = await db.execute_fetchall(
                """SELECT id, scope, json_extract(data, '$.probe') AS probe FROM records
                   WHERE kind='watch' AND json_extract(data,'$.status')='active'
                   AND (json_extract(data,'$.probe.type')='event'
                        OR json_extract(data,'$.probe.type') LIKE 'plugin:%')"""
            )
            self.routes = {
                row["id"]: {**dict(row), "probe": json.loads(row["probe"])} for row in rows
            }
        return self.routes.values()

    async def push(self, db, row, obs, request_id=""):
        receipt = (
            fingerprint([row["id"], "request", request_id])
            if request_id
            else sample_receipt(row, obs)
            if obs
            else ""
        ) or uid()
        payload = self.app.vault.cipher.encrypt(
            canonical(obs.model_dump(mode="json") if obs else None).encode()
        )
        await db.execute(
            """INSERT OR IGNORE INTO watch_jobs(watch_id,stage,receipt,payload)
               SELECT ?, 'input', ?, ? WHERE NOT EXISTS
               (SELECT 1 FROM records WHERE kind='watch_seen' AND id=?)""",
            (row["id"], receipt, payload, receipt),
        )

    async def first(self, key, stage):
        rows = await self.store.query(
            "SELECT seq, receipt, payload FROM watch_jobs WHERE watch_id=? AND stage=? ORDER BY seq LIMIT 1",
            (key, stage),
        )
        return rows[0] if rows else None

    def decode(self, job):
        return json.loads(self.app.vault.cipher.decrypt(job["payload"]))

    async def replay(self, row):
        samples = await self.store.query(
            "SELECT sample FROM watch_samples WHERE watch_id=?", (row["id"],)
        )
        return samples[0]["sample"] if samples else None

    async def save(self, row, *receipts, done=None, candidate=None, reset=False):
        key = row["id"]
        stamp = now().timestamp()
        ended = row["status"] in {"cancelled", "expired", "fired"}
        if reset or ended:
            row["pending_semantic"] = 0
        async with self.store.transaction() as db:
            if self.routes is not None:
                active = row["status"] == "active" and (
                    row["probe"]["type"] == "event" or row["probe"]["type"].startswith("plugin:")
                )
                if active != (key in self.routes) or reset:
                    self.routes = None
            if "replay_sample" in row:
                sample = row.pop("replay_sample")
                if sample:
                    await db.execute(
                        "INSERT OR REPLACE INTO watch_samples VALUES(?,?)", (key, sample)
                    )
                else:
                    await db.execute("DELETE FROM watch_samples WHERE watch_id=?", (key,))
            if reset or ended:
                await db.execute("DELETE FROM watch_jobs WHERE watch_id=?", (key,))
            elif done:
                await db.execute(
                    "DELETE FROM watch_jobs WHERE watch_id=? AND seq=?", (key, done["seq"])
                )
            if candidate:
                await db.execute(
                    "INSERT INTO watch_jobs(watch_id,stage,receipt,payload) VALUES(?,'semantic',?,?)",
                    (key, uid(), self.app.vault.cipher.encrypt(canonical(candidate).encode())),
                )
            await db.execute(
                """INSERT INTO records VALUES('watch',?,?,?,?,?) ON CONFLICT(kind,id)
                   DO UPDATE SET data=excluded.data,updated=excluded.updated""",
                (key, row["scope"], canonical(row), stamp, stamp),
            )
            if receipts:
                await db.executemany(
                    "INSERT OR IGNORE INTO records VALUES('watch_seen',?,?,?,?,?)",
                    [(receipt, key, "{}", stamp, stamp) for receipt in set(receipts) if receipt],
                )
        self.store.bus.emit({"kind": "watch", "id": key})
