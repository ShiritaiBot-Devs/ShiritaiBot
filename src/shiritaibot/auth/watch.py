"""Authorization for persistent watches, including calls originating outside ToolRegistry."""

from __future__ import annotations

import asyncio
from dataclasses import replace

from shiritaibot.core import Context, PublicError, fingerprint, now


class WatchAccess:
    def __init__(self, app):
        self.app = app
        self.permissions = app.permissions

    def context(self, ctx: Context, *, sampling: bool = False) -> Context:
        ctx = self.permissions.context(ctx)
        cfg = self.app.config.value
        if not cfg.watch.enabled or not cfg.adapter_context_valid(ctx) or not (
            ctx.access.account and ctx.access.foreground
        ):
            raise PublicError("watch.ownerOnly")
        if sampling and ctx.session.startswith(("private:", "group:")) and not any(
            adapter.enabled
            and ctx.access.allows(adapter.owner_id == ctx.actor)
            and (
                ctx.session == adapter.session(ctx.actor)
                or ctx.group and any(
                    ctx.session == adapter.session(group, group=True) for group in cfg.access.rules(adapter).groups
                )
            )
            for adapter in cfg.adapters
        ):
            raise PublicError("watch.ownerOnly")
        return ctx

    def permits_probe(self, ctx, tool) -> bool:
        return bool(
            tool and tool.read_only and (not tool.service or tool.service.watchable)
            and self.permissions.decision(ctx, tool) != "deny"
        )

    async def grant(self, ctx, tool, args, *, probe=None):
        # A command watch must be confirmed once under ordinary policies.
        request = replace(ctx, require_manual_approval=True) if probe is not None else ctx
        full = self.permissions.full_access(request)
        await self.permissions.check(request, tool, args)
        signature = (
            fingerprint(probe) if probe is not None
            else self.permissions.watch_fingerprint(ctx, tool, args)
        )
        return {"hash": signature, "at": now().isoformat(), **({"full_access": True} if full else {})}

    def observation(self, ctx, row):
        ctx = self.context(ctx)
        if (row.get("approval") or {}).get("full_access") and not ctx.full_access:
            raise ValueError("full access was revoked; reauthorize this probe")
        return ctx

    def private_http(self, ctx):
        return ctx.access.allows(self.app.config.value.watch.allow_private_http)

    def verify_command(self, ctx, row, tool):
        if (row.get("approval") or {}).get("hash") != fingerprint(row["probe"]) or (
            self.permissions.decision(ctx, tool) == "deny"
        ):
            raise ValueError("command approval no longer valid")

    async def command(self, ctx, argv, cwd, workspace):
        from shiritaibot.tools.shell_workspace import isolated_shell

        if ctx.full_access or not self.permissions.session_policy(ctx).shell_workspace_isolation:
            return argv
        if not cwd.is_relative_to(workspace):
            raise ValueError("command must run inside its session workspace")
        return await asyncio.to_thread(isolated_shell, argv, cwd)
