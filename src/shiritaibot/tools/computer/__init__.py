"""One foreground accessibility operation per authorized native tool call."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from shiritaibot.auth.access import Service
from shiritaibot.core import ActionAssessment, Context, PublicError, Tool, fingerprint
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


def view_digest(view: dict) -> str:
    # Labels, field values and other controls can change the meaning of the same button.
    return fingerprint([view["window"], view["rows"], view["truncated"]])


@dataclass(frozen=True, slots=True)
class Observation:
    scope: tuple
    created: float
    digest: str
    actions: frozenset[str]

    @classmethod
    def capture(cls, scope: tuple, view: dict) -> Observation:
        actions = frozenset(
            fingerprint([row["action"], row["name"]])
            for row in view["rows"]
            if row.get("action") and not view["truncated"]
        )
        return cls(scope, time.monotonic(), view_digest(view), actions)


# Permissions.authorize and the handler run in the same call context. A parallel
# observe during approval must never transfer a pending write to another view.
prepared: ContextVar[tuple[Observation, str] | None] = ContextVar(
    "computer_observation", default=None
)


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
        self.last: Observation | None = None
        # Keep the original input clock across reads, failed calls and other sessions.
        # None marks a stopped turn.
        self.inputs: dict[str, int | None] = {}
        self.tool = Tool(
            "computer_use",
            "tools.computer.description",
            PARAMETERS,
            self.invoke,
            risk="sensitive",
            tier="deferred",
            category="computer_use:desktop",
            assess=assess,
            available=available,
            interactive=True,
            timeout=None,
            service=Service(
                available=lambda ctx: (
                    not getattr(
                        self.permissions.tool_policy(ctx), "shell_workspace_isolation", False
                    )
                ),
                unavailable_reason="desktop_isolation",
                limit=self.limit,
                preflight=self.preflight,
                watchable=False,
            ),
        )

    def limit(self, ctx, args) -> str | None:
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

    def check(self, ctx: Context, args: dict) -> None:
        if self.lock.locked():
            raise PublicError("tools.computer.busy")
        if self.inputs.get(ctx.turn, 0) is None:
            raise PublicError("tools.computer.halted")
        if args["action"] != "observe":
            scope = (ctx.session, ctx.actor, ctx.user_id, ctx.turn, args["window"])
            if (
                not ctx.turn
                or not self.last
                or self.last.scope != scope
                or time.monotonic() - self.last.created > 60
                or fingerprint([args["action"], args.get("name", "")]) not in self.last.actions
            ):
                raise PublicError("tools.computer.stale")

    async def preflight(self, ctx: Context, args: dict) -> None:
        """Bind the request to the view used before approval, without locking the desktop."""
        prepared.set(None)
        self.check(ctx, args)
        if args["action"] != "observe" and self.last is not None:
            prepared.set((self.last, fingerprint(args)))

    async def reserve_turn(self, turn: str) -> None:
        # An active turn may still be waiting for a decision. Never evict its stop flag.
        if turn in self.inputs or len(self.inputs) < 64:
            return
        for previous in self.inputs:
            record = await self.permissions.store.get("turn", previous)
            if not record or record.get("finished"):
                del self.inputs[previous]
                return
        raise PublicError("tools.computer.busy")

    async def invoke(self, ctx: Context, args: dict) -> dict:
        pending = prepared.get()
        prepared.set(None)
        self.check(ctx, args)
        writing = args["action"] != "observe"
        expected = self.last
        if writing and (
            not pending or pending[0] is not expected or pending[1] != fingerprint(args)
        ):
            raise PublicError("tools.computer.stale")
        async with self.lock:
            scope = (ctx.session, ctx.actor, ctx.user_id, ctx.turn, args["window"])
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
                    await self.reserve_turn(ctx.turn)
                    self.last = None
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
                    baseline = self.inputs.setdefault(ctx.turn, before["input"])
                    if baseline is None or abs(baseline - before["input"]) > 35:
                        raise PublicError("tools.computer.takeover")
                    if writing:
                        assert expected
                        if expected.digest != view_digest(before) or not target(
                            before, args["action"], args["name"]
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
                    self.last = Observation.capture(scope, after)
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
                    self.inputs[ctx.turn] = None
                if dispatched:
                    return {"status": "outcome_unknown", "retry": False}
                if isinstance(exc, PublicError):
                    raise
                raise PublicError("tools.computer.unavailable") from None
            finally:
                # Interrupts and missing receipts must not lead to repeated input in this turn.
                if dispatched and self.last is None:
                    self.inputs[ctx.turn] = None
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
