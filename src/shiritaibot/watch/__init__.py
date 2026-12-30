"""Persistent session-owned watches. Per-watch locks serialize sampling, edits and delivery."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import unicodedata
from collections import OrderedDict
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from weakref import WeakValueDictionary
from zoneinfo import ZoneInfo

from croniter import croniter
from pydantic import Field, StrictBool

from shiritaibot.auth.team import group_actor_context
from shiritaibot.core import (
    ApprovalDenied,
    Context,
    ExternalEvent,
    InteractionRequired,
    Model,
    PublicError,
    canonical,
    fingerprint,
    now,
    session_dir,
    uid,
)
from shiritaibot.core.text import redact_secrets
from shiritaibot.i18n import t
from shiritaibot.proactive import first_object
from shiritaibot.prompts import prompt
from shiritaibot.watch import sandbox
from shiritaibot.watch.models import Observation, WatchItem
from shiritaibot.watch.probes import ProbeRegistry, command_description
from shiritaibot.watch.storage import WatchStorage, sample_receipt


class WatchStageError(ValueError):
    def __init__(self, kind, message):
        self.kind = kind
        super().__init__(message)


@contextmanager
def stage(kind):
    try:
        yield
    except (ApprovalDenied, InteractionRequired):
        raise
    except Exception as exc:
        raise WatchStageError(kind, str(exc) or type(exc).__name__) from exc


def excerpt(value, limit=4096):
    raw = value if isinstance(value, str) else canonical(value)
    return (
        "".join(c for c in raw if not unicodedata.category(c).startswith("C"))
        .encode()[:limit]
        .decode(errors="ignore")
    )


class Verdict(Model):
    matched: StrictBool
    confidence: float = Field(ge=0, le=1)
    evidence: str = ""
    reason: str = ""


class WatchManager:
    def __init__(self, app):
        self.app, self.store = app, app.store
        self.probes = ProbeRegistry(app)
        self.quota_lock = asyncio.Lock()
        self.locks = WeakValueDictionary()
        self.slot_changed = asyncio.Condition()
        self.sampling = 0
        self.wake = asyncio.Event()
        self.storage = WatchStorage(app)
        self.running = {}
        self.live_samples = OrderedDict()

    @property
    def cfg(self):
        return self.app.config.value.watch

    def lock(self, key):
        return self.locks.setdefault(key, asyncio.Lock())

    @staticmethod
    def public(row):
        return {
            k: v
            for k, v in row.items()
            if k not in {"token_hash", "approval", "pending_hit", "pending_alert", "replay_sample", "tool_policy"}
        }

    @staticmethod
    def upgrade_baseline(row):
        if "definition_version" in row:
            return
        row["definition_version"] = 1
        row["fire_on_initial"] = False
        # Old stateless scripts cannot be distinguished from rules that never ran.
        established = row.get("last_ok_at") if row.get("state") else None
        row["baseline_at"] = established
        row["needs_baseline"] = bool(row["min_interval"] and not established)
        if row["needs_baseline"]:
            row.update(cursor="", state={})

    @staticmethod
    def belongs_to(row, ctx):
        return row["scope"] == ctx.session and (
            row["user_id"] == ctx.user_id if row.get("user_id") else ctx.owner
        )

    async def list(self, session=None, *, ctx=None):
        rows = await self.store.list("watch", session, limit=-1)
        return [self.public(r) for r in rows if ctx is None or self.belongs_to(r, ctx)]

    async def get(self, key, session=None, *, ctx=None):
        row = await self.store.get("watch", key)
        if row is None or session is not None and row["scope"] != session:
            raise KeyError("watch not found")
        if ctx is not None and not self.belongs_to(row, ctx):
            raise PublicError("watch.notFound")
        return row

    async def save(self, row, *receipts, **options):
        await self.storage.save(row, *receipts, **options)

    async def ctx(self, row):
        if row.get("user_id"):
            session = row["scope"]
            if session.startswith("group:"):
                ctx = await group_actor_context(self.store, session, row["actor"])
            else:
                ctx = await self.app.permissions.stored_target_context(session)
            if not ctx or not self.belongs_to(row, ctx) or not await self.store.dm.identity_valid(ctx):
                raise PublicError("approvals.bindingChanged")
            ctx = replace(ctx, dm_friend=row.get("dm_friend", False), memory_profile=row["memory_profile"])
        else:
            ctx = self.legacy_context(row)
        tool = self.app.registry.tools.get("watch_create")
        if not tool or self.app.permissions.decision(ctx, tool) == "deny":
            raise PublicError("approvals.policyDenied")
        return self.probes.access.context(ctx, sampling=True)

    @staticmethod
    def legacy_context(row):
        return Context(
            row["scope"],
            row["actor"],
            "agent",
            row.get("owner", True),
            row["scope"].startswith("group:"),
            background=row.get("background", False),
            tool_policy=row.get("tool_policy"),
            channel_ref=row.get("channel_ref", ""),
            user_id=row.get("user_id", ""),
            user_tier=row.get("user_tier", ""),
            dm_friend=row.get("dm_friend", False),
            memory_profile=row["memory_profile"],
        )

    async def validate(self, item, ctx, bound_workspace=None, watch_id=""):
        self.probes.access.context(ctx)
        workspace = session_dir(self.app.home, "workspaces", ctx.session)
        if bound_workspace:
            workspace = Path(bound_workspace)
        elif ctx.session.startswith("web:"):
            selected = await self.store.get("web_workspace", ctx.session)
            if selected:
                workspace = Path(selected["path"])
        with stage("probe_error"):
            await self.probes.validate(item.probe, ctx, workspace, watch_id)
        with stage("script_error"):
            sandbox.parse(item.script)
        if item.probe.type == "tool" and not item.script.strip():
            raise ValueError("tool probe has no built-in match; a script is required")
        minimum = self.probes.minimum(item.probe.type, item.probe.params)
        if item.schedule and (
            not minimum or item.schedule.interval and item.schedule.interval < minimum
        ):
            raise ValueError(f"invalid schedule; minimum interval {minimum}")
        if item.expires_at is not None and item.expires_at <= now():
            raise ValueError("watch expiry must be in the future")
        return str(workspace)

    async def authorize(self, item, ctx):
        probe = item.probe
        if probe.type == "command":
            body = probe.model_dump()
            return await self.probes.access.grant(
                ctx, self.app.registry.tools["shell"],
                {"watch": body, "instructions": item.instructions, "command": command_description(probe.params)},
                probe=body,
            )
        if probe.type == "tool":
            target = self.probes.target(probe.params, ctx)
            return await self.probes.access.grant(ctx, target, probe.params.get("arguments", {}))
        if target := self.probes.plugin_target(probe.type, probe.params, ctx):
            return await self.probes.access.grant(ctx, *target)
        return None

    def next_check(self, row):
        minimum = self.probes.minimum(row["probe"]["type"], row["probe"]["params"])
        if not minimum:
            return None
        schedule = row.get("schedule") or {}
        stamp = now()
        if cron := schedule.get("cron"):
            start = (stamp + timedelta(seconds=minimum - 1)).astimezone(
                ZoneInfo(schedule["timezone"])
            )
            return croniter(cron, start).get_next(datetime).timestamp()
        return stamp.timestamp() + max(minimum, schedule.get("interval") or minimum)

    def initial(self, item, ctx, approval, workspace):
        minimum = self.probes.minimum(item.probe.type, item.probe.params)
        return {
            **item.model_dump(mode="json"),
            "id": uid(),
            "scope": ctx.session,
            "actor": ctx.actor,
            "owner": ctx.owner,
            **({"background": True, "tool_policy": ctx.tool_policy} if ctx.background else {}),
            "user_id": ctx.user_id,
            "channel_ref": ctx.channel_ref,
            "user_tier": ctx.user_tier,
            "dm_friend": ctx.dm_friend,
            "workspace": workspace,
            "memory_profile": ctx.memory_profile,
            "min_interval": minimum,
            "status": "active",
            "definition_version": 1,
            "needs_baseline": bool(minimum),
            "baseline_at": None,
            "state": {},
            "state_size": 0,
            "cursor": "",
            "last_checked_at": None,
            "last_ok_at": None,
            "last_evidence": None,
            "fires": 0,
            "last_fired_at": None,
            "l2_calls_today": {},
            "pending_semantic": 0,
            "probe_errors": 0,
            "last_probe_error": "",
            "last_probe_ok_at": None,
            "timeline": [],
            "errors": 0,
            "last_error": "",
            "approval": approval,
            "pending_hit": None,
            "next_check": None,
        }

    async def reconfigured(self):
        async with self.slot_changed:
            self.slot_changed.notify_all()
        self.wake.set()

    @asynccontextmanager
    async def slot(self):
        async with self.slot_changed:
            await self.slot_changed.wait_for(lambda: self.sampling < self.cfg.concurrency)
            self.sampling += 1
        try:
            yield
        finally:
            async with self.slot_changed:
                self.sampling -= 1
                self.slot_changed.notify()

    async def capacity(self, ctx):
        rows = await self.store.with_status("watch", ("active", "paused"), limit=-1)
        if (
            len(rows) >= self.cfg.max_active_total
            or sum(r["scope"] == ctx.session for r in rows) >= self.cfg.max_active_per_session
        ):
            raise PublicError("watch.limit")

    def token(self, row):
        token = secrets.token_urlsafe(32)
        row["token_hash"] = hashlib.sha256(token.encode()).hexdigest()
        return f"/api/watch/hook/{row['id']}?key={token}"

    async def create(self, item, ctx):
        workspace = await self.validate(item, ctx)
        row = self.initial(item, ctx, await self.authorize(item, ctx), workspace)
        url = self.token(row) if self.accepts_hook(row) else ""
        async with self.lock(row["id"]):
            async with self.quota_lock:
                await self.capacity(ctx)
                row["next_check"] = now().timestamp() if row["needs_baseline"] else None
                await self.save(row)
            # Subscribe (persist) first; push and snapshot then share the same lock and receipt.
            if row["next_check"] is not None:
                async with self.slot():
                    await self.sample(row, ctx)
        self.wake.set()
        return {"watch_id": row["id"], **self.public(row), **({"webhook_url": url} if url else {})}

    def budget_day(self):
        return (
            now().astimezone(ZoneInfo(self.app.config.value.proactive.timezone)).date().isoformat()
        )

    def calls_today(self, row):
        budget = row["l2_calls_today"]
        return budget.get("count", 0) if budget.get("date") == self.budget_day() else 0

    async def semantic(self, row, evidence, persist):
        if not row.get("semantic"):
            return None
        count = self.calls_today(row)
        if count >= self.cfg.max_l2_calls_per_day:
            return None
        row["l2_calls_today"] = {"date": self.budget_day(), "count": count + 1}
        if persist:
            await self.save(row)
        material = {"condition": row["semantic"]["condition"], "evidence": self.clean(evidence)}
        settings = self.app.config.value.with_session_routes(row["scope"])
        decision_providers = {
            p.id for p in settings.providers if p.enabled and p.protocol == "systemone"
        }
        if any(
            m.enabled
            and m.provider in decision_providers
            and m.id in settings.routes.get("light", [])
            for m in settings.models
        ):
            answer = await self.app.llm.decide(
                "light",
                material,
                {
                    "match": {
                        "type": "choice",
                        "instructions": prompt("WATCH_DECIDE"),
                        "criteria": {"yes": prompt("WATCH_YES"), "no": prompt("WATCH_NO")},
                    }
                },
                settings=settings,
            )
            if not answer:
                raise ValueError("semantic decision unavailable")
            choice = answer["match"]
            if choice.get("choice") not in {"yes", "no"}:
                raise ValueError("invalid semantic decision")
            return Verdict(
                matched=choice["choice"] == "yes",
                confidence=choice["confidence"],
                evidence=material["evidence"],
                reason=choice.get("reason", ""),
            )
        reply = await self.app.llm.complete(
            "light",
            prompt("WATCH_SEMANTIC") + canonical(Verdict.model_json_schema()),
            [{"role": "user", "content": canonical(material)}],
            [],
            settings=settings,
        )
        return Verdict.model_validate(first_object(reply.text))

    def clean(self, value):
        return excerpt(redact_secrets(excerpt(value), self.app.registry.secrets))

    def replay_sample(self, obs, state):
        sample = json.dumps(
            {
                "data": obs.data,
                "default_triggered": obs.default_triggered,
                "state": state,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
        if len(sample) <= 4 * 1024 * 1024:
            return self.app.vault.cipher.encrypt(sample).decode()
        return None

    async def test(
        self,
        item,
        ctx,
        state=None,
        data=None,
        mode=None,
        default_triggered=None,
        *,
        stored=None,
        use_last_observation=False,
    ):
        self.probes.access.context(ctx)
        if stored is not None:
            with stage("script_error"):
                sandbox.parse(item.script)
            workspace = stored["workspace"]
            if "secret_ref" in item.probe.params or "secret_ref" in stored["probe"]["params"]:
                with stage("probe_error"):
                    if item.probe.model_dump() != stored["probe"]:
                        raise ValueError("update the credential probe before testing")
                    await self.probes.validate(item.probe, ctx, workspace, stored["id"])
        else:
            workspace = await self.validate(item, ctx)
        cache_key = (
            ctx.session,
            ctx.actor,
            ctx.memory_profile,
            fingerprint(item.probe.model_dump()),
        )
        if use_last_observation:
            if data is not None or default_triggered is not None or mode == "live":
                raise ValueError(
                    "stored replay cannot include live mode, data or default_triggered"
                )
            with stage("probe_error"):
                snapshot = (
                    await self.storage.replay(stored)
                    if stored is not None
                    else self.live_samples.get(cache_key)
                )
                if not snapshot:
                    raise ValueError(
                        "no replayable observation; a complete sample of at most 4 MiB is required"
                    )
                saved = json.loads(self.app.vault.cipher.decrypt(snapshot.encode()))
            data, default_triggered = saved["data"], saved["default_triggered"]
            if state is None:
                state = saved["state"]
            mode = "replay"
        push = not (
            stored["min_interval"]
            if stored is not None
            else self.probes.minimum(item.probe.type, item.probe.params)
        )
        if mode is None:
            mode = "replay" if data is not None or push else "live"
        if mode not in {"live", "replay"}:
            raise ValueError("choose live or replay")
        if mode == "live" and (data is not None or default_triggered is not None or push):
            raise ValueError("live mode requires a snapshot probe and no supplied data")
        if mode == "replay" and data is None and not push:
            raise ValueError("replay requires sample data")
        approval = await self.authorize(item, ctx) if mode == "live" else None
        # A live test uses the grant just issued for this invocation, without editing the saved watch.
        row = {**stored, "approval": approval} if stored is not None else self.initial(item, ctx, approval, workspace)
        async with self.slot():
            if mode == "replay":
                if (
                    default_triggered is None
                    and not item.script
                    and (
                        item.probe.type in {"file", "process"}
                        or item.probe.type.startswith("plugin:")
                    )
                ):
                    raise ValueError(
                        "supply default_triggered to replay the probe's built-in match"
                    )
                obs = Observation(
                    data=data or {},
                    default_triggered=push if default_triggered is None else default_triggered,
                )
            else:
                with stage("probe_error"):
                    obs = await self.probes.observe(row, ctx)
            baseline = not push and state is None
            if baseline:
                with stage("probe_error"):
                    self.validate_baseline(row, obs)
            if mode == "live" and not obs.unchanged:
                self.live_samples[cache_key] = self.replay_sample(obs, state)
                self.live_samples.move_to_end(cache_key)
                if len(self.live_samples) > 16:
                    self.live_samples.popitem(last=False)
            probe_error = obs.data.get("error") if item.probe.type == "http" else None
            try:
                with stage("script_error"):
                    hit, new, evidence = await sandbox.evaluate(
                        item.script, obs.data, state or {}, obs.default_triggered, self.cfg
                    )
            except WatchStageError as exc:
                if probe_error:
                    return {
                        "error_type": "probe_error",
                        "error": probe_error,
                        "script_error": str(exc),
                    }
                raise
            eligible = hit and (not baseline or item.fire_on_initial)
            verdict = (
                await self.semantic(row, evidence, False) if eligible and mode == "live" else None
            )
            needs_semantic = bool(eligible and item.semantic and verdict is None)
        return {
            **({"reason": t("watch.budget")} if needs_semantic and mode == "live" else {}),
            **({"probe_error": probe_error} if probe_error else {}),
            "mode": mode,
            "baseline": baseline,
            "previous_state": state or {},
            "rule_matched": hit,
            "needs_semantic": needs_semantic,
            "data": self.clean(obs.data),
            "triggered": None if needs_semantic else self.matched(row, eligible, verdict),
            "new_state": new,
            "evidence": self.clean(evidence) if evidence is not None else None,
            "semantic": verdict.model_dump() if verdict else None,
        }

    @staticmethod
    def validate_baseline(row, obs):
        if obs.unchanged:
            raise ValueError("baseline needs a complete snapshot")
        if row["probe"]["type"] == "http" and (
            obs.data.get("error") or obs.data.get("status") == 304
        ):
            raise ValueError(obs.data.get("error") or "baseline HTTP response had no body")

    @staticmethod
    def matched(row, hit, verdict):
        return hit and (
            not row.get("semantic")
            or verdict is not None
            and verdict.matched
            and verdict.confidence >= row["semantic"]["min_confidence"]
        )

    def pending(self, row, kind, payload, field="pending_hit"):
        row[field] = ExternalEvent(
            source="watch",
            kind=kind,
            dedup_key=f"{row['id']}:{uid()}",
            title=row["title"],
            urgency=row["urgency"],
            payload={"watch_id": row["id"], "creator_id": row.get("user_id", ""), **payload},
        ).model_dump(mode="json")

    async def deliver(self, row):
        for field in ("pending_alert", "pending_hit"):
            if not row.get(field):
                continue
            await self.app.proactive.emit(
                ExternalEvent.model_validate(row[field]),
                routine_session=row["scope"],
                routine_actor=row["actor"],
            )
            row[field] = None
            await self.save(row)

    def record(self, row, result, data=None, reason="", sampled_at=None):
        row["last_result"] = result
        entry = {
            "at": now().isoformat(),
            "result": result,
            "sample": excerpt(data, 256) if data is not None else "",
            "reason": excerpt(reason, 256),
        }
        if sampled_at:
            entry["sampled_at"] = sampled_at
        row["timeline"] = [entry, *row.get("timeline", [])[:9]]

    def probe_health(self, row, error):
        if not error:
            row.update(probe_errors=0, last_probe_error="", last_probe_ok_at=now().isoformat())
            return
        row["probe_errors"] = row.get("probe_errors", 0) + 1
        row["last_probe_error"] = self.clean(error)
        if row["probe_errors"] == self.cfg.max_errors:
            self.pending(
                row,
                "watch.failed",
                {
                    "instructions": t("watch.probeFailed"),
                    "evidence": row["last_probe_error"],
                    "state": "retrying",
                },
                "pending_alert",
            )

    async def failure(self, row, exc, result, data=None):
        row["errors"] += 1
        row["last_error"] = self.clean(str(exc) or type(exc).__name__)
        base = (row.get("schedule") or {}).get("interval") or row.get("min_interval") or 30
        row["retry_at"] = now().timestamp() + min(1800, base * 2 ** min(12, row["errors"]))
        if row["next_check"] is not None:
            row["next_check"] = row["retry_at"]
        if row["errors"] >= self.cfg.max_errors:
            row.update(status="error", next_check=None, pending_alert=None)
            self.pending(row, "watch.failed", {"evidence": row["last_error"], "state": "stopped"})
        self.record(row, result, data, row["last_error"])
        await self.save(row)
        await self.deliver(row)

    def cooling(self, row):
        last = row["last_fired_at"]
        return (
            row["cooldown"]
            and last
            and (now() - datetime.fromisoformat(last)).total_seconds() < row["cooldown"]
        )

    def trigger(self, row, evidence, data, verdict=None):
        row["fires"] += 1
        row.update(last_evidence=evidence, last_fired_at=now().isoformat())
        if row["repeat"] == "once" or row["max_fires"] and row["fires"] >= row["max_fires"]:
            row.update(status="fired", next_check=None)
        self.pending(
            row,
            "watch.triggered",
            {
                "instructions": row["instructions"],
                "notify": row["notify"],
                "evidence": evidence,
                "data": data,
                "semantic": self.clean(verdict.reason) if verdict else "",
            },
        )

    async def resolve_semantic(self, row):
        if (
            not row.get("pending_semantic")
            or self.calls_today(row) >= self.cfg.max_l2_calls_per_day
        ):
            return
        job = await self.storage.first(row["id"], "semantic")
        try:
            await self.ctx(row)
            candidate = self.storage.decode(job)
            verdict = await self.semantic(row, candidate["evidence"], True)
        except Exception as exc:
            await self.failure(row, exc, "semantic_error")
            return
        if verdict is None:
            return
        row.update(errors=0, last_error="", retry_at=0)
        row["pending_semantic"] -= 1
        result = "semantic_rejected"
        if self.matched(row, True, verdict):
            if self.cooling(row):
                result = "cooldown"
            else:
                self.trigger(row, candidate["evidence"], candidate["data"], verdict)
                result = "triggered"
        self.record(row, result, candidate["data"], self.clean(verdict.reason), candidate["at"])
        await self.save(row, done=job)
        await self.deliver(row)
        self.wake.set()

    async def sample(self, row, ctx, job=None):
        self.upgrade_baseline(row)
        stamp = now()
        if row["expires_at"] is not None and datetime.fromisoformat(row["expires_at"]) <= stamp:
            row.update(status="expired", next_check=None)
            await self.save(row)
        if row["status"] != "active":
            return
        row["last_checked_at"] = stamp.isoformat()
        data = None
        phase = "probe_error"
        try:
            ctx = self.probes.access.context(ctx, sampling=True) if ctx is not None else await self.ctx(row)
            baseline = row["needs_baseline"]
            state = row["state"]
            if not state and row.get("state_size") and not baseline:
                # 记录过非空状态却读到空状态：说明 state 在持久化/加载链路里丢了。
                # 此时整份快照都会被当成“新增”，只能重建基线，绝不能逐条触发。
                # 需要在读取快照之前就切到基线路径（清空 cursor 全量重取），
                # 否则本轮若命中 304/unchanged 就不会重放脚本，state 会一直空下去。
                row["state_reset_at"] = stamp.isoformat()
                row["needs_baseline"] = True
                baseline = True
            incoming = self.storage.decode(job) if job else None
            if incoming is not None and row["probe"]["type"].startswith("plugin:"):
                await self.probes.check_plugin(row, self.probes.access.observation(ctx, row))
            obs = (
                Observation.model_validate(incoming)
                if incoming is not None
                else await self.probes.observe({**row, "cursor": ""} if baseline else row, ctx)
            )
            data = self.clean(obs.data)
            if baseline:
                self.validate_baseline(row, obs)
            phase = "rule_error"
            probe_error = obs.data.get("error") if row["probe"]["type"] == "http" else None
            self.probe_health(row, probe_error)
            sample_id = sample_receipt(row, obs)
            seen = bool(sample_id and await self.store.get("watch_seen", sample_id) is not None)
            unchanged = obs.unchanged or (seen and not baseline)
            evidence = None
            hit = False
            if not unchanged:
                row["replay_sample"] = self.replay_sample(obs, None if baseline else state)
                hit, state, evidence = await sandbox.evaluate(
                    row["script"], obs.data, state, obs.default_triggered, self.cfg
                )
                if baseline and (not row["fire_on_initial"] or seen):
                    hit = False
            next_check = self.next_check(row)
        except Exception as exc:
            if phase == "probe_error":
                self.probe_health(row, str(exc) or type(exc).__name__)
            await self.failure(row, exc, phase, data)
            return
        row.update(
            state=state,
            # 空 state 记 0，让“state_size 非 0”严格等价于“曾有过非空 state”；
            # 否则不使用 state 的脚本（canonical({}) 长度为 2）会被误判为 state 丢失。
            state_size=len(canonical(state)) if state else 0,
            cursor=row["cursor"] if probe_error else obs.cursor,
            errors=0,
            last_error="",
            retry_at=0,
            last_ok_at=row["last_ok_at"] if probe_error else stamp.isoformat(),
            next_check=next_check,
        )
        if not unchanged:
            row["last_observation"] = data
        result = "unchanged" if unchanged else "checked"
        candidate = None
        if baseline:
            row.update(
                needs_baseline=False,
                baseline_at=stamp.isoformat(),
                baseline_fingerprint=fingerprint(obs.data),
            )
            result = "baseline"
        if probe_error:
            result = "probe_error"
        if hit and self.cooling(row):
            result = "cooldown"
        elif hit and row.get("semantic"):
            candidate = {"evidence": self.clean(evidence), "data": data, "at": stamp.isoformat()}
            row["pending_semantic"] = row.get("pending_semantic", 0) + 1
            result = "pending_semantic"
        elif hit:
            self.trigger(row, self.clean(evidence), data)
            result = "triggered"
        reason = row["last_probe_error"]
        if candidate and self.calls_today(row) >= self.cfg.max_l2_calls_per_day:
            reason = t("watch.budget")
        self.record(row, result, data, reason)
        await self.save(
            row,
            job["receipt"] if job else "",
            sample_id if not unchanged else "",
            done=job,
            candidate=candidate,
        )
        await self.deliver(row)
        if candidate:
            await self.resolve_semantic(row)

    async def admin_stop(self, key, *, cancel):
        """Allow the console to stop a watch after the creator has lost access."""
        async with self.lock(key):
            row = await self.get(key)
            if not cancel and row["status"] not in {"active", "paused", "error"}:
                raise ValueError("watch has ended")
            row.update(status="cancelled" if cancel else "paused", next_check=None)
            await self.save(row)
        self.wake.set()
        return self.public(row)

    async def update(self, key, changes, ctx, status=None):
        self.probes.access.context(ctx)
        if set(changes) - WatchItem.model_fields.keys() or status not in {
            None,
            "paused",
            "active",
            "cancelled",
        }:
            raise ValueError("invalid watch update")
        async with self.lock(key):
            row = await self.get(key, ctx=ctx)
            self.upgrade_baseline(row)
            await self.deliver(row)
            url = None
            if not changes and (
                status == "cancelled"
                or status == "paused"
                and row["status"] in {"active", "paused"}
            ):
                row.update(status=status, next_check=None)
            else:
                if row["status"] in {"fired", "cancelled", "expired"}:
                    raise ValueError("watch has ended")
                item = WatchItem.model_validate(
                    {**{k: row[k] for k in WatchItem.model_fields}, **changes}
                )
                await self.validate(item, ctx, row["workspace"], key)
                changed_probe = item.probe.model_dump() != row["probe"]
                definition = item.model_dump(mode="json")
                rebuild = changed_probe or any(
                    row[k] != definition[k] for k in ("script", "semantic")
                )
                if changed_probe or ("probe" in changes and (
                    item.probe.type in {"command", "tool"} or item.probe.type.startswith("plugin:")
                )):
                    row["approval"] = await self.authorize(item, ctx)
                if changed_probe:
                    row.pop("token_hash", None)
                    if item.probe.type == "webhook" or item.probe.type.startswith("plugin:"):
                        url = self.token(row)
                if status == "active":
                    row.update(errors=0, last_error="", retry_at=0)
                previous = row["status"]
                row.update(definition)
                row["min_interval"] = self.probes.minimum(item.probe.type, item.probe.params)
                if rebuild:
                    row.update(
                        definition_version=row["definition_version"] + 1,
                        needs_baseline=bool(row["min_interval"]),
                        baseline_at=None,
                        baseline_fingerprint=None,
                        state={},
                        state_size=0,
                        cursor="",
                        last_observation=None,
                        replay_sample=None,
                        last_result=None,
                        last_ok_at=None,
                        probe_errors=0,
                        last_probe_error="",
                        last_probe_ok_at=None,
                        timeline=[],
                        errors=0,
                        retry_at=0,
                        last_error="",
                    )
                row["status"] = status or previous
                resample = rebuild or previous != "active"
                if row["status"] != "active":
                    row["next_check"] = None
                elif row["min_interval"] and resample:
                    row["next_check"] = now().timestamp()
                elif rebuild or "schedule" in changes:
                    row["next_check"] = row.get("retry_at") or self.next_check(row)
                async with self.quota_lock:
                    if previous == "error" and row["status"] in {"active", "paused"}:
                        await self.capacity(ctx)
                    await self.save(row, reset=rebuild)
                if row["status"] == "active" and row["needs_baseline"] and resample:
                    async with self.slot():
                        await self.sample(row, ctx)
                self.wake.set()
                result = self.public(row)
                if url:
                    result["webhook_url"] = url
                return result
            await self.save(row)
        self.wake.set()
        return self.public(row)

    @staticmethod
    def accepts_hook(row):
        return row["probe"]["type"] == "webhook" or row["probe"]["type"].startswith("plugin:")

    async def reset_token(self, key):
        async with self.lock(key):
            row = await self.get(key)
            if not self.accepts_hook(row) or row["status"] not in {"active", "paused", "error"}:
                raise ValueError("no active webhook")
            url = self.token(row)
            await self.save(row)
            return {"webhook_url": url}

    async def check(
        self, key, *, obs=None, request_id="", token=None, scheduled=False, expected_version=None
    ):
        async with self.lock(key):
            row = await self.get(key)
            if token is not None:
                if not self.accepts_hook(row) or not hmac.compare_digest(
                    hashlib.sha256(token.encode()).hexdigest(), row.get("token_hash", "")
                ):
                    raise PermissionError("invalid webhook token")
                if row["probe"]["type"] != "webhook":
                    obs = None  # Plugin hooks are hints; fetch authoritative data with plugin credentials.
            if (
                expected_version is not None
                and row.get("definition_version", 1) != expected_version
            ):
                return
            stamp = now()
            if (
                row["status"] in {"active", "paused", "error"}
                and row["expires_at"] is not None
                and datetime.fromisoformat(row["expires_at"]) <= stamp
            ):
                row.update(status="expired", next_check=None)
                await self.save(row)
            pushing = token is not None or obs is not None
            if pushing and row["status"] == "active" and self.cfg.enabled:
                async with self.store.transaction() as db:
                    await self.storage.push(db, row, obs, request_id)
                self.wake.set()
            await self.deliver(row)
            if row["status"] != "active" or not self.cfg.enabled:
                return self.public(row)
            if row.get("retry_at", 0) > stamp.timestamp():
                return self.public(row)
            async with self.slot():
                if (
                    scheduled
                    and row.get("pending_semantic")
                    and self.calls_today(row) < self.cfg.max_l2_calls_per_day
                ):
                    await self.resolve_semantic(row)
                    return self.public(row)
                job = None
                if (scheduled or pushing) and not row.get("needs_baseline"):
                    job = await self.storage.first(key, "input")
                if not job and (scheduled or pushing):
                    if row["next_check"] is None or row["next_check"] > stamp.timestamp():
                        return self.public(row)
                elif not job and not row["min_interval"]:
                    raise ValueError("push probe is waiting for input")
                await self.sample(row, None, job)
                if job:
                    self.wake.set()
            return self.public(row)

    async def event(self, data, session):
        async with self.store.transaction() as db:
            await self.enqueue(db, data, session)

    async def enqueue(self, db, data, session):
        if not self.cfg.enabled or data.get("source") == "watch":
            return
        for row in await self.storage.subscriptions(db):
            probe = row["probe"]
            if probe["type"] != "event" or (
                session != row["scope"] if session else row["scope"].startswith("group:")
            ):
                continue
            if all(data.get(k) == v for k, v in probe["params"].items()):
                obs = Observation(data=data, default_triggered=True, event_id=data.get("id") or "")
                await self.storage.push(db, row, obs)
                self.wake.set()

    async def message(self, event):
        data = {
            k: getattr(event, k)
            for k in (
                "session",
                "text",
                "sender_id",
                "sender_name",
                "platform",
                "adapter",
                "group_id",
            )
        }
        await self.event(
            {**data, "source": "message", "kind": "message.received", "id": event.message_id},
            event.session,
        )

    async def plugin_push(self, kind, params, observation, session):
        if kind not in self.probes.plugins() or not self.cfg.enabled:
            return
        probe = {"type": kind, "params": params}
        async with self.store.transaction() as db:
            for row in await self.storage.subscriptions(db):
                if row["scope"] == session and row["probe"] == probe:
                    await self.storage.push(db, row, Observation.model_validate(observation))
                    self.wake.set()

    async def tick(self):
        if not self.cfg.enabled:
            return
        stamp = now()
        rows = await self.store.query(
            """SELECT id FROM records WHERE kind='watch' AND
            (json_type(data,'$.pending_hit')='object' OR json_type(data,'$.pending_alert')='object' OR
             (json_extract(data,'$.status') IN ('active','paused','error') AND
              julianday(json_extract(data,'$.expires_at'))<=julianday(?)) OR
             (json_extract(data,'$.status')='active' AND coalesce(json_extract(data,'$.retry_at'),0)<=?
              AND (json_extract(data,'$.next_check')<=? OR
                   EXISTS (SELECT 1 FROM watch_jobs WHERE watch_id=records.id AND stage='input') OR
                   (json_extract(data,'$.pending_semantic')>0 AND
                    CASE WHEN json_extract(data,'$.l2_calls_today.date')=?
                    THEN json_extract(data,'$.l2_calls_today.count') ELSE 0 END < ?))))""",
            (
                stamp.isoformat(),
                stamp.timestamp(),
                stamp.timestamp(),
                self.budget_day(),
                self.cfg.max_l2_calls_per_day,
            ),
        )

        async def scheduled(key):
            try:
                await self.check(key, scheduled=True)
            except Exception as exc:
                await self.store.activity("watch.scheduler_failed", self.clean(str(exc)), key)
            finally:
                self.running.pop(key, None)

        for row in rows:
            key = row["id"]
            if key not in self.running:
                self.running[key] = asyncio.create_task(scheduled(key))

    async def run(self):
        try:
            await self.schedule()
        finally:
            tasks = list(self.running.values())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def schedule(self):
        cleaned = 0.0
        recover_subscriptions = True
        while True:
            self.wake.clear()
            try:
                if recover_subscriptions and self.cfg.enabled:
                    for item in await self.store.with_status("watch", ("active",), limit=-1):
                        if (
                            "definition_version" not in item
                            or item.get("needs_baseline")
                            or item["probe"]["type"].startswith("plugin:")
                        ):
                            async with self.lock(item["id"]):
                                current = await self.get(item["id"])
                                if (
                                    current["status"] == "active"
                                    and current["probe"] == item["probe"]
                                ):
                                    self.upgrade_baseline(current)
                                    if current["needs_baseline"] or current["probe"][
                                        "type"
                                    ].startswith("plugin:"):
                                        current["next_check"] = max(
                                            now().timestamp(), current.get("retry_at", 0)
                                        )
                                    await self.save(current)
                    recover_subscriptions = False
                await self.tick()
                if now().timestamp() - cleaned > 86400:
                    await self.store.execute(
                        """DELETE FROM records WHERE kind='watch_seen' AND
                        (created<? OR NOT EXISTS (SELECT 1 FROM records AS w WHERE w.kind='watch' AND w.id=records.scope
                         AND json_extract(w.data,'$.status') IN ('active','paused','error')))""",
                        (now().timestamp() - 30 * 86400,),
                    )
                    cleaned = now().timestamp()
            except Exception as exc:
                await self.store.activity("watch.scheduler_failed", self.clean(str(exc)))
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=2)
            except TimeoutError:
                pass
