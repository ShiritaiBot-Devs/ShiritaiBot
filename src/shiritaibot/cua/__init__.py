"""Built-in tool for bounded GUI tasks, shared by Work, Proactive and native workers."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import replace

from pydantic import ValidationError

from shiritaibot.auth.access import Service
from shiritaibot.config import COMPUTER_SCOPES
from shiritaibot.core import ActionAssessment, Context, PublicError, Tool, uid
from shiritaibot.core.text import redact_secrets
from shiritaibot.i18n import active_locale, t

from .decision import Decision
from .options import Option
from .plan import READ_ONLY, Halt, Plan
from .runner import Run
from .visual import FieldHints


def available(ctx: Context) -> bool:
    # Native workers must explicitly inherit the tool. The target scope is
    # checked again once the call has arguments, including on every CUA step.
    return (
        ctx.mode == "agent"
        and not ctx.group
        and not ctx.session.startswith("group:")
        and not ctx.channel.startswith("group:")
        and not ctx.collaborative
        and not ctx.interject
        and (not ctx.subagent_run or "computer_use" in (ctx.allowed_tools or ()))
        and any(ctx.access.granted(scope) for scope in COMPUTER_SCOPES)
    )


def _object(value) -> dict:
    return value if isinstance(value, dict) else {}


def _inspect_only(args: dict) -> bool:
    check = _object(args.get("verify")).get("check")
    if args.get("workflow") or args.get("proposed_action") or not isinstance(check, str):
        return False
    if check == "text":
        try:
            return Plan.model_validate(args).inspect_text
        except ValidationError:
            return False
    return check in READ_ONLY


def _direct_owner(ctx: Context) -> bool:
    """Only the owner's interactive turn may rely on a standing allow policy."""
    return (
        ctx.owner
        and ctx.mode == "agent"
        and not (
            ctx.background
            or ctx.routine_event
            or ctx.goal_id
            or ctx.subagent_run
            or ctx.interject
            or ctx.group
            or ctx.collaborative
            or ctx.require_manual_approval
        )
    )


def assess(_ctx: Context, args: dict) -> ActionAssessment:
    args = _object(args)
    target = _object(args.get("target"))
    operation = args.get("proposed_action", "")
    desktop = bool(target.get("window") or target.get("open_url"))
    workflow = args.get("workflow")
    fills = _object(args.get("allow")).get("fill") or (
        isinstance(workflow, list) and any(_object(step).get("fill") for step in workflow)
    )
    risk = "dangerous" if desktop or operation or fills else "normal"
    if (
        desktop
        and _ctx.owner
        and not (_ctx.background or _ctx.routine_event or _ctx.subagent_run)
        and _inspect_only(args)
        and (target.get("window") == "list" or args["verify"]["check"] == "window")
    ):
        # No pixels, content or OS input. Still subject to the desktop scope
        # and any explicit per-tool policy.
        risk = "normal"
    scope = "desktop" if desktop else "browser"
    detail = operation or args.get("goal", "")
    if not operation and target.get("window") != "list":
        strategy = args.get("strategy", "native")
        check = _object(args.get("verify")).get("check")
        if (
            desktop
            and strategy in ("dom", "auto")
            and (check == "locate" or _object(args.get("allow")).get("click_label"))
        ):
            detail = f"{t('tools.computer_use.localCapture')} · {detail}"
        elif check not in ("window", "controls", "changes", "watch") and strategy in (
            "auto",
            "vision",
        ):
            risk = "dangerous"
            detail = f"{t('tools.computer_use.image')} · {detail}"
        elif (
            desktop
            and strategy in ("dom", "auto", "vision")
            and check
            not in (
                "window",
                "controls",
                "selected",
                "field",
                "control",
            )
        ):
            detail = f"{t('tools.computer_use.localCapture')} · {detail}"
    return ActionAssessment(
        action_key=f"computer:{scope}",
        risk=risk,
        summary=redact_secrets(
            f"{target.get('window') or target.get('open_url') or target.get('url', '')} · {detail}"
        )[:420],
    )


class ComputerUse:
    def __init__(self, app):
        self.app = app
        self.runs: dict[str, Run] = {}
        self.desktop: Run | None = None
        self.taken_over = False
        self.takeover_origin: tuple[str, str, str] | None = None
        self.takeover_messages: frozenset[str] = frozenset()
        # Only native identity, never a screen or user-provided string of text
        # from the content pane. A later tool call must still resolve the name.
        self.windows: OrderedDict[tuple[str, ...], tuple[int, int]] = OrderedDict()
        self.field_hints: tuple[tuple[str, ...], tuple[int, int], FieldHints] | None = None

    @asynccontextmanager
    async def bind_window(self, run: Run):
        ctx, window = run.ctx, run.plan.target.window.casefold()
        prior, self.field_hints = self.field_hints, None
        if not ctx.turn or not window or window == "list":
            yield
            return
        key = (ctx.session, ctx.actor, ctx.turn, ctx.subagent_run)
        slot = (*key, window)
        if not run.binding:
            run.binding = self.windows.get(slot)
        if prior and prior[:2] == (slot, run.binding) and run.plan.visual_field:
            run.previous_hints = prior[2]
        try:
            yield
            if run.next_hints and run.binding and run.proof and not run.steps:
                self.field_hints = slot, run.binding, run.next_hints
        finally:
            if run.binding:
                # 'active' after a named inspection means the same window,
                # even if a notification has taken foreground focus meanwhile.
                for alias in {window, "active", run.title.casefold()} - {"", "list"}:
                    name = (*key, alias)
                    if alias == "active" or name not in self.windows:
                        self.windows[name] = run.binding
                    self.windows.move_to_end(name)
                while len(self.windows) > 128:
                    self.windows.popitem(last=False)

    @staticmethod
    def _message_ids(ctx: Context) -> frozenset[str]:
        anchor = ctx.reply_anchor
        if anchor and anchor.session == ctx.session and anchor.message_id:
            return frozenset((*ctx.web_message_ids, anchor.message_id))
        return frozenset(filter(None, ctx.web_message_ids))

    def _new_owner_request(self, ctx: Context) -> bool:
        if not self.takeover_origin or not _direct_owner(ctx):
            return False
        session, actor, turn = self.takeover_origin
        ids = self._message_ids(ctx)
        return bool(
            turn
            and ctx.turn
            and turn != ctx.turn
            and (session, actor) == (ctx.session, ctx.actor)
            and ids
            and self.takeover_messages.isdisjoint(ids)
        )

    def resume_required(self, ctx: Context, args: dict) -> bool:
        target = _object(_object(args).get("target"))
        window = target.get("window") or target.get("open_url")
        return (
            self.taken_over
            and bool(window and window != "list")
            and not _inspect_only(args)
            and not self._new_owner_request(ctx)
        )

    def assessment(self, ctx: Context, args: dict) -> ActionAssessment:
        result = assess(ctx, args)
        if self.resume_required(ctx, args):
            return replace(result, summary=f"{t('tools.computer_use.resume')} · {result.summary}")
        return result

    def limit(self, ctx: Context, args: dict) -> str | None:
        try:
            plan = Plan.model_validate({k: v for k, v in args.items() if k != "proposed_action"})
        except ValidationError as exc:
            return Plan.validation_message(exc)
        if (plan.target.open_url or plan.visual_field) and not _direct_owner(ctx):
            return "tools.computer_use.unauthorized"
        scope = "desktop" if plan.target.desktop else "browser"
        if not ctx.access.granted(f"computer_use:{scope}"):
            return "tools.computer_use.unauthorized"
        if not plan.can_capture and (plan.strategy == "vision" or "drag" in plan.allow.actions):
            return "tools.computer_use.failure.native"

        def strings(value):
            if isinstance(value, dict):
                for item in value.values():
                    yield from strings(item)
            elif isinstance(value, list):
                for item in value:
                    yield from strings(item)
            elif isinstance(value, str) and value:
                yield value

        for value in strings(plan.model_dump(exclude_defaults=True)):
            if redact_secrets(value, self.app.permissions.secrets) != value:
                return "tools.computer_use.failure.private"
        if plan.target.desktop and getattr(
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
            normalize=Plan.normalize,
            timeout=None,  # The task deadline and the calling turn both apply.
            multi_user=True,
        )

    async def invoke(self, ctx: Context, args: dict) -> dict:
        try:
            plan = Plan.model_validate(args)
        except ValidationError as exc:
            raise PublicError(Plan.validation_message(exc)) from exc
        if not available(ctx):
            raise PublicError("tools.computer_use.unauthorized")
        if (plan.target.open_url or plan.visual_field) and (error := self.limit(ctx, args)):
            raise PublicError(error)
        if plan.target.desktop and self.desktop:
            raise PublicError("tools.computer_use.busy")
        auth = self.app.permissions
        settings = self.app.config.value.with_session_routes(ctx.session)
        if ctx.caller_model_id:
            settings.routes["agent"] = [ctx.caller_model_id]
        tool = self.app.registry.tools["computer_use"]
        approved = auth.evaluate(ctx, tool, args)[0]
        if approved == "deny":
            raise PublicError("approvals.policyDenied")
        resuming = self.taken_over and plan.target.desktop and not _inspect_only(args)
        if resuming:
            if self.resume_required(ctx, args) and not ctx.require_manual_approval:
                raise PublicError("tools.computer_use.resume")
            self.taken_over = False
            self.takeover_origin = None
            self.takeover_messages = frozenset()

        async def validate():
            if not await auth.context_valid(ctx) or auth.evaluate(ctx, tool, args)[0] != approved:
                raise Halt("permission")
            if ctx.subagent_run and ctx.goal_id:
                goal = await self.app.subagents.goals.get(ctx.session)
                if (
                    not goal
                    or goal["goal_id"] != ctx.goal_id
                    or goal["status"] not in {"active", "waiting_subagent", "continuing"}
                ):
                    raise Halt("cancelled")

        @asynccontextmanager
        async def claim():
            # Independent temporary profiles share only the manager's slot cap.
            # An OS pointer is exclusive for the lifetime of a desktop attempt.
            if not plan.target.desktop:
                yield
                return
            if self.desktop:
                raise Halt("busy")
            if self.resume_required(ctx, args):
                raise Halt("takeover")
            self.desktop = run
            try:
                async with self.bind_window(run):
                    yield
            except Halt as exc:
                # A read losing focus (or a WM refusing activation) never took
                # control of the pointer. Don't lock out unrelated future calls.
                if str(exc) == "takeover" or (
                    str(exc) == "focus" and run.phase != "prepare" and not _inspect_only(args)
                ):
                    self.taken_over = True
                    self.takeover_origin = (ctx.session, ctx.actor, ctx.turn)
                    self.takeover_messages = self._message_ids(ctx)
                raise
            finally:
                self.desktop = None

        def proposal(option: Option) -> dict:
            summary = f"{option.action} · {option.label}"
            if option.point:
                summary += f" · {option.point}"
            if option.end:
                summary += f" → {option.end}"
            return {**args, "proposed_action": redact_secrets(summary, auth.secrets)[:380]}

        def needs_review(option: Option) -> bool:
            # A one-time grant for the stage is not an allow policy for its
            # actions. Evaluate the actual proposal with its own effective risk.
            return (
                approved != "allow"
                or not _direct_owner(ctx)
                or auth.evaluate(ctx, tool, proposal(option))[0] != "allow"
            )

        async def confirm(option: Option):
            await auth.check(
                replace(ctx, require_manual_approval=True),
                tool,
                proposal(option),
            )

        run = Run(
            uid(),
            ctx,
            plan,
            Decision(self.app.llm, settings, plan, auth.secrets),
            active_locale(),
            validate=validate,
            confirm=confirm,
            needs_review=needs_review,
            claim=claim,
        )
        run.reviewed_entry = resuming or (approved == "approve" and not _inspect_only(args))
        self.runs[run.key] = run
        try:
            # A native worker already owns a slot. Queuing a child here could
            # deadlock a pool with concurrency 1.
            if ctx.subagent_run:
                if ctx.goal_id:
                    # An inline GUI call borrows an ordinary worker's slot.
                    # End just this call on pause rather than parking that slot.
                    task = asyncio.create_task(run.execute())
                    self.app.subagents.goals.track_child(
                        ctx.goal_id, task, lambda action: run.stop() if action != "resume" else None
                    )
                    return await task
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
        self.runs.pop(run.key, None)

    async def stop_session(self, ctx: Context):
        cancel = []
        for run in list(self.runs.values()):
            same_caller = (ctx.session, ctx.user_id) == (run.ctx.session, run.ctx.user_id)
            if same_caller or (
                ctx.access.private and (run.ctx.background or run.ctx.routine_event)
            ):
                run.stop()
                if run.key in self.app.subagents.tasks:
                    cancel.append(self.app.subagents.cancel(run.key))
        await asyncio.gather(*cancel)
