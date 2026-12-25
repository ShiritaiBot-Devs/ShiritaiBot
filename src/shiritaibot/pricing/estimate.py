"""Calculate one request locally. No I/O or access to the live price cache."""

from __future__ import annotations

from typing import TYPE_CHECKING

from shiritaibot.core import now
from shiritaibot.pricing import deepseek

if TYPE_CHECKING:
    from shiritaibot.config import ModelConfig


def _write_premium(policy: str | None, usage: dict, uncached: int, ttl: str) -> float:
    """Writes count as inputs. Add only the premium in input-token equivalents."""
    if policy == "5m/1h":
        writes = min(uncached, max(0, int(usage.get("cache_creation_input_tokens") or 0)))
        detail = usage.get("cache_creation") or {}
        extended = min(writes, max(0, int(detail.get("ephemeral_1h_input_tokens") or 0)))
        if not detail and ttl == "1h":
            extended = writes
        return (writes - extended) * 0.25 + extended
    if policy == "30m/12h":
        details = usage.get("input_tokens_details") or {}
        writes = details.get("cache_write_tokens_details") or {}
        extended = min(uncached, max(0, int(writes.get("ttl_12h_tokens") or 0)))
        short = min(uncached - extended, max(0, int(writes.get("ttl_30m_tokens") or 0)))
        return short * 0.25 + extended * 1.5
    return 0


def cost(
    counts: dict,
    model: ModelConfig | None,
    timestamp: float | None = None,
    usage: dict | None = None,
) -> float | None:
    """Estimate one request at its own time and input tier, before grouping."""
    if model is None:
        return None
    prices = model
    if model.price_offpeak is not None:
        if not deepseek.is_peak(now().timestamp() if timestamp is None else timestamp):
            prices = model.price_offpeak
    price, read, output = prices.price_input, prices.price_cached, prices.price_output
    if not (price or read or output):
        return None
    cached = min(counts["cached_tokens"], counts["input_tokens"])
    uncached = counts["input_tokens"] - cached
    factor = 1.0
    premium = 0.0
    if model.price_auto and (tariff := model._tariff):
        tier = tariff.long_context
        if tier and counts["input_tokens"] >= tier[0]:
            _, price, read, output = tier
        premium = _write_premium(tariff.writes, usage or {}, uncached, model.cache_ttl)
        if model.extra_body.get("inference_geo") == "us":
            factor = tariff.us_multiplier
    amount = (
        (uncached + premium) * price + cached * (read or price) + counts["output_tokens"] * output
    )
    return amount * factor / 1_000_000
