"""One foreground accessibility operation per authorized native tool call."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from collections import deque
from pathlib import Path

from shiritaibot.auth.access import Service
from shiritaibot.core import ActionAssessment, Context, PublicError, Tool
from shiritaibot.core.text import redact_secrets
from shiritaibot.i18n import t
from shiritaibot.tools import schema

from .evidence import receipt, target

PARAMETERS = schema(
    {
        "window": {"type": "string", "minLength": 1, "maxLength": 200},
        "action": {"type": "string", "enum": ["observe", "click", "fill"]},
        "name": {"type": "string", "maxLength": 160},
        "text": {"type": "string", "minLength": 1, "maxLength": 256},
    },
    ["window", "action"],
)
FIELDS = {
    "observe": {"action", "window"},
    "click": {"action", "window", "name"},
    "fill": {"action", "window", "text"},
}
HELPER = Path(__file__).with_name("atspi.py")
SYSTEM_PYTHON = "/usr/bin/python3"


def assess(_ctx, args: dict) -> ActionAssessment:
    action = args.get("action")
    if not isinstance(action, str) or action not in FIELDS:
        action = "invalid"
    return ActionAssessment(
        risk="sensitive" if action == "observe" else "dangerous",
        action_key=f"computer:desktop:{action}",
        summary=t(
            "tools.computer.summary",
            action=action,
            window=str(args.get("window", ""))[:200],
            name=str(args.get("name", ""))[:160],
        ),
    )


def available(ctx: Context) -> bool:
    return (
        ctx.mode == "agent"
        and ctx.access.foreground
        and not ctx.group
        and not ctx.interject
        and not ctx.collaborative
        and not ctx.session.startswith("group:")
        and not ctx.channel.startswith("group:")
        and ctx.channel.startswith(("private:", "web:"))
    )


class Computer:
    """Keep one short-lived observation across model calls, never a running worker."""

    def __init__(self, registry):
        self.permissions = registry.permissions
        self.lock = asyncio.Lock()
        self.last: tuple[tuple, float, dict] | None = None
        self.halted: deque[str] = deque(maxlen=64)
        self.tool = Tool(
            "computer_use",
            "tools.computer.description",
            PARAMETERS,
            self.invoke,
            risk="sensitive",
            tier="deferred",
            category="computer_use:desktop",
            assess=assess,
            interactive=True,
            timeout=None,
            service=Service(
                available=available, limit=self.limit, preflight=self.preflight, watchable=False
            ),
        )

    def limit(self, ctx, args) -> str | None:
        if getattr(self.permissions.tool_policy(ctx), "shell_workspace_isolation", False):
            return "tools.computer.isolation"
        action = args.get("action")
        fields = set(args)
        if action == "fill":
            fields.discard("name")
        if (
            not isinstance(action, str)
            or fields != FIELDS.get(action)
            or any(not isinstance(s, str) or not s.isprintable() for s in args.values())
            or not args["window"].strip()
            or (action == "click" and not args["name"].strip())
            or (action == "fill" and not args["text"].strip())
        ):
            return "tools.computer.invalid"
        if any(redact_secrets(s, self.permissions.secrets) != s for s in args.values()):
            return "tools.computer.invalid"
        if (
            sys.platform != "linux"
            or os.getenv("XDG_SESSION_TYPE") != "x11"
            or not os.getenv("DISPLAY")
            or not Path(SYSTEM_PYTHON).is_file()
        ):
            return "tools.computer.unsupported"
        return None

    async def preflight(self, ctx: Context, args: dict) -> None:
        """Reject unusable targets before asking for approval. No desktop access here."""
        if self.lock.locked():
            raise PublicError("tools.computer.busy")
        if args["action"] != "observe":
            if ctx.turn in self.halted:
                raise PublicError("tools.computer.halted")
            scope = (ctx.session, ctx.actor, ctx.user_id, ctx.turn, args["window"])
            if (
                not ctx.turn
                or not self.last
                or self.last[0] != scope
                or time.monotonic() - self.last[1] > 60
                or not target(self.last[2], args["action"], args.get("name", ""))
            ):
                raise PublicError("tools.computer.stale")

    async def invoke(self, ctx: Context, args: dict) -> dict:
        # Another caller may have replaced the view while approval was pending.
        await self.preflight(ctx, args)
        async with self.lock:
            previous, self.last = self.last, None
            scope = (ctx.session, ctx.actor, ctx.user_id, ctx.turn, args["window"])
            writing = args["action"] != "observe"
            if args["action"] == "fill":
                # An omitted name identifies only an unnamed field, never a wildcard.
                args = {"name": "", **args}
            approved = self.permissions.evaluate(ctx, self.tool, args)
            if approved[0] == "deny":
                raise PublicError("approvals.policyDenied")
            proc = None
            dispatched = False
            try:
                async with asyncio.timeout(6):
                    proc = await asyncio.create_subprocess_exec(
                        SYSTEM_PYTHON,
                        "-I",
                        "-B",
                        "-u",
                        str(HELPER),
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                        limit=256 * 1024,
                    )
                    assert proc.stdin and proc.stdout
                    proc.stdin.write(json.dumps(args, ensure_ascii=False).encode() + b"\n")
                    before = await read_view(proc.stdout)
                    if writing:
                        assert previous
                        old = previous[2]
                        if abs(old["input"] - before["input"]) > 35:
                            raise PublicError("tools.computer.takeover")
                        selected = target(before, args["action"], args["name"])
                        if (
                            old["window"] != before["window"]
                            or selected is None
                            or selected != target(old, args["action"], args["name"])
                        ):
                            raise PublicError("tools.computer.stale")
                    # Only the parent may release the one pending native action.
                    if (
                        not await self.permissions.context_valid(ctx)
                        or self.permissions.evaluate(ctx, self.tool, args) != approved
                    ):
                        raise PublicError("approvals.policyDenied")
                    if writing:
                        proc.stdin.write(b"go\n")
                        dispatched = True
                        after = await read_view(proc.stdout)
                        if blocked := after.get("blocked"):
                            dispatched = False
                            raise PublicError(f"tools.computer.{blocked}")
                        if (
                            not await self.permissions.context_valid(ctx)
                            or self.permissions.evaluate(ctx, self.tool, args) != approved
                        ):
                            return {"status": "outcome_unknown", "retry": False}
                        status = receipt(args, before, after)
                    else:
                        after, status = before, "observed"
                    if status == "outcome_unknown":
                        return {"status": status, "retry": False}
                    # Keep only actionable control identities, never a field's contents.
                    self.last = (
                        scope,
                        time.monotonic(),
                        {**after, "rows": [r for r in after["rows"] if r.get("action")]},
                    )
                    return {
                        "status": status,
                        "window": args["window"],
                        "truncated": after["truncated"],
                        "observation": "after_action" if writing else "current",
                        "untrusted_controls": [
                            {k: v for k, v in row.items() if k != "key"} for row in after["rows"]
                        ],
                    }
            except (TimeoutError, OSError, ValueError, PublicError) as exc:
                if isinstance(exc, PublicError) and exc.args in (
                    ("tools.computer.takeover",),
                    ("tools.computer.focus",),
                ):
                    self.halted.append(ctx.turn)
                if dispatched:
                    return {"status": "outcome_unknown", "retry": False}
                if isinstance(exc, PublicError):
                    raise
                raise PublicError("tools.computer.unavailable") from None
            finally:
                # Interrupts and missing receipts must not lead to repeated input in this turn.
                if dispatched and self.last is None:
                    self.halted.append(ctx.turn)
                if proc is not None:
                    if proc.returncode is None:
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass
                    await proc.wait()


async def read_view(stream: asyncio.StreamReader) -> dict:
    reply = json.loads(await stream.readline())
    if reason := reply.get("error"):
        raise PublicError(f"tools.computer.{reason}")
    return reply
