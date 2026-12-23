"""Short, declarative programs over a single bound surface and one input budget."""

from __future__ import annotations

import asyncio
import hashlib
from typing import TYPE_CHECKING

from .browser import Browser
from .decision import compact
from .desktop import Desktop
from .options import Option, candidates, editable_focus, evidence, matches_anchor, named_choice
from .perception import ROWS, ResultRows, focused_view, has_identity, key_change, key_surface
from .plan import Halt, Plan, WorkflowStep
from .stream import visible

if TYPE_CHECKING:
    from .runner import Run


class Workflow:
    def __init__(self, plan: Plan):
        self.root = plan
        self.stages = plan.stages()
        self.completed: list[dict] = []
        self.pending_input = False
        self.previous_rows: frozenset[tuple[str, str]] = frozenset()
        self.verified_editor = ""
        self.shortlist = 0
        self.matched_badge = False
        self.echo = plan.echo_buttons

    def can_replan(self, reason: str, phase: str) -> bool:
        # Returning control to the planner must never turn a lost input
        # acknowledgement, permission change or takeover into a retry.
        return bool(
            self.root.target.window
            and not self.pending_input
            and (
                reason
                in {"none", "ambiguous", "uncertain", "precondition", "unverified", "editable"}
                or (
                    phase == "decide"
                    and reason in {"handoff", "model", "invalid", "stale", "provider"}
                )
            )
        )

    def result(self, reason: str) -> dict:
        return {
            "total": len(self.stages),
            "completed": len(self.completed),
            "checkpoints": self.completed,
            "outcome_unknown": self.pending_input,
            **({"candidates": self.shortlist} if self.shortlist else {}),
            **({"selection": "category"} if self.matched_badge else {}),
            **(
                {"stopped_at": len(self.completed) + 1}
                if reason and len(self.completed) < len(self.stages)
                else {}
            ),
        }

    async def execute(self, run: Run, surface: Browser | Desktop, epoch: int):
        # The outer plan is the only grant. Only the current step's narrower
        # action set is available to the chooser and the input boundary.
        owner = surface.site if isinstance(surface, Browser) else surface
        self.completed.clear()
        state = previous = None
        proof = ""
        try:
            for step, stage in zip(self.root.workflow, self.stages, strict=True):
                owner.plan = run.decision.plan = run.plan = stage
                if isinstance(surface, Desktop):
                    surface.choice_labels = frozenset(step.choices)
                    surface.previous_check = previous.verify.check if previous else ""
                    surface.result_rows = None
                    if step.op == "pick":
                        if not previous or not self.verified_editor:
                            raise Halt("precondition")
                        surface.result_rows = ResultRows(
                            previous.allow.fill,
                            self.verified_editor,
                            self.previous_rows,
                            step.category,
                        )
                if step.op == "fill":
                    self.verified_editor = ""
                    self.previous_rows = frozenset()
                start = run.steps
                proof, state = await self.advance(run, surface, epoch, step, state, previous)
                previous = stage
                self.pending_input = False
                self.completed.append(
                    {
                        "op": step.op,
                        "inputs": run.steps - start,
                        "revision": run.stream.revision,
                        "ms": round((asyncio.get_running_loop().time() - run.started) * 1000),
                    }
                )
            # An intermediate checkpoint can never complete the tool request.
            run.proof = proof
        finally:
            owner.plan = run.decision.plan = run.plan = self.root

    @staticmethod
    def checkpoint(run: Run, plan: Plan, state: dict) -> str:
        if plan.verify.check == "transition":
            return ""
        if plan.verify.check == "text":
            # A caption or an editor echo must not authorize the next step.
            lines = state.get("context", state["text"]).splitlines()
            return plan.verify.expected if plan.verify.expected in lines else ""
        if rect := run.stream.viewport(state):
            state = {**state, "controls": [c for c in state["controls"] if visible(c, rect)]}
        return evidence(plan, state)

    async def advance(
        self,
        run: Run,
        surface: Browser | Desktop,
        epoch: int,
        step: WorkflowStep,
        state: dict | None,
        previous: Plan | None,
    ) -> tuple[str, dict]:
        plan = run.plan
        clock = asyncio.get_running_loop().time
        until = clock() + step.wait_ms / 1000
        focusing = None
        sent = False
        stable = None
        rebound = False
        while True:
            # The observation that verified the last step can supply the next
            # candidates. It has not authorized any input yet. The driver must
            # still compare it to a fresh read at dispatch.
            if state is None:
                try:
                    state, _ = await run.observe(surface, epoch)
                except Halt as exc:
                    # Virtualized results may replace a node while AT-SPI
                    # is walking it. Recover only the read, never the input.
                    if (
                        str(exc) != "stale"
                        or rebound
                        or not sent
                        or not isinstance(surface, Desktop)
                        or surface.native.status != "changed_during_read"
                        or surface.native.source != "atspi"
                        or surface.bound != surface.check()
                    ):
                        raise
                    rebound = True
                    surface.takeover()
                    await surface.native.close()
                    await surface.wait_update(0.08)
                    state, _ = await run.observe(surface, epoch)
            run.phase = "verify" if sent else "precondition"
            if state["overflow"]:
                raise Halt("overflow")
            if state.get("modal"):
                raise Halt("handoff")
            if (not sent or step.op == "fill") and not matches_anchor(plan, state):
                raise Halt("precondition")
            controls = state["controls"]
            if self.echo:
                # No blind sequence. All requested keys must be present at
                # the start, the same editor must echo each intermediate
                # character exactly, and the final result is read back.
                if sent and run.prior_view:
                    value = key_change(run.prior_view, state, step.control)
                    last = len(self.completed) == len(self.stages) - 1
                    if value:
                        expected = plan.verify.expected if last else self._prefix(1)
                        if expected and value != expected:
                            raise Halt("input_mismatch")
                        await run.validate()
                        run.guard(epoch)
                        return value, state
                    if clock() >= until:
                        raise Halt("unverified")
                    await surface.wait_update(0.08)
                    state = None
                    continue
                keys = key_surface(state)
                if (
                    not keys
                    or keys[0]["value"] != self._prefix(0)
                    or any(s.control not in keys[1] for s in self.root.workflow)
                ):
                    raise Halt("precondition")
            if sent and plan.verify.check == "transition":
                if await run.verify(surface, epoch, state):
                    proof, run.proof = run.proof, ""
                    await run.validate()
                    run.guard(epoch)
                    return proof, state
            proof = self.checkpoint(run, plan, state)
            if sent and step.op == "fill":
                if isinstance(surface, Desktop):
                    field = editable_focus(controls)
                    if not field or field.get("id") != focusing or field.get("value") != step.fill:
                        proof = ""
                    else:
                        surface.pending_fill = None
                elif not await surface.filled(step.fill):
                    proof = ""
            if proof and (focusing is None or sent):
                if step.op == "fill" and isinstance(surface, Desktop):
                    field = editable_focus(controls)
                    self.verified_editor = field.get("id", "") if field else ""
                await run.validate()
                run.guard(epoch)
                return proof, state
            if step.op != "wait" and not sent:
                if (
                    previous
                    and not self.echo
                    and focusing is None
                    and not self.checkpoint(run, previous, state)
                ):
                    raise Halt("precondition")
                options = run.stream.choices(
                    candidates(plan, state, surface.can_go_back), state, can_zoom=False
                )
                choice = None
                if step.op == "pick":
                    if not isinstance(surface, Desktop) or not surface.result_rows:
                        raise Halt("precondition")
                    field = editable_focus(controls)
                    if not field or field.get("id") != self.verified_editor:
                        raise Halt("precondition")
                    rows = [
                        controls[option.index]
                        for option in options.values()
                        if option.action == "click"
                        and not option.confirm
                        and surface.result_rows.matches(controls[option.index])
                    ]
                    self.shortlist = len(rows)
                    if len(rows) > 12 or any(
                        not has_identity(state["reader"], row) for row in rows
                    ):
                        raise Halt("ambiguous")
                    # A single category match can use the mandatory post-hover
                    # hit test as its second observation. It must cover the
                    # entire candidate set, the query editor and its exact value.
                    # A changed set invalidates dispatch. Never let the model
                    # choose among transient rows or look outside a category.
                    keys = [(r["id"], r["name"], r.get("area", "")) for r in rows]
                    badges = [row for row in rows if surface.result_rows.has_badge(row)]
                    surface.choice_labels = frozenset(row["name"] for row in rows)
                    if len(surface.choice_labels) != len(rows):
                        raise Halt("ambiguous")
                    repeat = bool(keys and keys == stable)
                    if step.category and len(badges) == 1:
                        scope = surface.attention(surface.bound) if surface.bound else None
                        if repeat or (scope and scope.project(surface.tree, plan) is not None):
                            choice = next(
                                option
                                for option in options.values()
                                if option.action == "click"
                                and not option.confirm
                                and controls[option.index] is badges[0]
                            )
                            self.matched_badge = True
                    elif repeat:
                        if step.category and not badges:
                            raise Halt("none")
                        choice = await self.choose(run, surface, epoch, step, state, options)
                    stable = keys
                elif step.op == "choose":
                    choice = await self.choose(run, surface, epoch, step, state, options)
                elif plan.allow.click_label and isinstance(surface, Desktop):
                    target = await surface.locate(state, step.control)
                    if target:
                        run.target_kind = target.source
                        # Never infer input authority from the checkpoint.
                        # The normal action policy rechecks each proposal.
                        choice = (
                            target.propose() if target.point else named_choice(plan, state, options)
                        )
                else:
                    try:
                        choice = named_choice(plan, state, options)
                    except Halt as exc:
                        if str(exc) != "none":
                            raise
                if choice and choice.ambiguous:
                    raise Halt("ambiguous")
                if choice and step.op == "fill":
                    if isinstance(surface, Desktop):
                        # A focus click is a separate input. No refocus or
                        # typing into a replacement editor, even with the same label.
                        if (
                            choice.action == "click"
                            and focusing is None
                            and run.steps + 2 > plan.max_steps
                        ):
                            raise Halt("budget")
                        field = (
                            controls[choice.index]
                            if choice.index >= 0
                            else editable_focus(controls)
                        )
                        if not field or field.get("id") is None:
                            raise Halt("editable")
                        if focusing is not None and field["id"] != focusing:
                            raise Halt("stale")
                        if focusing is not None and choice.action == "click":
                            choice = None
                        focusing = field["id"]
                    else:
                        if not controls[choice.index].get("empty"):
                            raise Halt("editable")
                        focusing = choice.index
                if choice:
                    if choice.action == "fill":
                        self.previous_rows = frozenset(
                            (c.get("id", ""), c["name"]) for c in controls if c["role"] in ROWS
                        )
                    if plan.verify.check == "transition" and step.op in {"pick", "choose"}:
                        plan.allow.control = controls[choice.index]["name"]
                    snapshot = hashlib.sha256(compact(state).encode()).digest()
                    await run.dispatch(surface, epoch, state, snapshot, choice)
                    sent = step.op != "fill" or choice.action == "fill"
                    until = clock() + step.wait_ms / 1000
                    if (
                        choice.action == "fill"
                        and isinstance(surface, Desktop)
                        and surface.native.source == "atspi"
                        and len(self.root.workflow) > len(self.completed) + 1
                        and self.root.workflow[len(self.completed) + 1].op == "pick"
                    ):
                        # The editor often publishes each character before
                        # debounced results. Avoid walking a half-rendered list.
                        await asyncio.sleep(min(0.14, step.wait_ms / 4000))
                        run.guard(epoch)
                    state = None
                    continue

            remaining = until - clock()
            if remaining <= 0:
                if (
                    sent
                    and step.op == "fill"
                    and isinstance(surface, Desktop)
                    and surface.pending_fill is not None
                ):
                    raise Halt("input_mismatch")
                raise Halt(
                    "unverified" if sent or step.op == "wait" or focusing is not None else "none"
                )
            run.phase = "wait"
            run.stream.samples += 1
            await surface.wait_update(min(0.16, remaining))
            state = None
            # Backpressure for continuous repaint. Keep only the latest signal.
            elapsed = clock() - run.sample_started
            if elapsed < 0.025:
                await asyncio.sleep(0.025 - elapsed)

    def _prefix(self, extra: int) -> str:
        return "".join(s.control for s in self.root.workflow[: len(self.completed) + extra])

    @staticmethod
    async def choose(
        run: Run,
        surface: Browser | Desktop,
        epoch: int,
        step: WorkflowStep,
        state: dict,
        options: dict[str, Option],
    ) -> Option | None:
        allowed = {k: options[k] for k in ("none", "handoff")}
        labels = set()
        for key, option in options.items():
            if option.action != "click":
                continue
            name = state["controls"][option.index]["name"]
            dynamic = (
                isinstance(surface, Desktop)
                and step.op == "pick"
                and surface.result_rows
                and not option.confirm
                and surface.result_rows.matches(state["controls"][option.index])
                and (
                    not step.category
                    or surface.result_rows.has_badge(state["controls"][option.index])
                )
            )
            if name in step.choices or dynamic:
                if name in labels or option.ambiguous:
                    raise Halt("ambiguous")
                labels.add(name)
                allowed[key] = option
        if not labels:
            return None

        async def no_capture() -> bytes:
            raise Halt("native")

        run.phase = "decide"
        if isinstance(surface, Desktop):
            state = focused_view(state, frozenset(labels), run.stream.viewport(state))
            if step.op == "pick" and surface.result_rows:
                state["search_query"] = surface.result_rows.query
        try:
            choice = await run.wait_for(
                epoch,
                run.decision.choose(state, no_capture, allowed, run.history),
                surface,
                watch=state,
            )
        except Halt as exc:
            if str(exc) == "invalid_format":
                raise Halt("invalid") from None
            raise
        if choice not in allowed.values():
            raise Halt("invalid")
        if choice.action in {"none", "handoff"}:
            raise Halt(choice.action)
        if (
            step.op == "pick"
            and run.decision.uses_choice()
            and (
                run.decision.probability is None
                or run.decision.probability < 0.85
                or run.decision.margin is None
                or run.decision.margin < 0.4
            )
        ):
            raise Halt("uncertain")
        return choice
