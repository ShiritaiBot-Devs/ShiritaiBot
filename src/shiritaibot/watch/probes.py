from __future__ import annotations

import asyncio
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
from shiritaibot.core import Context, fingerprint
from shiritaibot.core.process import run_process
from shiritaibot.tools import schema
from shiritaibot.tools.shell_workspace import isolated_shell
from shiritaibot.watch.models import Observation

STRING = {"type": "string", "minLength": 1}
POSITIVE = {"type": "integer", "minimum": 1}
FAKE_IP_RANGES = (ipaddress.ip_network("198.18.0.0/15"), ipaddress.ip_network("2001:2::/48"))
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
    if not access.full_access and workspace.resolve() != workspace.absolute():
        raise ValueError("session workspace has been redirected")
    raw = workspace / Path(value).expanduser()
    if access.probe_denied(raw, workspace, home):
        raise ValueError("path points to a protected sensitive file")
    path = raw.resolve()
    if access.outside(path, (Path.home(), workspace)):
        raise ValueError("path outside home and session workspace")
    if access.probe_denied(path, workspace, home):
        raise ValueError("path points to a protected sensitive file")
    return path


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


async def http(params, cursor, private, *, baseline=False):
    url, headers = http_params(params)
    if baseline:
        headers.pop("if-none-match", None)
        headers.pop("if-modified-since", None)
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
    # Connect to the validated address. Preserve Host and TLS identity without a second DNS lookup.
    headers["Host"] = url.netloc.decode()
    headers["Accept-Encoding"] = "identity"
    if cursor:
        headers["If-None-Match"] = cursor
    async with httpx.AsyncClient(trust_env=False, timeout=20) as client:
        async with client.stream(
            params.get("method", "GET"),
            url.copy_with(host=str(ips[0])),
            headers=headers,
            extensions={"sni_hostname": host},
        ) as response:
            if response.status_code == 304 and cursor:
                return Observation(data={}, unchanged=True, cursor=cursor)
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ValueError("unsupported HTTP response encoding")
            body = bytearray()
            async for chunk in response.aiter_raw(16384):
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


class ProbeRegistry:
    def __init__(self, app):
        self.app = app

    def plugins(self):
        return {
            f"plugin:{h.plugin}.{h.options['name']}": h
            for h in self.app.plugins.hooks.of("watch_probe")
        }

    def target(self, params, ctx):
        name = params["tool_name"]
        if name == "current_time":
            raise ValueError("use routine_create for time-based reminders")
        tool = self.app.registry.tools.get(name)
        if not tool or not tool.read_only or self.app.permissions.decision(ctx, tool) == "deny":
            raise ValueError("probe requires a permitted read-only tool")
        Draft202012Validator(tool.schema).validate(params.get("arguments", {}))
        return tool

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
        result.update(
            {
                k: {**h.options, "snapshot": True, "push": True, "risk": "normal"}
                for k, h in self.plugins().items()
            }
        )
        result["tool"]["tools"] = [
            {
                "name": t.name,
                "risk": t.risk,
                "min_interval": self.minimum("tool", {"tool_name": t.name}),
            }
            for t in self.app.registry.tools.values()
            if t.read_only
            and t.name != "current_time"
            and self.app.permissions.decision(ctx, t) != "deny"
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

    async def validate(self, probe, ctx, workspace):
        kind, p = probe.type, probe.params
        spec = (
            self.plugins()[kind].options["schema"] if kind in self.plugins() else SCHEMAS.get(kind)
        )
        if spec is None:
            raise ValueError("unknown watch probe")
        try:
            Draft202012Validator(spec).validate(p)
        except ValidationError as err:
            raise ValueError(
                f"invalid params for {kind} probe at {err.json_path}: {err.message}"
            ) from err
        if kind == "http":
            http_params(p)
        if kind == "tool":
            self.target(p, ctx)
        if kind == "event" and p.get("source") == "watch":
            raise ValueError("recursive watch event")
        access = FileAccess(self.app.permissions.full_access(ctx))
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
        access = FileAccess(self.app.permissions.full_access(ctx))
        if (row.get("approval") or {}).get("full_access") and not access.full_access:
            raise ValueError("full access was revoked; reauthorize this probe")
        if kind == "process":
            return await asyncio.to_thread(process, p, cursor)
        if kind == "file":
            return await asyncio.to_thread(file, p, cursor, workspace, self.app.home, access)
        if kind == "http":
            try:
                async with asyncio.timeout(20):
                    return await http(
                        p,
                        cursor,
                        access.full_access or self.app.config.value.watch.allow_private_http,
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
            shell = self.app.registry.tools["shell"]
            if (row.get("approval") or {}).get("hash") != fingerprint(
                row["probe"]
            ) or self.app.permissions.decision(ctx, shell) == "deny":
                raise ValueError("command approval no longer valid")
            cwd = await asyncio.to_thread(local_path, p["cwd"], workspace, self.app.home, access)
            if cwd == workspace:
                await asyncio.to_thread(cwd.mkdir, parents=True, exist_ok=True)
            argv = p.get("argv") or [
                *self.app.config.value.policy.shell_command,
                self.app.plugins.filter_shell(p["command"], ctx),
            ]
            if not access.full_access and self.app.permissions.session_policy(ctx).shell_workspace_isolation:
                if not cwd.is_relative_to(workspace):
                    raise ValueError("command must run inside its session workspace")
                argv = await asyncio.to_thread(isolated_shell, argv, cwd)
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
            async with asyncio.timeout(60):
                return Observation.model_validate(await handler.func(ctx, p))
        raise ValueError("push probe requires a sample event")
