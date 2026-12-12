"""Persistent session-owned watches. Per-watch locks serialize sampling, edits and delivery."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import unicodedata
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from weakref import WeakValueDictionary
from zoneinfo import ZoneInfo

from croniter import croniter
from pydantic import Field, StrictBool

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
        self.slots = asyncio.Semaphore(self.cfg.concurrency)
        self.wake = asyncio.Event()
        self.incoming = asyncio.Queue(maxsize=1024)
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
            if k not in {"token_hash", "approval", "pending_hit", "replay_sample", "tool_policy"}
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

    async def list(self, session=None):
        return [self.public(r) for r in await self.store.list("watch", session, limit=-1)]

    async def get(self, key, session=None):
        row = await self.store.get("watch", key)
        if row is None or session is not None and row["scope"] != session:
            raise KeyError("watch not found")
        return row

    async def save(self, row, *receipts):
        receipts = [r for r in receipts if r]
        if not receipts:
            await self.store.put("watch", row["id"], row, row["scope"])
            return
        # Record idempotency receipts even for events that did not trigger.
        stamp = now().timestamp()
        async with self.store.lock:
            db = self.store.db
            try:
                await db.execute(
                    "UPDATE records SET data=?, updated=? WHERE kind='watch' AND id=?",
                    (canonical(row), stamp, row["id"]),
                )
                await db.executemany(
                    "INSERT INTO records VALUES('watch_seen',?,?,?,?,?)",
                    [(r, row["id"], "{}", stamp, stamp) for r in receipts],
                )
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        self.store.bus.emit({"kind": "watch", "id": row["id"]})

    def ctx(self, row):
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

    def owner(self, ctx):
        if (
            not self.cfg.enabled
            or (
                not self.app.permissions.full_access(ctx)
                and (not ctx.owner or ctx.background or ctx.subagent_run or ctx.routine_event)
            )
            or not self.app.config.value.adapter_context_valid(ctx)
        ):
            raise PublicError("watch.ownerOnly")

    async def validate(self, item, ctx, bound_workspace=None):
        self.owner(ctx)
        workspace = session_dir(self.app.home, "workspaces", ctx.session)
        if bound_workspace:
            workspace = Path(bound_workspace)
        elif ctx.session.startswith("web:"):
            selected = await self.store.get("web_workspace", ctx.session)
            if selected:
                workspace = Path(selected["path"])
        with stage("probe_error"):
            await self.probes.validate(item.probe, ctx, workspace)
        with stage("script_error"):
            sandbox.parse(item.script)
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
        full = self.app.permissions.full_access(ctx)
        if probe.type == "command":
            shell = self.app.registry.tools["shell"]
            await self.app.permissions.check(
                replace(ctx, require_manual_approval=True),
                shell,
                {
                    "watch": probe.model_dump(),
                    "instructions": item.instructions,
                    "command": command_description(probe.params),
                },
            )
            signature = fingerprint(probe.model_dump())
        elif probe.type == "tool":
            target = self.probes.target(probe.params, ctx)
            args = probe.params.get("arguments", {})
            await self.app.permissions.check(ctx, target, args)
            signature = self.app.registry.watch_fingerprint(ctx, target, args)
        else:
            return None
        return {"hash": signature, "at": now().isoformat(), **({"full_access": True} if full else {})}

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
            "cursor": "",
            "last_checked_at": None,
            "last_ok_at": None,
            "last_evidence": None,
            "fires": 0,
            "last_fired_at": None,
            "l2_calls_today": {},
            "errors": 0,
            "last_error": "",
            "approval": approval,
            "pending_hit": None,
            "next_check": None,
        }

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
                async with self.slots:
                    await self.sample(row, ctx)
        self.wake.set()
        return {"watch_id": row["id"], **self.public(row), **({"webhook_url": url} if url else {})}

    async def semantic(self, row, evidence, persist):
        if not row.get("semantic"):
            return None
        day = (
            now().astimezone(ZoneInfo(self.app.config.value.proactive.timezone)).date().isoformat()
        )
        budget = row["l2_calls_today"]
        count = budget.get("count", 0) if budget.get("date") == day else 0
        if count >= self.cfg.max_l2_calls_per_day:
            return Verdict(matched=False, confidence=0, reason=t("watch.budget"))
        row["l2_calls_today"] = {"date": day, "count": count + 1}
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
        self.owner(ctx)
        if stored is not None:
            with stage("script_error"):
                sandbox.parse(item.script)
            workspace = stored["workspace"]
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
                    stored.get("replay_sample")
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
        row = stored if stored is not None else self.initial(item, ctx, approval, workspace)
        async with self.slots:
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
            needs_semantic = bool(eligible and item.semantic and mode == "replay")
        return {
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
            verdict is None
            or verdict.matched
            and verdict.confidence >= row["semantic"]["min_confidence"]
        )

    def pending(self, row, kind, payload):
        row["pending_hit"] = ExternalEvent(
            source="watch",
            kind=kind,
            dedup_key=f"{row['id']}:{uid()}",
            title=row["title"],
            urgency=row["urgency"],
            payload={"watch_id": row["id"], **payload},
        ).model_dump(mode="json")

    async def deliver(self, row):
        if row["pending_hit"]:
            await self.app.proactive.emit(
                ExternalEvent.model_validate(row["pending_hit"]),
                routine_session=row["scope"],
                routine_actor=row["actor"],
            )
            row["pending_hit"] = None
            await self.save(row)

    async def sample(self, row, ctx, obs=None, request_id=""):
        self.upgrade_baseline(row)
        stamp = now()
        if row["expires_at"] is not None and datetime.fromisoformat(row["expires_at"]) <= stamp:
            row.update(status="expired", next_check=None)
            await self.save(row)
        if row["status"] != "active":
            return
        receipt = fingerprint([row["id"], "request", request_id]) if request_id else ""
        if receipt and await self.store.get("watch_seen", receipt) is not None:
            return
        row["last_checked_at"] = stamp.isoformat()
        try:
            ctx = self.app.permissions.context(ctx)
            self.owner(ctx)
            if ctx.session.startswith(("private:", "group:")) and not any(
                a.enabled
                and (ctx.full_access or a.owner_id == ctx.actor)
                and (
                    ctx.session == a.session(ctx.actor, group=False)
                    or ctx.group
                    and ctx.session in {a.session(g, group=True) for g in a.groups}
                )
                for a in self.app.config.value.adapters
            ):
                raise PublicError("watch.ownerOnly")
            baseline = row["needs_baseline"]
            if baseline:
                obs = await self.probes.observe({**row, "cursor": ""}, ctx)
            elif obs is None:
                obs = await self.probes.observe(row, ctx)
            if baseline:
                self.validate_baseline(row, obs)
            identity = obs.event_id or (
                obs.cursor if row["probe"]["type"].startswith("plugin:") else ""
            )
            sample_id = (
                fingerprint([row["id"], row["probe"], "sample", identity]) if identity else ""
            )
            seen = bool(sample_id and await self.store.get("watch_seen", sample_id) is not None)
            unchanged = obs.unchanged or (seen and not baseline)
            state = row["state"]
            evidence = None
            hit = False
            if not unchanged:
                row["replay_sample"] = self.replay_sample(obs, None if baseline else state)
                hit, state, evidence = await sandbox.evaluate(
                    row["script"], obs.data, state, obs.default_triggered, self.cfg
                )
                if baseline and (not row["fire_on_initial"] or seen):
                    hit = False
            last = row["last_fired_at"]
            if (
                hit
                and last
                and (stamp - datetime.fromisoformat(last)).total_seconds() < row["cooldown"]
            ):
                hit = False
            verdict = await self.semantic(row, evidence, True) if hit else None
            next_check = self.next_check(row)
        except Exception as exc:
            row["errors"] += 1
            row["last_error"] = self.clean(str(exc) or type(exc).__name__)
            base = (row.get("schedule") or {}).get("interval") or row.get("min_interval") or 30
            row["retry_at"] = stamp.timestamp() + min(1800, base * 2 ** min(12, row["errors"]))
            if row["next_check"] is not None:
                row["next_check"] = row["retry_at"]
            if row["errors"] >= self.cfg.max_errors:
                row.update(status="error", next_check=None)
                self.pending(row, "watch.failed", {"evidence": row["last_error"]})
            await self.save(row)
            await self.deliver(row)
            return
        row.update(
            state=state,
            cursor=obs.cursor,
            errors=0,
            last_error="",
            retry_at=0,
            last_ok_at=stamp.isoformat(),
            next_check=next_check,
        )
        if not unchanged:
            row["last_observation"] = self.clean(obs.data)
        row["last_result"] = "unchanged" if unchanged else "checked"
        if baseline:
            row.update(
                needs_baseline=False,
                baseline_at=stamp.isoformat(),
                baseline_fingerprint=fingerprint(obs.data),
                last_result="baseline",
            )
        if self.matched(row, hit, verdict):
            row["last_result"] = "triggered"
            row["fires"] += 1
            row.update(last_evidence=self.clean(evidence), last_fired_at=stamp.isoformat())
            if row["repeat"] == "once" or row["max_fires"] and row["fires"] >= row["max_fires"]:
                row.update(status="fired", next_check=None)
            self.pending(
                row,
                "watch.triggered",
                {
                    "instructions": row["instructions"],
                    "notify": row["notify"],
                    "evidence": row["last_evidence"],
                    "data": self.clean(obs.data),
                    "semantic": self.clean(verdict.reason) if verdict else "",
                },
            )
        await self.save(row, receipt, sample_id if not unchanged and not seen else "")
        await self.deliver(row)

    async def update(self, key, changes, ctx, status=None):
        self.owner(ctx)
        if set(changes) - WatchItem.model_fields.keys() or status not in {
            None,
            "paused",
            "active",
            "cancelled",
        }:
            raise ValueError("invalid watch update")
        async with self.lock(key):
            row = await self.get(key, ctx.session)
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
                await self.validate(item, ctx, row["workspace"])
                changed_probe = item.probe.model_dump() != row["probe"]
                definition = item.model_dump(mode="json")
                rebuild = changed_probe or any(
                    row[k] != definition[k] for k in ("script", "semantic")
                )
                if changed_probe or ("probe" in changes and item.probe.type in {"command", "tool"}):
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
                        cursor="",
                        last_observation=None,
                        replay_sample=None,
                        last_result=None,
                        last_ok_at=None,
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
                    await self.save(row)
                if row["status"] == "active" and row["needs_baseline"] and resample:
                    async with self.slots:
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
            await self.deliver(row)
            stamp = now()
            if (
                row["status"] in {"active", "paused", "error"}
                and row["expires_at"] is not None
                and datetime.fromisoformat(row["expires_at"]) <= stamp
            ):
                row.update(status="expired", next_check=None)
                await self.save(row)
            if row["status"] != "active" or not self.cfg.enabled:
                return self.public(row)
            if scheduled and (row["next_check"] is None or row["next_check"] > stamp.timestamp()):
                return
            if (
                not scheduled
                and obs is None
                and not self.probes.minimum(row["probe"]["type"], row["probe"]["params"])
            ):
                raise ValueError("push probe is waiting for input")
            if row.get("retry_at", 0) > stamp.timestamp():
                if token is not None:
                    raise ValueError("watch is backing off")
                return self.public(row)
            async with self.slots:
                await self.sample(row, self.ctx(row), obs, request_id)
            return self.public(row)

    async def event(self, data, session):
        if not self.cfg.enabled or data.get("source") == "watch":
            return
        for row in await self.store.with_status("watch", ("active",), limit=-1):
            probe = row["probe"]
            if probe["type"] != "event" or (
                session != row["scope"] if session else row["scope"].startswith("group:")
            ):
                continue
            if all(data.get(k) == v for k, v in probe["params"].items()):
                await self.check(
                    row["id"],
                    obs=Observation(data=data, default_triggered=True, event_id=data.get("id", "")),
                    expected_version=row.get("definition_version", 1),
                )

    def enqueue(self, data, scope):
        if self.cfg.enabled:
            try:
                self.incoming.put_nowait((data, scope))
            except asyncio.QueueFull:
                from shiritaibot.core.logs import get_logger

                get_logger("watch").warning("watch.queueFull")

    async def consume(self):
        while True:
            data, scope = await self.incoming.get()
            try:
                await self.event(data, scope)
            except Exception as exc:
                await self.store.activity("watch.ingress_failed", self.clean(str(exc)))

    def message(self, event):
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
        self.enqueue(
            {**data, "source": "message", "kind": "message.received", "id": event.message_id},
            event.session,
        )

    async def plugin_push(self, kind, params, observation, session):
        if kind not in self.probes.plugins() or not self.cfg.enabled:
            return
        probe = {"type": kind, "params": params}
        for row in await self.store.with_status("watch", ("active",), scope=session, limit=-1):
            if row["probe"] == probe:
                await self.check(
                    row["id"],
                    obs=Observation.model_validate(observation),
                    expected_version=row.get("definition_version", 1),
                )

    async def tick(self):
        if not self.cfg.enabled:
            return
        stamp = now()
        rows = await self.store.query(
            """SELECT id FROM records WHERE kind='watch' AND
            (json_type(data,'$.pending_hit')='object' OR
             (json_extract(data,'$.status') IN ('active','paused','error') AND
              (julianday(json_extract(data,'$.expires_at'))<=julianday('now') OR
               json_extract(data,'$.next_check')<=?)))""",
            (stamp.timestamp(),),
        )

        async def scheduled(key):
            try:
                await self.check(key, scheduled=True)
            except Exception as exc:
                await self.store.activity("watch.scheduler_failed", self.clean(str(exc)), key)

        async with asyncio.TaskGroup() as group:
            for row in rows:
                group.create_task(scheduled(row["id"]))

    async def run(self):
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
                    await self.store.execute("""DELETE FROM records WHERE kind='watch_seen' AND
                        NOT EXISTS (SELECT 1 FROM records AS w WHERE w.kind='watch' AND w.id=records.scope
                         AND json_extract(w.data,'$.status') IN ('active','paused','error'))""")
                    cleaned = now().timestamp()
            except Exception as exc:
                await self.store.activity("watch.scheduler_failed", self.clean(str(exc)))
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=2)
            except TimeoutError:
                pass
