from __future__ import annotations

import asyncio
import importlib.util
import ipaddress
import json
import os
import socket
import stat
from pathlib import Path

import httpx
import psutil
from jsonschema import Draft202012Validator, ValidationError

from shiritaibot.auth.guards import FileAccess
from shiritaibot.auth.watch import WatchAccess
from shiritaibot.core import Context
from shiritaibot.core.process import run_process
from shiritaibot.tools import schema
from shiritaibot.watch.credentials import Credential
from shiritaibot.watch.models import Observation

STRING = {"type": "string", "minLength": 1}
POSITIVE = {"type": "integer", "minimum": 1}
FAKE_IP_RANGES = (ipaddress.ip_network("198.18.0.0/15"), ipaddress.ip_network("2001:2::/48"))


def http_encodings() -> frozenset[str]:
    """Content-Encodings httpx can decode with the installed optional backends."""
    encodings = {"identity", "gzip", "deflate", "x-gzip"}
    if importlib.util.find_spec("brotli") or importlib.util.find_spec("brotlicffi"):
        encodings.add("br")
    return frozenset(encodings)
COMMAND_JSON_LIMIT = 262144
SCHEMAS = {
    "process": {
        **schema({"pid": POSITIVE, "name": STRING, "cmdline_contains": STRING}),
        "oneOf": [{"required": ["pid"]}, {"required": ["name"]}],
    },
    "file": schema({"path": STRING, "mode": {"enum": ["exists", "mtime", "tail"]}}, ["path"]),
    "command": {
        **schema(
            {
                "command": STRING,
                "argv": {
                    "type": "array",
                    "minItems": 1,
                    "prefixItems": [STRING],
                    "items": {"type": "string"},
                },
                "cwd": STRING,
                "timeout": {**POSITIVE, "maximum": 60},
                "parse": {"enum": ["json"]},
            }
        ),
        "oneOf": [{"required": ["command"]}, {"required": ["argv"]}],
    },
    "http": schema(
        {
            "url": STRING,
            "secret_ref": {
                "type": "string",
                "description": "secret:NAME, requires a grant for this existing watch. HTTPS Bearer, status only.",
            },
            "method": {"enum": ["GET", "HEAD"]},
            "allow_hosts": {
                "type": "array",
                "items": STRING,
                "uniqueItems": True,
                "description": "Exact DNS names allowed to resolve to Clash fake IPs in 198.18.0.0/15 or 2001:2::/48.",
            },
            "headers": {"type": "object", "additionalProperties": {"type": "string"}},
        },
        ["url"],
    ),
    "tool": schema({"tool_name": STRING, "arguments": {"type": "object"}}, ["tool_name"]),
    "event": schema({"source": STRING, "kind": STRING, "sender_id": STRING}),
    "webhook": schema({}),
}
INTERVALS = {
    "process": 10,
    "file": 10,
    "command": 30,
    "http": 60,
    "tool": 60,
    "event": 0,
    "webhook": 0,
}


def process(params, cursor):
    matches = []
    birth = cursor
    pid = params.get("pid")
    try:
        candidates = [psutil.Process(pid)] if pid else psutil.process_iter()
        for p in candidates:
            try:
                if pid:
                    created = str(p.create_time())
                    if birth and created != birth:
                        break
                    birth = created
                elif p.name().casefold() != params["name"].casefold():
                    continue
                if params.get("cmdline_contains") and params["cmdline_contains"] not in " ".join(
                    p.cmdline()
                ):
                    continue
                if p.status() != psutil.STATUS_ZOMBIE:
                    matches.append(p.pid)
            except psutil.NoSuchProcess:
                continue
    except psutil.NoSuchProcess:
        pass
    return Observation(
        data={"alive": bool(matches), "count": len(matches), "pids": matches},
        default_triggered=not matches,
        cursor=birth,
    )


def local_path(value, workspace, home: Path, access: FileAccess = FileAccess()):
    return access.probe_path(value, workspace, home)


def file(params, cursor, workspace, home: Path, access: FileAccess = FileAccess()):
    path = local_path(params["path"], workspace, home, access)
    mode = params.get("mode", "exists")
    previous = json.loads(cursor) if cursor else {}
    try:
        info = path.stat()
    except FileNotFoundError:
        return Observation(
            data={"exists": False, "mtime": 0, "text": ""},
            default_triggered=mode == "mtime" and "inode" in previous,
            cursor='{"exists":false}',
        )
    stamp = {"inode": info.st_ino, "mtime": info.st_mtime_ns, "offset": info.st_size}
    changed = bool(previous) and previous != stamp
    text = ""
    if mode == "tail":
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("tail requires a regular file")
        flags = (
            os.O_RDONLY
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(opened, info):
                raise ValueError("tail requires a regular file")
            offset = previous.get("offset", max(0, opened.st_size - 16384))
            if previous and (previous.get("inode") != opened.st_ino or offset > opened.st_size):
                offset = 0
            stream.seek(offset)
            text = stream.read(16384).decode(errors="replace")
            stamp["offset"] = stream.tell()
    hit = mode == "exists" or (bool(text) and bool(previous) if mode == "tail" else changed)
    return Observation(
        data={"exists": True, "mtime": info.st_mtime, "text": text},
        default_triggered=hit,
        cursor=json.dumps(stamp),
    )


def http_params(params):
    url = httpx.URL(params["url"])
    if url.scheme not in {"https", "http"} or not url.host or url.userinfo:
        raise ValueError("expected HTTP(S) URL without credentials")
    headers = httpx.Headers(params.get("headers", {}))
    if any(
        k in headers
        for k in (
            "authorization",
            "proxy-authorization",
            "cookie",
            "host",
            "connection",
            "content-length",
            "transfer-encoding",
            "upgrade",
        )
    ):
        raise ValueError("unsupported HTTP header")
    return url, headers


def command_description(params):
    if "argv" in params:
        return json.dumps(params["argv"], ensure_ascii=False)
    return str(params.get("command", "")).strip()


async def public_addresses(url, params, private):
    addresses = await asyncio.get_running_loop().getaddrinfo(
        url.raw_host.decode(),
        url.port or (443 if url.scheme == "https" else 80),
        type=socket.SOCK_STREAM,
    )
    ips = [ipaddress.ip_address(entry[4][0]) for entry in addresses]
    host = url.raw_host.decode()
    allow_fake = host.lower().rstrip(".") in {
        name.lower().rstrip(".") for name in params.get("allow_hosts", [])
    } and not any(host.rstrip(".") == str(ip) for ip in ips)
    # Translation/tunnel prefixes may encode a private IPv4 destination.
    tunnels = [
        ipaddress.ip_network(prefix)
        for prefix in ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")
    ]
    if (
        not ips
        or not private
        and any(
            (not ip.is_global and not (allow_fake and any(ip in net for net in FAKE_IP_RANGES)))
            or ip.is_multicast
            or any(ip in prefix for prefix in tunnels)
            for ip in ips
        )
    ):
        raise ValueError("HTTP destination is not public")
    return ips


async def http(params, cursor, private, *, baseline=False):
    url, headers = http_params(params)
    if baseline:
        headers.pop("if-none-match", None)
        headers.pop("if-modified-since", None)
    ips = await public_addresses(url, params, private)
    host = url.raw_host.decode()
    # Connect to the validated address. Preserve Host and TLS identity without a second DNS lookup.
    headers["Host"] = url.netloc.decode()
    # Let httpx advertise the encodings it can decode unless params set one.
    if cursor:
        headers["If-None-Match"] = cursor
    # Prefer IPv4 and fall back across the resolved addresses: a host may publish an
    # AAAA record that this machine cannot reach, and connecting to it first would
    # hang until the whole probe times out.
    ordered = sorted(ips, key=lambda ip: ip.version != 4)
    deadline = asyncio.get_running_loop().time() + 20
    failure = None
    for ip in ordered:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            break
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=min(remaining, 6)) as client:
                async with client.stream(
                    params.get("method", "GET"),
                    url.copy_with(host=str(ip)),
                    headers=headers,
                    extensions={"sni_hostname": host},
                ) as response:
                    if response.status_code == 304 and cursor:
                        return Observation(data={}, unchanged=True, cursor=cursor)
                    encoding = response.headers.get("content-encoding", "identity").strip().lower()
                    if encoding and any(part.strip() not in http_encodings() for part in encoding.split(",")):
                        raise ValueError("unsupported HTTP response encoding")
                    body = bytearray()
                    # aiter_bytes decompresses gzip/deflate/br transparently; cap the decoded size
                    # so compression bombs cannot grow the sample past the buffer limit.
                    async for chunk in response.aiter_bytes(16384):
                        body.extend(chunk[: 262144 - len(body)])
                        if len(body) >= 262144:
                            break
                    text = body.decode(response.encoding or "utf-8", errors="replace")
                    try:
                        data = json.loads(text)
                    except ValueError:
                        data = None
                    return Observation(
                        data={
                            "status": response.status_code,
                            "text": text,
                            "json": data,
                            "headers": {
                                k: v
                                for k, v in response.headers.items()
                                if k not in {"set-cookie", "authorization"}
                            },
                        },
                        cursor=response.headers.get("etag", ""),
                    )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, OSError) as exc:
            failure = failure or exc
            continue
    raise failure or TimeoutError("HTTP probe timed out")


class ProbeRegistry:
    def __init__(self, app):
        self.app = app
        self.access = WatchAccess(app)

    def plugins(self):
        return {
            f"plugin:{h.plugin}.{h.options['name']}": h
            for h in self.app.plugins.hooks.of("watch_probe")
        }

    def target(self, params, ctx):
        name = params["tool_name"]
        tool = self.app.registry.tools.get(name)
        if not self.access.permits_probe(ctx, tool):
            raise ValueError("probe requires a permitted read-only tool")
        Draft202012Validator(tool.schema).validate(params.get("arguments", {}))
        return tool

    def plugin_target(self, kind, params, ctx):
        """A plugin snapshot runs outside ToolRegistry, but can require the same read permission."""
        if not kind.startswith("plugin:"):
            return None
        handler = self.plugins().get(kind)
        if not handler:
            raise ValueError("unknown watch probe")
        name = handler.options.get("read_tool")
        if not name:
            return None
        tool = self.app.registry.tools.get(name)
        if not self.access.permits_probe(ctx, tool) or tool.plugin != handler.plugin:
            raise ValueError("probe requires a permitted read-only tool")
        return tool, {**params, "action": handler.options["name"]}

    async def check_plugin(self, row, ctx):
        probe = row["probe"]
        target = self.plugin_target(probe["type"], probe["params"], ctx)
        if target:
            tool, args = target
            approval = row.get("approval")
            if not approval:
                # Existing plugin watches predate per-tool grants. Never approve on a timer.
                if not await self.app.permissions.context_valid(ctx) or (
                    self.app.permissions.evaluate(ctx, tool, args)[0] != "allow"
                ):
                    raise ValueError("reauthorize this plugin probe")
                return
            await self.app.permissions.authorize(ctx, tool, args, watch_grant=approval)

    def describe(self, ctx):
        result = {
            k: {
                "schema": v,
                "min_interval": INTERVALS[k],
                "risk": {"command": "dangerous", "tool": "inherited"}.get(k, "normal"),
                "snapshot": bool(INTERVALS[k]),
                "push": not INTERVALS[k],
            }
            for k, v in SCHEMAS.items()
        }
        for kind, handler in self.plugins().items():
            try:
                self.plugin_target(kind, {}, ctx)
            except ValueError:
                continue
            result[kind] = {**handler.options, "snapshot": True, "push": True, "risk": "normal"}
        result["tool"]["tools"] = [
            {
                "name": t.name,
                "risk": t.risk,
                "min_interval": self.minimum("tool", {"tool_name": t.name}),
            }
            for t in self.app.registry.tools.values()
            if self.access.permits_probe(ctx, t)
        ]
        return result

    def minimum(self, kind, params):
        if kind.startswith("plugin:"):
            return self.plugins()[kind].options["min_interval"]
        if kind == "tool":
            return max(
                60, self.app.config.value.watch.tool_min_intervals.get(params["tool_name"], 60)
            )
        return INTERVALS[kind]

    async def validate(self, probe, ctx, workspace, watch_id=""):
        kind, p = probe.type, probe.params
        spec = (
            self.plugins()[kind].options["schema"] if kind in self.plugins() else SCHEMAS.get(kind)
        )
        if spec is None:
            raise ValueError("unknown watch probe")
        credential = Credential(self.app, ctx, watch_id, p) if kind == "http" and "secret_ref" in p else None
        try:
            Draft202012Validator(spec).validate(p)
        except ValidationError as err:
            if credential:
                await credential.deny("validate", "invalid_params")
            raise ValueError(
                f"invalid params for {kind} probe at {err.json_path}: {err.message}"
            ) from err
        if credential:
            await credential.resolve("validate")
        elif kind == "http":
            http_params(p)
        if kind == "tool":
            self.target(p, ctx)
        if kind.startswith("plugin:"):
            self.plugin_target(kind, p, ctx)
        if kind == "event" and p.get("source") == "watch":
            raise ValueError("recursive watch event")
        access = self.access.context(ctx).access.files
        if kind == "file":
            p["path"] = str(
                await asyncio.to_thread(local_path, p["path"], workspace, self.app.home, access)
            )
        if kind == "command":
            p["cwd"] = str(
                await asyncio.to_thread(local_path, p.get("cwd", "."), workspace, self.app.home, access)
            )

    async def observe(self, row, ctx: Context):
        kind, p = row["probe"]["type"], row["probe"]["params"]
        cursor = row["cursor"]
        workspace = Path(row["workspace"])
        ctx = self.access.observation(ctx, row)
        access = ctx.access.files
        if kind == "process":
            return await asyncio.to_thread(process, p, cursor)
        if kind == "file":
            return await asyncio.to_thread(file, p, cursor, workspace, self.app.home, access)
        if kind == "http":
            if "secret_ref" in p:
                return await Credential(self.app, ctx, row["id"], p).observe(public_addresses)
            try:
                async with asyncio.timeout(20):
                    return await http(
                        p,
                        cursor,
                        self.access.private_http(ctx),
                        baseline=row.get("needs_baseline", False),
                    )
            except (TimeoutError, httpx.TimeoutException) as exc:
                return Observation(
                    data={"error": str(exc) or "HTTP probe timed out", "kind": "timeout"}
                )
            except (httpx.HTTPError, socket.gaierror) as exc:
                return Observation(
                    data={"error": str(exc) or "HTTP probe network error", "kind": "network"}
                )
        if kind == "command":
            self.access.verify_command(ctx, row, self.app.registry.tools["shell"])
            cwd = await asyncio.to_thread(local_path, p["cwd"], workspace, self.app.home, access)
            if cwd == workspace:
                await asyncio.to_thread(cwd.mkdir, parents=True, exist_ok=True)
            argv = p.get("argv") or [
                *self.app.config.value.policy.shell_command,
                self.app.plugins.filter_shell(p["command"], ctx),
            ]
            argv = await self.access.command(ctx, argv, cwd, workspace)
            data = await run_process(
                argv,
                cwd,
                timeout=p.get("timeout", 30),
                env=self.app.plugins.child_env(ctx),
                limit=COMMAND_JSON_LIMIT + 1 if p.get("parse") == "json" else 16384,
            )
            if p.get("parse") == "json":
                stdout = data["stdout"].encode()
                if len(stdout) > COMMAND_JSON_LIMIT:
                    raise ValueError("command JSON stdout exceeds 256 KiB")
                try:
                    data["json"] = json.loads(stdout)
                except ValueError as exc:
                    raise ValueError(
                        f"invalid command JSON (exit {data['exit_code']}): {exc}"
                    ) from exc
                for field in ("stdout", "stderr"):
                    raw = data[field].encode()
                    if len(raw) > 16384:
                        data[field] = raw[:16384].decode(errors="ignore")
                        data["truncated"] = True
            return Observation(data=data)
        if kind == "tool":
            target = self.target(p, ctx)
            if not row.get("approval"):
                raise ValueError("missing read-only tool grant")
            data = json.loads(
                await self.app.registry.execute(
                    ctx, target.name, p.get("arguments", {}), watch_grant=row["approval"]
                )
            )
            if isinstance(data, dict) and "error" in data:
                raise ValueError(str(data["error"]))
            return Observation(data=data if isinstance(data, dict) else {"result": data})
        if kind in self.plugins():
            handler = self.plugins()[kind]
            await self.check_plugin(row, ctx)
            async with asyncio.timeout(60):
                return Observation.model_validate(await handler.func(ctx, p))
        raise ValueError("push probe requires a sample event")
