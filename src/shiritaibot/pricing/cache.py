"""Refresh a per-installation price book without blocking model requests."""

import asyncio
import time
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from shiritaibot.core.logs import get_logger
from shiritaibot.i18n import Text
from shiritaibot.pricing import BUILTIN, MAX_BYTES, PriceBook

URL = "https://fallaxaura.com/api/shiritaibot/pricing/v1"
DAY = 24 * 60 * 60
log = get_logger("ShiritaiBot")


def _validate(data: bytes | bytearray | Path, previous: PriceBook) -> PriceBook:
    """Retain past aliases and tolerate individual sources lagging behind the rest."""
    book = PriceBook.read(data)
    if not previous.updated_at <= book.updated_at <= time.time() + 300:
        raise ValueError("Out-of-order price book")
    for name, models in book.providers.items():
        stamp = book.checked_at[name]
        last = previous.checked_at.get(name, 0)
        old = previous.providers.get(name, {})
        if stamp < last:
            book.providers[name] = old
            book.checked_at[name] = last
        else:
            if stamp == last and any(old[k] != models[k] for k in old.keys() & models.keys()):
                raise ValueError("Conflicting price revision")
            book.providers[name] = old | models
    return book


class PriceCache:
    def __init__(self, home: Path):
        self.path = home / "cache" / "model-pricing-v1.json"
        self.book = BUILTIN
        self.enabled = asyncio.Event()
        self.next_check = 0.0

    def load(self) -> None:
        try:
            self.book = _validate(self.path, BUILTIN)
            self.next_check = min(time.time(), self.path.stat().st_mtime) + DAY
        except (ValueError, OSError):
            # An empty or damaged cache never prevents offline startup.
            pass

    def _store(self, book: PriceBook) -> None:
        data = book.model_dump_json(exclude_defaults=True).encode()
        if len(data) > MAX_BYTES:
            raise ValueError("Oversized price book")
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self.path.parent, delete_on_close=False) as f:
            f.write(data)
            f.close()
            Path(f.name).replace(self.path)

    async def refresh(self) -> bool:
        # No provider credentials, model identifiers, or user data leave the installation.
        data = bytearray()
        async with asyncio.timeout(20), httpx.AsyncClient(timeout=10) as client:
            async with client.stream("GET", URL) as response:
                response.raise_for_status()
                if response.status_code != 200 or not response.headers.get(
                    "content-type", ""
                ).startswith("application/json"):
                    raise ValueError("Invalid price response")
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > MAX_BYTES:
                        raise ValueError("Oversized price book")
        book = _validate(data, self.book)
        changed = book.providers != self.book.providers or book.checked_at != self.book.checked_at
        await asyncio.to_thread(self._store, book)
        self.book = book
        return changed

    async def watch(self, on_change: Callable[[], None]) -> None:
        while True:
            await asyncio.sleep(max(0, self.next_check - time.time()))
            # Settings can change again before a woken task resumes.
            while not self.enabled.is_set():
                await self.enabled.wait()
            self.next_check = time.time() + DAY
            try:
                if await self.refresh():
                    on_change()
            except (OSError, ValueError, httpx.HTTPError, httpx.InvalidURL) as error:
                log.warning(Text("app.log.pricingUnavailable", error=type(error).__name__))
