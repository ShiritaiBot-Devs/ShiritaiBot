"""Local prices for named API presets. All token rates are per million."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field

from shiritaibot.core import Model

# Match the preset, protocol AND its official URL. Compatible endpoints and
# subscriptions deliberately have no entry, even when they use the same model ID.
_PRESETS = {
    "openai": ("responses", "api.openai.com/v1"),
    "anthropic": ("anthropic", "api.anthropic.com/v1"),
    "gemini": ("gemini", "generativelanguage.googleapis.com/v1beta"),
    "gemini-completions": ("chat_completions", "generativelanguage.googleapis.com/v1beta/openai"),
    "xai": ("responses", "api.x.ai/v1"),
    "zai": ("chat_completions", "api.z.ai/api/paas/v4"),
    "deepseek": ("chat_completions", "api.deepseek.com"),
}
_PROVIDERS = _PRESETS.keys() - {"gemini-completions"}
MAX_BYTES = 512 * 1024

UnitPrice = Annotated[float, Field(ge=0, le=100000)]
Rates = tuple[UnitPrice, UnitPrice, UnitPrice]  # input, cache read, output


class TokenPrices(Model):
    price_input: UnitPrice = 0
    price_cached: UnitPrice = 0
    price_output: UnitPrice = 0

    @classmethod
    def from_rates(cls, rates: Rates) -> TokenPrices:
        return cls(price_input=rates[0], price_cached=rates[1], price_output=rates[2])


class Tariff(Model):
    rates: Rates
    long_context: tuple[Annotated[int, Field(gt=0)], UnitPrice, UnitPrice, UnitPrice] | None = None
    writes: Literal["5m/1h", "30m/12h"] | None = None
    us_multiplier: float = Field(default=1, ge=1, le=2)
    peak_cny: Rates | None = None

    def check(self, provider: str, model: str) -> None:
        allow_no_output = model.startswith(
            ("text-embedding-", "gemini-embedding-", "gemini-decision-")
        )
        if not self.rates[0] or not (self.rates[2] or allow_no_output):
            raise ValueError("Incomplete price")
        if (self.peak_cny is not None) != (provider == "deepseek"):
            raise ValueError("Unexpected time-of-use policy")
        if self.peak_cny and (not all(self.peak_cny) or not all(self.rates)):
            raise ValueError("Missing peak price")
        if self.long_context and (
            not self.long_context[1] or not self.long_context[3] or self.peak_cny
        ):
            raise ValueError("Invalid context price")
        if self.us_multiplier != 1 and (provider != "anthropic" or self.us_multiplier != 1.1):
            raise ValueError("Unexpected regional price")
        if self.writes and self.writes != {"openai": "30m/12h", "anthropic": "5m/1h"}.get(provider):
            raise ValueError("Unexpected cache policy")

    def fields(self, currency: str = "USD") -> dict:
        rates = self.rates
        offpeak = None
        if self.peak_cny:
            if currency == "CNY":
                rates = self.peak_cny
            # DeepSeek's published 50% discount applies to all three token types.
            offpeak = TokenPrices.from_rates((rates[0] / 2, rates[1] / 2, rates[2] / 2))
        return {
            **TokenPrices.from_rates(rates).model_dump(),
            "currency": currency if self.peak_cny else "USD",
            "price_offpeak": offpeak,
            "price_auto": True,
        }


class PriceBook(Model):
    version: Literal[1]
    updated_at: int
    checked_at: dict[str, int]
    providers: dict[
        str, dict[Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")], Tariff]
    ]

    @classmethod
    def read(cls, data: bytes | bytearray | Path) -> PriceBook:
        if isinstance(data, Path):
            with data.open("rb") as file:
                data = file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("Oversized price book")
        book = cls.model_validate_json(data, strict=True)
        if book.providers.keys() != _PROVIDERS or book.checked_at.keys() != _PROVIDERS:
            raise ValueError("Unexpected providers")
        for name, models in book.providers.items():
            if not models or not 0 < book.checked_at[name] <= book.updated_at:
                raise ValueError("Incomplete provider prices")
            for key, tariff in models.items():
                tariff.check(name, key)
        return book


try:
    BUILTIN = PriceBook.read(Path(__file__).with_name("rates.json"))
except (OSError, ValueError):
    # An incomplete installation must still support inference, manual pricing and later updates.
    BUILTIN = PriceBook(version=1, updated_at=0, checked_at={}, providers={})


def legacy_preset(data: dict) -> str:
    # The old editor stored only the generated ID (e.g. deepseek or deepseek-2).
    key = re.sub(r"-(?:[2-9]|[1-9]\d+)$", "", data.get("id", "").lower())
    return key if key in _PRESETS else ""


def official_provider(provider) -> str:
    preset = provider.preset
    if preset not in _PRESETS:
        return ""
    try:
        url = urlsplit(provider.base_url)
    except ValueError:
        return ""
    if url.scheme != "https" or url.query or url.fragment:
        return ""
    endpoint = url.netloc.lower().removesuffix(":443") + url.path.rstrip("/")
    if _PRESETS[preset] != (provider.protocol, endpoint):
        return ""
    return "gemini" if preset == "gemini-completions" else preset


def catalog(provider, book: PriceBook = BUILTIN) -> dict[str, Tariff]:
    return book.providers.get(official_provider(provider), {})


def lookup(provider, model: str, book: PriceBook = BUILTIN) -> Tariff | None:
    key = model.strip()
    if provider.preset in ("gemini", "gemini-completions"):
        key = key.removeprefix("models/")
    if provider.preset == "zai":
        key = key.lower()
    return catalog(provider, book).get(key)
