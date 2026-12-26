"""One explicit desktop handoff. Never give the browser arbitrary commands."""

from __future__ import annotations

import asyncio
import os
import sys
from contextlib import suppress

import httpx

from shiritaibot.watch.probes import public_addresses

from .plan import Halt


async def check_destination(address: str):
    url = httpx.URL(address)
    # This path only requests a navigation in the owner's existing browser.
    # Proxy DNS can map public *names* to synthetic IPs. Never pass that
    # exception to an HTTP client or the isolated browser. No IP literals.
    names = os.getenv("SHIRITAIBOT_CUA_FAKE_IP_HOSTS", "").split(",")
    if url.raw_path == b"/" and not url.fragment:
        names.append(url.raw_host.decode())
    try:
        async with asyncio.timeout(4):
            await public_addresses(url, {"allow_hosts": names}, False)
    except (ValueError, OSError) as exc:
        raise Halt("address") from exc


async def launch(address: str):
    """Report acceptance by the system handler only. Never retry on timeout."""
    try:
        if sys.platform == "win32":
            await asyncio.to_thread(getattr(os, "startfile"), address)
            return
        if sys.platform == "linux":
            command = ["/usr/bin/gio", "open"]
        elif sys.platform == "darwin":
            command = ["/usr/bin/open"]
        else:
            raise Halt("display")
        proc = await asyncio.create_subprocess_exec(
            *command,
            address,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(5):
                if await proc.wait():
                    raise Halt("launch")
        finally:
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
    except OSError as exc:
        raise Halt("launch") from exc
