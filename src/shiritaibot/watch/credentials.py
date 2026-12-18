"""Host-only Bearer credentials for a single persistent watch."""

import asyncio
import re
from typing import Never

import aiohttp
import httpx
from pydantic import Field, field_validator

from shiritaibot.core import Model, fingerprint, now, uid
from shiritaibot.watch.models import Observation

REFERENCE = re.compile(r"secret:([a-zA-Z0-9_-]{1,80})")
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def dns_name(name: str) -> str:
    labels = name.lower().split(".")
    if (
        not name.isascii()
        or len(name) > 253
        or len(labels) < 2
        or not all(LABEL.fullmatch(label) for label in labels)
        or not labels[-1].isalpha()
    ):
        raise ValueError("expected an exact DNS name")
    return name.lower()


class WatchGrant(Model):
    hosts: list[str] = Field(max_length=64)

    @field_validator("hosts")
    @classmethod
    def normalize(cls, hosts):
        return sorted({dns_name(host) for host in hosts})


async def set_grant(store, watch_id, name, grant: WatchGrant):
    row = await store.get("watch", watch_id)
    if not row or not REFERENCE.fullmatch("secret:" + name):
        raise KeyError
    key = fingerprint([watch_id, name])
    if not grant.hosts:
        await store.delete("watch_grant", key)
        return
    if not await store.get("secret", name):
        raise KeyError
    await store.put(
        "watch_grant",
        key,
        {
            "watch_id": watch_id,
            "secret_id": name,
            "hosts": grant.hosts,
            "user_id": row.get("user_id", ""),
        },
        row["scope"],
    )


class Credential:
    def __init__(self, app, ctx, watch_id, params):
        self.app, self.ctx, self.watch_id = app, ctx, watch_id
        self.params = params.copy()
        ref = params.get("secret_ref")
        match = REFERENCE.fullmatch(ref) if isinstance(ref, str) else None
        self.name = match[1] if match else ""
        self.host = ""
        self.version = None

    async def audit(self, phase, reason=""):
        await self.app.store.put(
            "watch_secret_audit",
            uid(),
            {
                "timestamp": now().isoformat(),
                "watch_id": self.watch_id,
                "session": self.ctx.session,
                "actor": self.ctx.actor,
                "user_id": self.ctx.user_id,
                "secret_id": self.name,
                "version": self.version,
                "host": self.host,
                "phase": phase,
                "result": "deny" if reason else "allow",
                "reason": reason,
            },
            self.watch_id,
        )

    async def deny(self, phase, reason) -> Never:
        await self.audit(phase, reason)
        raise ValueError(f"watch credential denied ({reason})")

    def destination(self):
        raw = self.params.get("url")
        if not isinstance(raw, str) or re.search(r"[\x00-\x20\x7f\\#]", raw):
            raise ValueError
        authority = re.match(r"https://([^/?]+)", raw, re.I | re.ASCII)
        if not authority:
            raise ValueError
        self.host = dns_name(authority[1].removesuffix(":443"))
        url = httpx.URL(raw)
        if url.raw_host.decode() != self.host or url.userinfo or url.port not in (None, 443):
            raise ValueError
        return url

    async def authorize(self, phase):
        try:
            url = self.destination()
        except (ValueError, httpx.InvalidURL):
            url = None
        if not self.name:
            await self.deny(phase, "invalid_reference")
        if url is None:
            await self.deny(phase, "invalid_destination")
        if (
            self.params.get("headers")
            or self.params.get("allow_hosts")
            or self.params.get("method", "GET") not in ("GET", "HEAD")
        ):
            await self.deny(phase, "unsupported_options")
        grant = await self.app.store.get("watch_grant", fingerprint([self.watch_id, self.name]))
        if (
            not grant
            or not self.watch_id
            or grant["scope"] != self.ctx.session
            or grant["user_id"] != self.ctx.user_id
        ):
            await self.deny(phase, "unauthorized")
        if self.host not in grant["hosts"]:
            await self.deny(phase, "host_not_allowed")
        row = await self.app.store.get("secret", self.name)
        if not row:
            await self.deny(phase, "missing_secret")
        cipher = row.get("cipher", "")
        self.version = fingerprint(cipher)
        return url, cipher

    async def resolve(self, phase):
        url, cipher = await self.authorize(phase)
        try:
            token = self.app.vault.cipher.decrypt(cipher.encode()).decode("ascii")
        except Exception:
            token = ""
        if not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
            del token
            await self.deny(phase, "invalid_secret")
        await self.audit(phase)
        return url, token

    async def observe(self, addresses):
        url, _ = await self.authorize("preflight")
        try:
            async with asyncio.timeout(8):
                ips = await addresses(url, {}, False)
        except Exception:
            ips = []
        if not ips:
            await self.deny("preflight", "destination_unavailable")
        deadline = asyncio.get_running_loop().time() + 12
        for ip in sorted(ips, key=lambda ip: ip.version != 4):
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            status = await self.send(ip, remaining)
            if status is None:
                continue
            if not status:
                break
            if 300 <= status < 400:
                await self.deny("response", "redirect_blocked")
            return Observation(data={"status": status})
        await self.deny("response", "network_error")

    async def send(self, ip, remaining):
        url, token = await self.resolve("resolve")
        await self.audit("inject")
        try:
            # Never expose response headers, cookies, reason, ETag or body to the worker.
            async with aiohttp.ClientSession(
                trust_env=False,
                auto_decompress=False,
                cookie_jar=aiohttp.DummyCookieJar(),
                timeout=aiohttp.ClientTimeout(total=min(6, remaining)),
            ) as client:
                async with client.request(
                    self.params.get("method", "GET"),
                    str(url.copy_with(host=str(ip))),
                    server_hostname=self.host,
                    allow_redirects=False,
                    headers={"Host": self.host, "Authorization": "Bearer " + token},
                ) as response:
                    status = response.status
        except aiohttp.ClientConnectorError:
            return None
        except Exception:
            return 0
        return status
