"""Read a watch's source without entering the polling or delivery pipeline."""

from datetime import datetime

from shiritaibot.auth.access import scoped_record
from shiritaibot.core import Context, PublicError, now
from shiritaibot.watch import WatchManager, WatchStageError, excerpt, stage
from shiritaibot.watch.models import WatchItem


async def _read_source(manager: WatchManager, ctx: Context, row: dict) -> tuple[str, str | None]:
    kind = row["probe"]["type"]
    if kind == "command" or not row["min_interval"]:
        access = manager.probes.access
        ctx = access.observation(ctx, row)
        if kind == "command":
            access.verify_command(ctx, row, manager.app.registry.tools["shell"])
        if error := row.get("last_probe_error"):
            raise ValueError(error)
        return "stored", row.get("last_observation")

    if kind == "http":
        row = {**row, "cursor": "", "needs_baseline": True}
    async with manager.slot():
        obs = await manager.probes.observe(row, ctx)
    if error := obs.data.get("error"):
        raise ValueError(error)
    if kind == "http":
        manager.validate_baseline(row, obs)
        body = obs.data.get("json")
        summary = manager.clean(body if body is not None else obs.data.get("text", ""))
        return "live", f"HTTP {obs.data['status']}: {summary}"
    return "live", manager.clean(obs.data)


async def query_watch(manager: WatchManager, ctx: Context, args: dict) -> dict:
    ctx = manager.probes.access.context(ctx, sampling=True)
    title = args.get("title", "").strip().casefold()
    if title:
        matches = await manager.store.query(
            """SELECT id FROM records WHERE kind='watch' AND scope=?
               AND COALESCE(NULLIF(json_extract(data, '$.user_id'),''), 'owner')=?
               AND casefold(trim(json_extract(data, '$.title')))=? LIMIT 2""",
            (ctx.session, ctx.user_id or ("owner" if ctx.owner else ""), title),
        )
        if not matches:
            raise PublicError("watch.notFound")
        if len(matches) > 1:
            raise PublicError("watch.ambiguousTitle")
        key = matches[0]["id"]
    else:
        key = args["id"].strip()

    async with manager.lock(key):
        row = await scoped_record(manager.store, "watch", key, ctx.session, "watch.notFound")
        if not manager.belongs_to(row, ctx) or (title and row["title"].strip().casefold() != title):
            raise PublicError("watch.notFound")
        if row["status"] not in {"active", "paused", "error"} or (
            row.get("expires_at") and datetime.fromisoformat(row["expires_at"]) <= now()
        ):
            raise PublicError("watch.ended")

        try:
            with stage("probe_error"):
                source, summary = await _read_source(manager, ctx, row)
        except WatchStageError as exc:
            return {"error_type": exc.kind, "error": manager.clean(str(exc))}

        samples = [entry for entry in row.get("timeline", []) if not entry.get("sampled_at")]
        return {
            "id": key,
            "title": row["title"],
            "status": row["status"],
            "probe_type": row["probe"]["type"],
            "source": source,
            "last_checked_at": row.get("last_checked_at"),
            "last_fired_at": row.get("last_fired_at"),
            "summary": excerpt(summary, 2048) if summary is not None else None,
            "recent_samples": samples[:3],
            "definition": {field: row.get(field) for field in WatchItem.model_fields},
        }
