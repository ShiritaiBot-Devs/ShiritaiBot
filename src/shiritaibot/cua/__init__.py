"""Built-in tool for bounded GUI tasks, shared by Work, Proactive and native workers."""

from __future__ import annotations

import asyncio
from dataclasses import replace

from pydantic import ValidationError

from shiritaibot.auth.access import Service
from shiritaibot.core import ActionAssessment, Context, PublicError, Tool, uid
from shiritaibot.core.text import redact_secrets
from shiritaibot.i18n import active_locale, t

from .decision import Decision
from .options import Option
from .plan import Halt, Plan
from .runner import Run


def available(ctx: Context) -> bool:
    # Private owner work includes background and scheduled turns. Child workers
    # also have to pass their inherited allowed_tools in Permissions._gate.
    return (
        ctx.access.private and ctx.mode == "agent" and not ctx.collaborative and not ctx.interject
    )


def assess(_ctx: Context, args: dict) -> ActionAssessment:
    target = args.get("target") or {}
    operation = args.get("proposed_action", "")
    desktop = bool(target.get("window"))
    risk = "dangerous" if desktop or operation or args.get("allow", {}).get("fill") else "normal"
    scope = "desktop" if desktop else "browser"
    detail = operation or args.get("goal", "")
    if (
        desktop
        and not operation
        and args.get("strategy", "auto") in ("auto", "vision")
        and target["window"] != "list"
        and args.get("verify", {}).get("check") != "window"
    ):
        detail = f"{t('tools.computer_use.image')} · {detail}"
    return ActionAssessment(
        action_key=f"computer:{scope}",
        risk=risk,
        summary=redact_secrets(f"{target.get('window') or target.get('url', '')} · {detail}")[:420],
    )


class ComputerUse:
    def __init__(self, app):
        self.app = app
        self.active: Run | None = None
        self.taken_over = False

    def resume_required(self, _ctx: Context, args: dict) -> bool:
        window = args.get("target", {}).get("window")
        return self.taken_over and bool(window and window != "list")

    def assessment(self, ctx: Context, args: dict) -> ActionAssessment:
        result = assess(ctx, args)
        if self.resume_required(ctx, args):
            return replace(result, summary=f"{t('tools.computer_use.resume')} · {result.summary}")
        return result

    def limit(self, ctx: Context, args: dict) -> str | None:
        try:
            plan = Plan.model_validate({k: v for k, v in args.items() if k != "proposed_action"})
        except ValidationError:
            return "tools.computer_use.invalid"
        for value in (
            plan.goal,
            plan.target.url,
            plan.target.window,
            plan.allow.fill,
            plan.verify.expected,
            plan.verify.area,
        ):
            if redact_secrets(value, self.app.permissions.secrets) != value:
                return "tools.computer_use.failure.private"
        if plan.target.window and getattr(
            self.app.permissions.tool_policy(ctx), "shell_workspace_isolation", False
        ):
            return "tools.computer_use.isolation"
        return None

    def tool(self) -> Tool:
        return Tool(
            "computer_use",
            "tools.computer_use.description",
            Plan.tool_schema(),
            self.invoke,
            risk="normal",
            tier="deferred",
            category="computer",
            service=Service(
                available=available,
                limit=self.limit,
                watchable=False,
                manual_approval=self.resume_required,
            ),
            assess=self.assessment,
            timeout=None,  # The task deadline and the calling turn both apply.
            multi_user=False,
        )

    async def invoke(self, ctx: Context, args: dict) -> dict:
        try:
            plan = Plan.model_validate(args)
        except ValidationError as exc:
            raise PublicError("tools.computer_use.invalid") from exc
        if not available(ctx):
            raise PublicError("tools.computer_use.owner")
        if self.active:
            raise PublicError("tools.computer_use.busy")
        auth = self.app.permissions
        settings = self.app.config.value.with_session_routes(ctx.session)
        tool = self.app.registry.tools["computer_use"]
        approved = auth.evaluate(ctx, tool, args)[0]
        if approved == "deny":
            raise PublicError("approvals.policyDenied")
        if self.resume_required(ctx, args):
            if not ctx.require_manual_approval:
                raise PublicError("tools.computer_use.resume")
            self.taken_over = False

        async def validate():
            if not await auth.context_valid(ctx) or auth.evaluate(ctx, tool, args)[0] != approved:
                raise Halt("permission")

        async def confirm(option: Option):
            summary = f"{option.action} · {option.label}"
            if option.point:
                summary += f" · {option.point}"
            if option.end:
                summary += f" → {option.end}"
            # A per-action decision is one-shot, including in autonomous and full-access
            # sessions. Do not consume a grant for an earlier frame or another target.
            await auth.check(
                replace(ctx, require_manual_approval=True),
                tool,
                {**args, "proposed_action": redact_secrets(summary, auth.secrets)[:380]},
            )

        run = Run(
            uid(),
            ctx,
            plan,
            Decision(self.app.llm, settings, plan, auth.secrets),
            active_locale(),
            validate=validate,
            confirm=confirm,
        )
        self.active = run
        try:
            # A native worker already owns a slot. Queuing a child here could
            # deadlock a pool with concurrency 1.
            if ctx.subagent_run:
                return await run.execute()
            manager = self.app.subagents
            row = await manager.start_cua(ctx, run)
            task = manager.tasks[run.key]
            if ctx.goal_id:
                run.delegated = True
                task.add_done_callback(lambda _: self.release(run))
                return {
                    "id": run.key,
                    "status": row["status"],
                    "note": t("tools.computer_use.started"),
                }
            # Other callers receive the evidence directly. Do not create a second
            # proactive turn for a tool whose caller is already awaiting the result.
            try:
                return await task
            except asyncio.CancelledError:
                current = asyncio.current_task()
                if current and current.cancelling():
                    raise
                return run.result("cancelled")
        finally:
            if not run.delegated:
                self.release(run)

    def release(self, run: Run):
        if self.active is run:
            if run.taken_over:
                self.taken_over = True
            self.active = None

    async def stop_session(self, ctx: Context):
        run = self.active
        if not run or not ctx.access.private:
            return
        if ctx.session == run.ctx.session or run.ctx.background or run.ctx.routine_event:
            run.stop()
            if run.key in self.app.subagents.tasks:
                await self.app.subagents.cancel(run.key)
