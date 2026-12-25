from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from shiritaibot.core import now
from shiritaibot.pricing.estimate import cost

TOKEN_FIELDS = ("input_tokens", "output_tokens", "cached_tokens", "total_tokens")
MAX_STATS_HOURS = 30 * 24
DEFAULT_ZONE = "Asia/Shanghai"


def owner_zone(name: str | None) -> ZoneInfo:
    """The owner's configured zone (``proactive.timezone``); invalid names fall back."""
    try:
        return ZoneInfo(name or DEFAULT_ZONE)
    except (ValueError, KeyError):
        return ZoneInfo(DEFAULT_ZONE)


async def statistics_sessions(store) -> list[str]:
    end = now().timestamp()
    rows = await store.query(
        "SELECT id AS session FROM records WHERE kind='session' AND id NOT GLOB 'background:*' "
        "UNION SELECT scope FROM records WHERE kind='usage' AND scope!='' AND created BETWEEN ? AND ? "
        "ORDER BY session",
        (end - MAX_STATS_HOURS * 3600, end),
    )
    return [row["session"] for row in rows]


@dataclass
class ModelPerformance:
    calls: int = 0
    failures: int = 0
    timed_calls: int = 0
    ttft_ms: float = 0
    generation_tokens: int = 0
    generation_seconds: float = 0

    def add(self, data: dict, output_tokens: int):
        self.calls += 1
        if data["status"] == "failed":
            self.failures += 1
            return
        if data.get("ttft_ms") is not None:
            self.timed_calls += 1
            self.ttft_ms += data["ttft_ms"]
        if data.get("generation_seconds", 0) > 0 and output_tokens > 1:
            self.generation_seconds += data["generation_seconds"]
            self.generation_tokens += output_tokens - 1

    def metrics(self):
        return {
            "error_rate": self.failures / self.calls,
            "ttft_ms": self.ttft_ms / self.timed_calls if self.timed_calls else None,
            "tps": self.generation_tokens / self.generation_seconds
            if self.generation_seconds
            else None,
        }


def tokens(usage: dict, protocol: str = "") -> dict:
    def number(key, source=None):
        value = (usage if source is None else source).get(key, 0)
        return max(0, int(value or 0))

    if "promptTokenCount" in usage or protocol == "gemini":
        incoming = number("promptTokenCount")
        outgoing = number("candidatesTokenCount") + number("thoughtsTokenCount")
        cached = number("cachedContentTokenCount")
        total = number("totalTokenCount") or incoming + outgoing
    elif (
        protocol == "anthropic"
        or "cache_read_input_tokens" in usage
        or "cache_creation_input_tokens" in usage
    ):
        cached = number("cache_read_input_tokens")
        incoming = number("input_tokens") + cached + number("cache_creation_input_tokens")
        outgoing = number("output_tokens")
        total = incoming + outgoing
    else:
        incoming = number("input_tokens") if "input_tokens" in usage else number("prompt_tokens")
        outgoing = (
            number("output_tokens") if "output_tokens" in usage else number("completion_tokens")
        )
        details = usage.get("input_tokens_details") or usage.get("prompt_tokens_details") or {}
        if "prompt_cache_hit_tokens" in usage:
            cached = number("prompt_cache_hit_tokens")
            if "prompt_tokens" not in usage and "input_tokens" not in usage:
                incoming = cached + number("prompt_cache_miss_tokens")
        else:
            cached = number("cached_tokens", details)
        total = number("total_tokens") or incoming + outgoing
    return {
        "input_tokens": incoming,
        "output_tokens": outgoing,
        "cached_tokens": cached,
        "total_tokens": total,
    }


def cache_reported(usage: dict) -> bool:
    """True when the provider actually reports prompt cache accounting.

    Providers that never populate these fields must not read as a 0% hit rate.
    """
    if not usage:
        return False
    details = usage.get("input_tokens_details") or usage.get("prompt_tokens_details") or {}
    return any(
        key in usage or key in details
        for key in (
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
            "cachedContentTokenCount",
            "cached_tokens",
            "prompt_cache_hit_tokens",
        )
    )


def record_cost(data: dict, created: float, model, counts: dict | None = None) -> float | None:
    usage = data.get("usage")
    if model is None or not usage:
        return None
    return cost(
        counts or tokens(usage, data.get("protocol", "")),
        model,
        data.get("requested_at", created),
        usage,
    )


async def subscription_usage(store, provider_id: str, zone: str | None = None) -> dict:
    end = now()
    today = (
        end.astimezone(owner_zone(zone))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .timestamp()
    )
    end_stamp = end.timestamp()
    rows = await store.query(
        "SELECT data,created FROM records WHERE kind='usage' AND created BETWEEN ? AND ? "
        "AND json_extract(data,'$.provider')=? AND json_extract(data,'$.protocol')='openai_subscription'",
        (end_stamp - 7 * 24 * 3600, end_stamp, provider_id),
    )
    usage = {
        period: dict.fromkeys(("calls", "input_tokens", "output_tokens"), 0)
        for period in ("today", "last_7_days")
    }
    for row in rows:
        data = json.loads(row["data"])
        counts = tokens(data.get("usage") or {})
        periods = ("today", "last_7_days") if row["created"] >= today else ("last_7_days",)
        for period in periods:
            usage[period]["calls"] += 1
            usage[period]["input_tokens"] += counts["input_tokens"]
            usage[period]["output_tokens"] += counts["output_tokens"]
    return usage


async def statistics(
    store,
    hours: int,
    end: datetime | None = None,
    models=(),
    *,
    session: str | None = None,
    zone: str | None = None,
):
    """None includes all sessions, and the empty scope selects unattributed calls."""
    tz = owner_zone(zone)
    end_at = end or now()
    end_stamp = end_at.timestamp()
    start = end_stamp - hours * 3600
    bucket_hours = 24 if hours > 7 * 24 else 1
    seconds = bucket_hours * 3600
    # Daily buckets start at the owner's local midnight. The offset is taken at the end of
    # the window, so days before a DST change in the window are off by that hour.
    utc_offset = tz.utcoffset(end_at.astimezone(tz).replace(tzinfo=None))
    offset = int(utc_offset.total_seconds()) if bucket_hours == 24 and utc_offset else 0
    first = int((start + offset) // seconds)
    last = int((end_stamp + offset) // seconds)
    fields = [
        "input_tokens",
        "output_tokens",
        "cached_tokens",
        "total_tokens",
        "llm_calls",
        "incoming_messages",
        "outgoing_messages",
        "messages",
        "failed_turns",
    ]
    buckets = [
        {
            "hour": datetime.fromtimestamp(bucket * seconds - offset, timezone.utc).isoformat(),
            **dict.fromkeys(fields, 0),
            "models": {},
            "model_performance": {},
        }
        for bucket in range(first, last + 1)
    ]
    args = (start, end_stamp) if session is None else (start, end_stamp, session)
    rows = await store.query(
        "SELECT kind,data,created FROM records WHERE kind IN ('usage','turn') AND created BETWEEN ? AND ?"
        + (" AND scope=?" if session is not None else ""),
        args,
    )
    configured = {model.id: model for model in models}
    per_model: dict[str, dict] = {}
    speech_calls = speech_failures = 0
    speech_seconds = 0.0
    speech_costs: dict[str, float] = {}
    eligible_cached_tokens = 0
    eligible_input_tokens = 0
    for row in rows:
        bucket = buckets[int((row["created"] + offset) // seconds) - first]
        data = json.loads(row["data"])
        if row["kind"] == "usage":
            if data.get("kind") == "stt":
                speech_calls += 1
                speech_failures += data["status"] == "failed"
                if data["status"] == "ok":
                    speech_seconds += data["duration_seconds"]
                    currency = data["currency"]
                    speech_costs[currency] = speech_costs.get(currency, 0) + data["cost"]
                continue
            bucket["llm_calls"] += 1
            name = str(data.get("model") or "")
            entry = per_model.setdefault(
                name,
                {"model": name, "llm_calls": 0, "cost": None, **dict.fromkeys(TOKEN_FIELDS, 0)},
            )
            entry["llm_calls"] += 1
            if data.get("model_label"):
                entry["model_label"] = data["model_label"]
            counted = tokens(data.get("usage") or {}, data.get("protocol", ""))
            price = record_cost(data, row["created"], configured.get(name), counted)
            if price is not None:
                entry["cost"] = (entry["cost"] or 0) + price
            if data.get("protocol") != "systemone" and data.get("route") != "light":
                eligible_cached_tokens += counted["cached_tokens"]
                eligible_input_tokens += counted["input_tokens"]
            # Legacy success-only records cannot establish the historical error rate.
            if data.get("status") in {"ok", "failed"}:
                performance = bucket["model_performance"].setdefault(name, ModelPerformance())
                performance.add(data, counted["output_tokens"])
            for key, value in counted.items():
                bucket[key] += value
                entry[key] += value
            bucket["models"][name] = bucket["models"].get(name, 0) + counted["total_tokens"]
        elif data.get("status") == "failed":
            bucket["failed_turns"] += 1
    for bucket in buckets:
        bucket["model_performance"] = {
            name: performance.metrics() for name, performance in bucket["model_performance"].items()
        }
    rows = await store.query(
        "SELECT CAST((created + ?) / ? AS INTEGER) AS bucket, "
        "json_extract(data,'$.role') AS role, count(*) AS count "
        "FROM messages WHERE created BETWEEN ? AND ? AND turn!='handoff' "
        "AND json_extract(data,'$.role') IN ('user','assistant') "
        "AND coalesce(json_array_length(data,'$.tool_calls'),0)=0"
        + (" AND session=?" if session is not None else "")
        + " GROUP BY bucket,role",
        (offset, seconds, *args),
    )
    for row in rows:
        bucket = buckets[row["bucket"] - first]
        bucket["incoming_messages" if row["role"] == "user" else "outgoing_messages"] += row[
            "count"
        ]
        bucket["messages"] += row["count"]
    costs: dict[str, float] = {}
    for entry in per_model.values():
        model = configured.get(entry["model"])
        price = entry["cost"]
        currency = model.currency if model is not None and price is not None else None
        entry["currency"] = currency
        entry["cache_hit_rate"] = (
            entry["cached_tokens"] / entry["input_tokens"] if entry["input_tokens"] else None
        )
        if price is not None and currency is not None:
            costs[currency] = costs.get(currency, 0) + price
    return {
        "hours": hours,
        "bucket_hours": bucket_hours,
        "timezone": tz.key,
        "buckets": buckets,
        "start": datetime.fromtimestamp(start, timezone.utc).isoformat(),
        "end": datetime.fromtimestamp(end_stamp, timezone.utc).isoformat(),
        "totals": {
            **{key: sum(bucket[key] for bucket in buckets) for key in fields},
            "cache_hit_rate": eligible_cached_tokens / eligible_input_tokens if eligible_input_tokens else None,
        },
        "models": sorted(per_model.values(), key=lambda row: (-row["total_tokens"], row["model"])),
        "costs": costs,
        "speech": {"calls": speech_calls, "failures": speech_failures, "seconds": speech_seconds, "costs": speech_costs},
    }
