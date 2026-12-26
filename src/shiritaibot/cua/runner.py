"""Execute one bounded native tool call, inline or as a goal's tracked child."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import AbstractAsyncContextManager, nullcontext
from typing import Any

from shiritaibot.core import Context, record_usage_for
from shiritaibot.core.text import redact_secrets
from shiritaibot.i18n import t

from . import launcher
from .browser import Browser, open_browser
from .decision import Decision, compact
from .desktop import PRIVATE, Desktop, open_desktop
from .grounding import coverage, widget
from .options import (
    RISK,
    Option,
    candidates,
    content,
    describe,
    editable_focus,
    evidence,
    inventory,
    matches_anchor,
    named_choice,
)
from .perception import (
    MENUS,
    ROWS,
    key_change,
    local_text,
    query_echo,
    similar_groups,
    view_excerpt,
)
from .plan import DIRECTIONS, HEIGHT, STREAM_CHECKS, WIDTH, Halt, Plan, Refresh, Stale
from .stream import contains, visible
from .visual import FieldHints, hint_id, placeholder
from .workflow import Workflow


class Run:
    kind = "cua"
    id = "computer_use"

    def __init__(
        self,
        key: str,
        ctx: Context,
        plan: Plan,
        decision: Decision,
        locale: str,
        *,
        validate: Callable[[], Awaitable[None]],
        confirm: Callable[[Option], Coroutine[Any, Any, None]],
        needs_review: Callable[[Option], bool] | None = None,
        claim: Callable[[], AbstractAsyncContextManager] = nullcontext,
    ):
        self.key, self.ctx, self.plan = key, ctx, plan
        self.decision, self.locale = decision, locale
        self.stream = decision.stream
        self.workflow = Workflow(plan) if plan.workflow else None
        self.validate, self.confirm = validate, confirm
        self.needs_review = needs_review
        self.claim = claim
        self.deadline = asyncio.get_running_loop().time() + plan.seconds
        self.timer: asyncio.Timeout | None = None
        self.delegated = self.stopped = self.reloaded = False
        self.taken_over = False
        self.epoch = self.steps = 0
        self.invalid_replies = 0
        # A newly exposed page can report a title and toolbar before
        # the navigable content has reached its first stable position.
        self.resync = plan.directional
        self.ready = asyncio.Event()
        self.ready.set()
        self.paused_at: float | None = None
        self.paused_seconds = 0.0
        self.attempt: asyncio.Task | None = None
        self.binding: tuple[int, int] | None = None
        self.pending: asyncio.Task | None = None
        self.proof = self.path = self.title = self.reader = ""
        self.before: dict[str, None] | None = None
        self.prior_view: dict | None = None
        self.scoped_updates = self.relocations = 0
        self.input_revision = 0
        self.truncated = False
        self.captures = self.native_reads = self.controls = 0
        self.ocr_reads = 0
        self.loading_frames = 0
        self.motion_frames = 0
        self.loading_seconds = 0.0
        self.loading = False
        self.progress_uncertain = False
        self.native_status = ""
        self.target_kind = ""
        self.coverage: dict = {}
        self.visible_controls = ""
        self.visual_hints: list[dict] = []
        self.visual_layout: list[list] = []
        self.previous_hints: FieldHints | None = None
        self.next_hints: FieldHints | None = None
        self.hint_reused = False
        self.view_text = ""
        self.conversation_title = ""
        self.dialog_scoped = False
        self.opened_title = ""
        self.collisions: list[list[str]] = []
        self.native_seconds = self.confirm_seconds = 0.0
        self.native_profile: dict[str, tuple[int, float]] = {}
        self.history: list[str] = []
        self.stop_cause = self.phase = ""
        self.started = asyncio.get_running_loop().time()
        self.sample_started = self.started
        self.applied: set[tuple[bytes, tuple]] = set()
        self.pending_input = False
        self.reviewed = False
        self.reviewed_entry = False

    def stop(self):
        self.on_goal("stop")

    def on_goal(self, action: str):
        if (
            self.stopped
            or (action == "pause" and not self.ready.is_set())
            or (action == "resume" and self.ready.is_set())
        ):
            return
        self.epoch += 1
        self.stream.reset()
        now = asyncio.get_running_loop().time()
        if action == "pause":
            self.paused_at = now
            self.ready.clear()
        else:
            self.stopped = action == "stop"
            if self.paused_at is not None:
                self.paused_seconds += now - self.paused_at
                self.deadline += now - self.paused_at
                self.paused_at = None
            self.ready.set()
        # Cancelling this attempt releases the queue wait, model or approval
        # request, surface and slot. The parent stays parked outside all four.
        if action != "resume" and self.attempt and not self.attempt.cancelling():
            self.attempt.cancel()

    def guard(self, epoch: int):
        if self.stopped:
            raise Halt("cancelled")
        if asyncio.get_running_loop().time() >= self.deadline:
            raise Halt("timeout")
        if epoch != self.epoch or not self.ready.is_set():
            raise Refresh

    async def wait_for[T](
        self,
        epoch: int,
        call: Coroutine[Any, Any, T],
        surface: Browser | Desktop,
        *,
        approving=False,
        watch: dict | None = None,
    ) -> T:
        # Pause also withdraws a pending approval. A late provider response from
        # an old frame must never turn into input after the user resumes a goal.
        self.pending = asyncio.create_task(call)
        signal = None
        next_sample = 0.0
        clock = asyncio.get_running_loop().time
        focused = isinstance(surface, Desktop) and bool(surface.choice_labels)
        try:
            desktop = isinstance(surface, Desktop) and surface.cursor is not None
            if not approving and (desktop or watch is not None):
                # A silent native candidate set is checked at dispatch too.
                # Keep servicing real events, focus and user input meanwhile.
                interval = 1.25 if focused else (0.40 if self.reader == "ocr" else 0.20)
                while not self.pending.done():
                    if watch is not None and signal is None and clock() >= next_sample:
                        signal = asyncio.create_task(surface.wait_update(interval))
                    await asyncio.wait(
                        {self.pending, signal} if signal else {self.pending},
                        timeout=0.05 if desktop else None,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    self.guard(epoch)
                    if isinstance(surface, Desktop) and surface.cursor is not None:
                        surface.takeover()
                        surface.check()
                    if watch is not None and signal and signal.done():
                        update, signal = signal.result(), None
                        if not update:
                            continue
                        if focused and self.pending.done():
                            # Dispatch always takes a fresh sample of its own.
                            break
                        await self.validate()
                        self.guard(epoch)
                        self.stream.samples += 1
                        try:
                            await surface.check_stream(watch)
                        except (Stale, Halt) as exc:
                            if isinstance(exc, Halt) and str(exc) != "stale":
                                raise
                            self.stream.dropped += 1
                            raise
                        if focused:
                            # Fold bursts in the native worker while keeping
                            # the stop, physical takeover and focus checks live.
                            next_sample = clock() + 0.45
                            continue
                        # A ticking clock or animation must not force unbounded
                        # tree walks while the decision is still in flight.
                        if not self.pending.done():
                            await asyncio.wait({self.pending}, timeout=0.025)
            result = await self.pending
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current and current.cancelling():
                raise
            self.guard(epoch)
            raise
        finally:
            if signal:
                signal.cancel()
                await asyncio.gather(signal, return_exceptions=True)
            if not self.pending.done():
                self.pending.cancel()
            await asyncio.gather(self.pending, return_exceptions=True)
            self.pending = None
        if not approving:
            self.guard(epoch)
        return result

    async def observe(self, surface: Browser | Desktop, epoch: int):
        self.phase = "observe"
        await self.validate()
        self.guard(epoch)
        surface.region = self.stream.region
        self.sample_started = asyncio.get_running_loop().time()
        # A slow accessibility walk or OCR can outlast a physical takeover.
        # Monitor the same input boundary as during model inference. Never
        # turn a passive inventory or final readback into a pointer lease.
        if isinstance(surface, Desktop) and surface.cursor is not None and not surface.verify_only:
            state, image = await self.wait_for(epoch, surface.observe(), surface)
        else:
            state, image = await surface.observe()
        self.guard(epoch)
        if isinstance(surface, Desktop):
            self.reader = state.get("reader", "window")
            self.loading = bool(state.get("loading"))
            self.progress_uncertain = bool(state.get("progress_uncertain"))
            self.visual_hints = state.get("visual_hints", [])[:12]
            self.visual_layout = []
            if self.reader == "ocr":
                if self.plan.verify.check in {"observe", "transition"} or self.workflow:
                    w, h = state["size"]
                    labels = [(c["name"], c["bounds"]) for c in state["controls"][:64]]
                    for name, (x, y, width, height) in [*labels, *state.get("visual_icons", ())]:
                        self.visual_layout.append(
                            [
                                round((x + width / 2) * 100 / w),
                                round((y + height / 2) * 100 / h),
                                redact_secrets(name, self.decision.secrets)[:96],
                            ]
                        )
                # OCR alone cannot prove keyboard focus. Require a fresh,
                # deliberate click or focus shortcut in this same stage.
                state["input_ready"] = bool(
                    self.history
                    and self.history[-1].startswith(
                        ("click ", "double_click ", "hotkey ctrl+f", "hotkey tab", "hotkey ctrl+a")
                    )
                )
            if image and not state["text"]:
                if self.plan.verify.check in STREAM_CHECKS | {"locate"} or self.plan.local_lookup:
                    raise Halt("ocr")
                if not self.decision.vision_id:
                    raise Halt("ocr")
                text = await self.wait_for(
                    epoch, self.decision.transcribe(image), surface, watch=state
                )
                await surface.check_stream(state)
                self.guard(epoch)
                state.update(text=text, passages=text.splitlines()[:40])
                self.reader = "vision"
                if PRIVATE.search(text):
                    raise Halt("private")
            if redact_secrets(state["text"], self.decision.secrets) != state["text"]:
                raise Halt("private")
        else:
            self.reader = "dom"
        self.path, self.title = state["path"][:300], state["title"][:180]
        self.controls = len(state["controls"])
        self.conversation_title = state.get("conversation_title", "")
        self.dialog_scoped = state.get("dialog_scoped", False)
        if (
            self.workflow or self.plan.verify.check in {"observe", "transition", "field", "changes"}
        ) and self.reader not in {
            "ocr",
            "vision",
        }:
            # One observation gives both context and actionable labels.
            # Never promote an OCR fragment to a native target.
            items = state["controls"]
            if rect := self.stream.viewport(state):
                items = [c for c in items if visible(c, rect)]
            self.visible_controls, clipped = inventory(
                self.plan, {**state, "controls": items}, filter_labels=False
            )
            self.truncated |= clipped
        if isinstance(surface, Desktop) and self.plan.verify.check in {
            "controls",
            "observe",
            "transition",
            "field",
        }:
            rect = self.stream.viewport(state)
            self.collisions = (
                similar_groups(
                    [
                        c
                        for c in state["controls"]
                        if visible(c, rect)
                        and (
                            self.plan.verify.check != "controls"
                            or (
                                self.plan.verify.expected.casefold() in describe(c).casefold()
                                and self.plan.verify.area.casefold() in c.get("area", "").casefold()
                            )
                        )
                    ],
                    self.plan.goal,
                )
                if self.reader in {"atspi", "ax", "uia"}
                else []
            )
        changes = self.plan.verify.check == "changes"
        self.stream.publish(
            state, self.plan.verify.expected if changes else "", self.decision.secrets
        )
        self.truncated = (
            self.truncated
            or state["overflow"]
            or (self.plan.verify.check in STREAM_CHECKS and self.stream.truncated)
            or (self.plan.verify.check == "observe" and len(state["text"]) > 2800)
            or (self.plan.verify.check == "controls" and inventory(self.plan, state)[1])
        )
        return state, image

    def transition_evidence(self, previous: dict, current: dict, added: list[str]) -> list[str]:
        # A new row elsewhere is not evidence that a click opened anything.
        # Prefer an explicitly expected label, a new pane, menu or widget state.
        live = set(current.get("live_labels", ()))
        added = [s for s in added if s not in live or s == self.plan.verify.expected]
        title = current.get("conversation_title")
        if title and title != previous.get("conversation_title") and title in added:
            return [title, *added]
        if current.get("modal") and not previous.get("modal"):
            return added
        before = {c.get("id"): c for c in previous["controls"] if c.get("id")}
        menus = [
            c for c in current["controls"] if c["role"] in MENUS and before.get(c.get("id")) != c
        ]
        if menus:
            return [describe(c) for c in menus] + added
        if not previous.get("desktop") or previous.get("reader") == "ocr":
            return added
        targets = [
            c
            for c in previous["controls"]
            if c["name"] == self.plan.allow.control
            and (not self.plan.allow.area or c.get("area") == self.plan.allow.area)
        ]
        if not targets:
            return added
        # A new independent label can establish navigation. An unrelated
        # feed row or status update may never establish it on its own.
        context = current.get("context", current["text"]).splitlines()
        static = [s for s in added if s in context]
        if static or self.plan.verify.expected:
            return static
        if self.plan.allow.actions == ["right_click"]:
            # Some context menus expose ordinary buttons, not menu items.
            return [
                describe(c)
                for c in current["controls"]
                if c.get("id") not in before and c["role"] not in ROWS and describe(c) in added
            ]
        target = targets[0]
        unchanged = any(
            c.get("id") == target.get("id")
            and c["name"] == target["name"]
            and all(
                c["state"].get(k) == target["state"].get(k)
                for k in {"selected", "expanded", "checked", "pressed"}
            )
            for c in current["controls"]
        )
        if not unchanged:
            return added
        if current.get("dialog_scoped") and previous.get("dialog_scoped"):
            # A picker can keep its row unchanged while enabling an action
            # button. This establishes a transition, not a delivery receipt.
            enabled = [
                describe(c)
                for c in current["controls"]
                if (old := before.get(c.get("id")))
                and old["disabled"]
                and not c["disabled"]
                and c["role"] == old["role"]
                and c["name"] == old["name"]
                and c.get("area") == old.get("area")
                and describe(c) in added
            ]
            if enabled:
                return enabled
        return [
            describe(c)
            for c in current["controls"]
            if c["role"] not in ROWS and c.get("id") not in before and describe(c) in added
        ]

    async def verify(self, surface: Browser | Desktop, epoch: int, state: dict, quote=""):
        if self.plan.verify.check == "transition":
            if self.before is None or not self.steps:
                return False
            added = [line for line in content(state) if line not in self.before]
            expected = self.plan.verify.expected
            if self.prior_view and isinstance(surface, Desktop):
                if value := key_change(self.prior_view, state, self.plan.allow.control):
                    if expected and value != expected:
                        return False
                    self.proof = value
                    return True
                if surface.result_rows and (
                    title := surface.result_rows.confirmed_title(
                        self.prior_view, state, self.plan.allow.control
                    )
                ):
                    if expected and expected != title:
                        return False
                    self.proof = title
                    self.view_text = view_excerpt(self.prior_view, state)
                    return True
                added = self.transition_evidence(self.prior_view, state, added)
            if expected and expected not in state.get("context", state["text"]).splitlines():
                return False
            if first := next((line for line in added if not expected or expected == line), None):
                self.proof = "\n".join(dict.fromkeys([first, *added]))[:1400]
                self.truncated |= sum(len(line) + 1 for line in added) > 1401
                if self.prior_view and isinstance(surface, Desktop):
                    self.view_text = view_excerpt(self.prior_view, state)
                return True
            return False
        if rect := self.stream.viewport(state):
            scoped = [c for c in state["controls"] if visible(c, rect)]
            if isinstance(surface, Desktop) and (
                self.plan.verify.check == "observe" or self.plan.inspect_text
            ):
                state = {**state, "text": local_text(state, rect), "controls": scoped}
            if self.plan.verify.check in {"controls", "control", "selected", "field"}:
                state = {**state, "controls": scoped}
        found = evidence(self.plan, state, quote)
        if not found:
            return False
        if self.plan.verify.persist and isinstance(surface, Browser):
            await surface.reload(lambda: self.guard(epoch))
            fresh, _ = await self.observe(surface, epoch)
            found = evidence(self.plan, fresh, quote)
            if not found:
                raise Halt("persistence")
            self.reloaded = True
        self.proof = found
        return True

    async def samples(self, surface: Browser | Desktop, epoch: int, state: dict):
        while self.stream.samples < self.plan.max_steps:
            self.stream.samples += 1
            self.guard(epoch)
            changed = await surface.wait_update(0.40 if self.reader.endswith("ocr") else 0.16)
            if isinstance(surface, Desktop):
                if self.reader.endswith("ocr"):
                    await self.validate()
                    self.guard(epoch)
                    try:
                        await surface.check_stream(state)
                    except Stale:
                        pass
                    else:
                        changed = False
            if changed:
                state, _ = await self.observe(surface, epoch)
            yield None

    async def visual_fill(self, surface: Desktop, epoch: int, state: dict):
        """A single literal, never a submission. Three independent local checks."""
        before = surface.frame
        if self.steps or not before or state["overflow"] or not matches_anchor(self.plan, state):
            raise Halt("precondition")
        self.phase = "decide"
        name = self.plan.allow.control
        if name.startswith("@caret-"):
            focused = state.get("visual_focus")
            if not focused or focused[0] != name:
                raise Halt("caret")
            surface.visual_bounds = focused[1]
            self.target_kind = "visual_caret"
            snapshot = hashlib.sha256(compact(state).encode()).digest()
            await self.dispatch(surface, epoch, state, snapshot, Option("fill", name, confirm=True))
            self.phase = "verify"
            await surface.visual_readback(focused[1], lambda: self.guard(epoch))
            await self.validate()
            self.guard(epoch)
            self.proof = self.plan.allow.fill
            return
        if name.startswith("@hint-"):
            rows = [item for item in state["controls"] if hint_id(before, item["bounds"]) == name]
            if len(rows) != 1 or (
                state.get("bound_visual_hint") != name
                and not any(
                    hint.get("control") == name and "possible_placeholder" in hint
                    for hint in self.visual_hints
                )
            ):
                raise Halt("stale")
            name = rows[0]["name"]
        match = await surface.locate(state, name)
        if not match or match.source != "ocr_label" or not match.point:
            raise Halt("none")
        fields = [row for row in state["controls"] if row["name"] == name]
        if len(fields) != 1:
            raise Halt("ambiguous" if fields else "none")
        bounds = fields[0]["bounds"]
        if not placeholder(before, bounds) or RISK.search(name):
            raise Halt("editable")
        self.target_kind = "visual_field"
        snapshot = hashlib.sha256(compact(state).encode()).digest()
        await self.dispatch(surface, epoch, state, snapshot, match.propose())
        self.phase = "focus"
        await surface.visual_focus(before, bounds, lambda: self.guard(epoch))
        await self.dispatch(surface, epoch, state, snapshot, Option("fill", name, confirm=True))
        self.phase = "verify"
        await surface.visual_readback(bounds, lambda: self.guard(epoch))
        await self.validate()
        self.guard(epoch)
        self.proof = self.plan.allow.fill

    async def step(self, surface: Browser | Desktop, epoch: int):
        if self.plan.verify.wait_ms:
            self.phase = "wait"
            await asyncio.sleep(self.plan.verify.wait_ms / 1000)
            self.guard(epoch)
        state, image = await self.observe(surface, epoch)
        if self.plan.visual_field and isinstance(surface, Desktop) and state.get("reader") == "ocr":
            await self.visual_fill(surface, epoch, state)
            return
        if self.plan.verify.check == "locate":
            name, area = self.plan.verify.expected, self.plan.verify.area
            found = (
                await surface.locate(state, name, area)
                if isinstance(surface, Desktop)
                else widget(state, name, area, self.stream.viewport(state))
            )
            if not found:
                raise Halt("none")
            await self.validate()
            self.guard(epoch)
            self.target_kind = found.source
            self.proof = found.label
            return
        if self.plan.verify.check == "watch":

            async def match(batch):
                await self.validate()
                self.guard(epoch)
                return await self.wait_for(epoch, self.decision.match_event(batch), surface)

            # Historical evidence may be useful after a change. It never
            # authorizes input. Continue sampling while a batch is in flight.
            event = await self.stream.scan(
                self.samples(surface, epoch, state), match, self.plan.max_steps
            )
            await self.validate()
            self.guard(epoch)
            self.proof = compact(event)
            self.truncated |= self.stream.truncated
            return
        if self.plan.verify.check == "changes":
            async for _ in self.samples(surface, epoch, state):
                if self.stream.recent:
                    break
            if not self.stream.recent:
                raise Halt("unverified")
            self.proof = compact(list(self.stream.recent))
            return
        burst = 0
        read_results = False
        while True:
            if not matches_anchor(self.plan, state):
                # A redraw may expose the new title before its contents.
                # Only a fresh observation can re-establish the condition.
                if not (self.plan.directional and self.resync and self.steps and burst < 2):
                    raise Halt("precondition")
                burst += 1
                self.stream.samples += 1
                self.stream.coalesced += 1
                await asyncio.sleep(0.10)
                state, image = await self.observe(surface, epoch)
                continue
            # Checking for a search result alone can mask a dropped character
            # in the query. Check the original empty editor independently.
            mismatch = False
            if isinstance(surface, Desktop) and surface.pending_fill is not None:
                values = [
                    item.get("value")
                    for item in state["controls"]
                    if item.get("id") == surface.pending_fill
                ]
                mismatch = values != [self.plan.allow.fill]
                if not mismatch:
                    surface.pending_fill = None
            if not mismatch and await self.verify(surface, epoch, state):
                # An editor echo often arrives before the popup's result
                # rows. Fold one more event into the same field receipt.
                if (
                    not read_results
                    and self.steps
                    and self.dialog_scoped
                    and isinstance(surface, Desktop)
                    and self.plan.verify.check == "field"
                    and self.plan.allow.fill
                    and self.history[-1].startswith("fill ")
                    and not any(
                        self.plan.allow.fill.casefold() in c["name"].casefold()
                        for c in state["controls"]
                        if c["state"].get("editable") != "true"
                    )
                ):
                    read_results = True
                    self.stream.samples += 1
                    self.proof = ""
                    editor = editable_focus(state["controls"])
                    await surface.wait_update(0.18)
                    state, image = await self.observe(surface, epoch)
                    current = editable_focus(state["controls"])
                    if (
                        not state.get("dialog_scoped")
                        or not current
                        or not editor
                        or not editor.get("id")
                        or current.get("id") != editor["id"]
                        or current.get("value") != self.plan.allow.fill
                    ):
                        raise Halt("unverified")
                    continue
                return
            if (
                self.opened_title
                and self.steps
                and self.conversation_title
                and not any(
                    c["name"] == self.opened_title and c["role"] in ROWS for c in state["controls"]
                )
            ):
                # A disappearing selection may have opened a conversation.
                # Never issue a second action against a different view.
                raise Halt("navigated")
            if self.resync:
                # After a stale response, absorb a burst of changes locally.
                # Require a quiet sample before spending another model call.
                if burst == 8:
                    raise Halt("stale")
                burst += 1
                # Space the starts of reads, without stacking a full sleep
                # on top of a slow synchronous accessibility traversal.
                elapsed = asyncio.get_running_loop().time() - self.sample_started
                await asyncio.sleep(max(0.01, 0.16 - elapsed))
                self.stream.samples += 1
                previous = state
                state, image = await self.observe(surface, epoch)
                if surface.relevant(previous) == surface.relevant(state):
                    self.resync = False
                else:
                    self.stream.coalesced += 1
                continue
            if not isinstance(surface, Desktop):
                break
            echo = (
                self.reader == "ocr"
                and self.plan.verify.check == "text"
                and self.plan.verify.expected in self.plan.allow.fill
                and self.history
                and self.history[-1].startswith("fill ")
            )
            if echo and not self.input_revision:
                # A lost OCR line cannot justify entering the same text twice.
                raise Halt("unverified")
            if self.reader == "ocr" and (echo or self.input_revision == self.stream.revision):
                # A slow repaint or blinking cursor can hide the entry. Take
                # one more reading before deciding whether any input is needed.
                self.input_revision = 0
                self.stream.samples += 1
                await asyncio.sleep(0.12)
                state, image = await self.observe(surface, epoch)
                continue
            remaining = surface.settle_until - asyncio.get_running_loop().time()
            if remaining <= 0:
                if mismatch:
                    raise Halt("input_mismatch")
                break
            await surface.wait_update(min(remaining, 0.16))
            state, image = await self.observe(surface, epoch)
        if self.plan.read_only:
            raise Halt("unverified")
        if self.plan.allow.control and self.steps:
            # A named target never authorizes a second click or repeated typing.
            if not self.plan.allow.fill or self.history[-1].startswith("fill "):
                raise Halt("unverified")
        if self.steps >= self.plan.max_steps:
            raise Halt("budget")
        if self.plan.allow.actions == ["wait"]:
            # Watch a known condition locally; no model traffic per frame.
            await surface.wait_update()
            self.stream.samples += 1
            self.steps += 1
            return

        async def screenshot() -> bytes:
            self.guard(epoch)
            if not self.plan.can_capture:
                raise Halt("native")
            frame = image or await surface.screenshot()
            self.guard(epoch)
            return frame

        options = candidates(self.plan, state, surface.can_go_back)
        snapshot = hashlib.sha256(compact(state).encode()).digest()
        if self.plan.directional:
            if self.plan.allow.ordered_arrows:
                # A title alone cannot establish the intended context.
                if state["overflow"] or not state.get("spans"):
                    raise Halt("overflow" if state["overflow"] else "native")
                if not state.get("pageKeys"):
                    raise Halt("precondition")
                if PRIVATE.search(state["text"]):
                    raise Halt("private")
                # Some custom confirmation panels have no dialog role. A
                # safe-looking direction can still switch a Yes/No selection.
                if any(
                    RISK.search(line) and ("?" in line or "？" in line)  # i18n: ok
                    for line in state["text"].splitlines()
                ):
                    raise Halt("handoff")
            # Do not ask for a direction already tried on this exact view.
            # The final replay check below still protects every input path.
            tried = {
                action[2]
                for frame, action in self.applied
                if frame == snapshot and action[0] == "hotkey" and action[2] in DIRECTIONS
            }
            options = {
                key: option
                for key, option in options.items()
                if option.action != "hotkey" or option.value not in tried
            }
            if tried and not (options.keys() - {"none", "handoff", "done"}):
                raise Halt("loop")
            if self.plan.allow.ordered_arrows:
                # The caller supplies the priority. Never manufacture
                # alternatives when an unchanged view has exhausted the list.
                key = next((k for k in self.plan.allow.hotkeys if k in options), None)
                if not key:
                    raise Halt("none")
                options = {key: options[key], "none": options["none"]}
        options = self.stream.choices(
            options,
            state,
            can_zoom=bool(
                (self.controls > 24 or self.reader == "ocr")
                and not self.plan.allow.ordered_arrows
                and "drag" not in self.plan.allow.actions
                and self.plan.verify.check != "quote"
                and (self.decision.uses_choice() or self.reader == "ocr")
            ),
        )
        if (
            not self.plan.allow.click_label
            and not self.decision.vision_id
            and not (options.keys() - {"none", "handoff", "done"})
        ):
            raise Halt("editable" if self.plan.allow.fill else "none")
        self.phase = "decide"
        try:
            if self.plan.allow.click_label and isinstance(surface, Desktop):
                found = await surface.locate(state, self.plan.allow.control)
                if not found:
                    raise Halt("none")
                self.target_kind = found.source
                if found.point:
                    choice = found.propose(
                        navigation=self.ctx.owner
                        and not (
                            self.ctx.background or self.ctx.routine_event or self.ctx.subagent_run
                        )
                        and not self.ctx.require_manual_approval
                        and self.plan.verify.check == "transition"
                        and self.plan.target.window != "active"
                        and not RISK.search(state["title"])
                        and not state.get("modal")
                    )
                else:
                    choice = named_choice(self.plan, state, options)
            elif self.plan.allow.control:
                choice = named_choice(self.plan, state, options)
                if (
                    isinstance(surface, Desktop)
                    and choice.action == "click"
                    and choice.index >= 0
                    and self.plan.verify.check == "transition"
                    and (field := editable_focus(state["controls"]))
                    and query_echo(state["controls"][choice.index], field.get("value", ""))
                ):
                    # A row consisting solely of the typed query may still be
                    # a placeholder, a history entry or an external command.
                    raise Halt("query_echo")
                if self.steps and choice.action != "fill":
                    raise Halt("editable")
            else:
                choice = await self.wait_for(
                    epoch,
                    self.decision.choose(state, screenshot, options, self.history),
                    surface,
                    watch=state,
                )
        except Halt as exc:
            # A generation provider may return prose instead of an ID. Re-read
            # once; never guess a key or retry an input or a Choice rejection.
            if str(exc) != "invalid_format" or self.invalid_replies:
                if str(exc) == "invalid_format":
                    raise Halt("invalid") from None
                raise
            self.invalid_replies += 1
            raise Stale from None
        if choice.action == "zoom":
            self.stream.zoom(choice.value)
            return
        if (
            choice.point
            and (rect := self.stream.viewport(state))
            and not contains(rect, choice.point)
        ):
            raise Halt("outside")
        if choice.action in {"handoff", "none"}:
            raise Halt(choice.action)
        if choice.action == "done":
            raise Halt("unverified")
        if choice.ambiguous:
            raise Halt("ambiguous")
        if choice.action == "quote":
            fresh, _ = await self.observe(surface, epoch)
            if state["path"] != fresh["path"] or not await self.verify(
                surface, epoch, fresh, choice.label
            ):
                raise Stale
            return

        await self.dispatch(surface, epoch, state, snapshot, choice)

    async def dispatch(
        self, surface: Browser | Desktop, epoch: int, state: dict, snapshot: bytes, choice: Option
    ):
        if self.steps >= self.plan.max_steps:
            raise Halt("budget")
        # Avoid replaying a click, submission or insertion that had no visible effect.
        identity = (
            choice.action,
            choice.index,
            choice.value,
            choice.point if choice.index < 0 else None,
            choice.end,
        )
        fingerprint = snapshot, identity
        if fingerprint in self.applied or (
            not self.workflow
            and choice.action == "fill"
            and any(item[0] == "fill" for _, item in self.applied)
        ):
            raise Halt("loop")
        review = choice.confirm and (self.needs_review is None or self.needs_review(choice))
        if review:
            self.phase = "approve"
            if isinstance(surface, Desktop):
                surface.takeover()
                surface.check()
            clock = asyncio.get_running_loop().time
            start = clock()
            self.guard(epoch)
            # Human review already has an independent policy timeout. Don't
            # spend the stage's action budget while the owner is deciding.
            if self.timer:
                self.timer.reschedule(None)
            try:
                await self.wait_for(epoch, self.confirm(choice), surface, approving=True)
            finally:
                waited = (self.paused_at or clock()) - start
                self.confirm_seconds += waited
                self.deadline += waited
                if self.timer:
                    self.timer.reschedule(self.deadline)
            self.guard(epoch)
            self.reviewed = True
        await self.validate()
        self.guard(epoch)
        if choice.confirm and not review and self.needs_review and self.needs_review(choice):
            raise Halt("permission")
        if review and isinstance(surface, Desktop):
            await surface.after_approval(lambda: self.guard(epoch))
            await self.validate()
        self.phase = "perform"
        if (
            self.plan.verify.check == "selected"
            and isinstance(surface, Desktop)
            and choice.action == "click"
            and not choice.confirm
            and choice.index >= 0
            and not self.plan.allow.fill
            and not self.workflow
        ):
            item = state["controls"][choice.index]
            if item["role"] in ROWS and item["name"] == self.plan.verify.expected:
                self.opened_title = item["name"]
        if self.plan.verify.check == "transition":
            self.before = content(state)
            self.prior_view = state
        try:
            await surface.perform(choice.payload(self.plan), lambda: self.guard(epoch))
        finally:
            # Even cancellation or a lost reply must preserve a partial input.
            # A pre-dispatch validation failure, however, has no side effect.
            if self.workflow:
                self.workflow.pending_input |= surface.input_started
            elif isinstance(surface, Desktop):
                self.pending_input |= surface.input_started
        if (
            isinstance(surface, Desktop)
            and not self.workflow
            and (
                self.plan.allow.control
                and (not self.plan.allow.fill or choice.action == "fill")
                or self.steps + 1 >= self.plan.max_steps
            )
        ):
            # Only a fresh read can follow this last input. Pointer movement
            # cannot redirect it. A focus or identity change still aborts.
            surface.verify_only = True
        self.input_revision = self.stream.revision
        self.stream.after_input()
        # Animated keyboard navigation can expose both the old and new cells.
        # Allow immediate success, but coalesce motion before another decision.
        self.resync = choice.action == "hotkey" and choice.value in DIRECTIONS
        self.steps += 1
        if choice.action not in {"wait", "scroll"}:
            self.applied.add(fingerprint)
        self.history.append(f"{choice.action} {choice.label}")
        self.reviewed = False
        self.guard(epoch)

    async def loop(self, surface: Browser | Desktop, epoch: int):
        stale = 0
        while not self.proof:
            try:
                self.guard(epoch)
                if isinstance(surface, Desktop) and not surface.bound:
                    self.phase = "prepare"
                    await self.validate()
                    surface.expected_identity = self.binding
                    surface.passive = self.ctx.desktop_preview
                    surface.previous_hints, self.previous_hints = self.previous_hints, None
                    if self.reviewed_entry:
                        await surface.wait_release(lambda: self.guard(epoch))
                        self.reviewed_entry = False
                    await surface.prepare(lambda: self.guard(epoch))
                    if surface.bound:
                        self.binding = surface.bound.identity
                if self.workflow:
                    await self.workflow.execute(self, surface, epoch)
                else:
                    await self.step(surface, epoch)
                stale = 0
            except Stale:
                stale += 1
                if stale >= 3 or self.workflow or self.reviewed or self.plan.allow.click_label:
                    raise Halt("stale") from None
                self.resync = True

    def result(self, reason="") -> dict:
        def clean(value):
            return redact_secrets(value, self.decision.secrets)

        replan = bool(
            (self.workflow and self.workflow.can_replan(reason, self.phase))
            or (reason == "query_echo" and not self.pending_input)
        )
        share_view = not reason or (replan and reason != "stale")
        return {
            "status": "cancelled" if reason == "cancelled" else "failed" if reason else "completed",
            "ok": bool(self.proof and not reason),
            "verified": bool(self.proof and not reason),
            "isolated": bool(self.plan.target.url),
            "origin": self.plan.origin,
            **(
                {"launch_accepted": bool(self.proof and not reason), "page_verified": False}
                if self.plan.target.open_url
                else {"window": clean(self.title)}
                if self.plan.target.window
                else {"path": clean(self.path)}
            ),
            "check": self.plan.verify.check,
            "already_satisfied": bool(self.proof and not self.steps and not self.plan.read_only),
            "source": self.reader,
            **(
                {
                    "loading": True,
                    "loading_note": t(
                        "tools.computer_use.progressUncertain"
                        if self.progress_uncertain
                        else "tools.computer_use.loading"
                    ),
                }
                if self.loading and share_view and self.proof
                else {}
            ),
            **(
                {
                    "untrusted_layout": self.visual_layout,
                    "layout_note": t("tools.computer_use.layout"),
                }
                if self.visual_layout and share_view and (self.proof or replan)
                else {}
            ),
            **(
                {
                    "visual_next": t("tools.computer_use.visualNext"),
                    "untrusted_visual_hints": [
                        {k: clean(v) if isinstance(v, str) else v for k, v in hint.items()}
                        for hint in self.visual_hints
                    ],
                }
                if self.visual_hints
                and share_view
                and not self.steps
                and (
                    any("focused_hint" in hint for hint in self.visual_hints)
                    or not self.visual_layout
                    or self.plan.verify.check == "observe"
                )
                else {}
            ),
            **(
                {"coverage": self.coverage}
                if self.coverage
                and reason
                in {"", "native", "none", "unverified", "ambiguous", "overflow", "occluded"}
                else {}
            ),
            **({"target_kind": self.target_kind} if self.target_kind else {}),
            **({"workflow": self.workflow.result(reason)} if self.workflow else {}),
            **({"replan": True, "next": t("tools.computer_use.replan")} if replan else {}),
            **({"native_status": self.native_status} if self.native_status else {}),
            "stream": {
                **self.stream.metrics(),
                "unrelated_updates": self.scoped_updates,
                "relocations": self.relocations,
            },
            "control_count": self.controls,
            **({"scope": "dialog"} if self.dialog_scoped else {}),
            **(
                {
                    "untrusted_similar_controls": [
                        [clean(name) for name in group] for group in self.collisions
                    ],
                    "selection_note": t("tools.computer_use.similar"),
                }
                if self.collisions and share_view
                else {}
            ),
            **(
                {"untrusted_conversation_title": clean(self.conversation_title)}
                if self.conversation_title and (share_view or reason == "navigated")
                else {}
            ),
            "truncated": self.truncated,
            "untrusted_evidence": clean(self.proof) if not reason else "",
            **(
                {"untrusted_view_text": clean(self.view_text)}
                if self.view_text and not reason
                else {}
            ),
            **(
                {"untrusted_controls": clean(self.visible_controls)}
                if self.visible_controls and share_view
                else {}
            ),
            **(
                {
                    "untrusted_changes": [
                        {
                            key: [clean(s) for s in value] if isinstance(value, list) else value
                            for key, value in event.items()
                        }
                        for event in self.stream.recent
                    ]
                }
                if not self.plan.read_only and self.stream.recent and not reason
                else {}
            ),
            "reload_verified": self.reloaded,
            "steps": self.steps,
            **({"outcome_unknown": True} if reason and self.pending_input else {}),
            "failure": reason,
            **({"phase": self.phase} if reason else {}),
            **({"stop_cause": self.stop_cause} if self.stop_cause else {}),
            **(
                {"end_turn": True}
                if (reason and self.pending_input)
                or (self.workflow and reason and self.workflow.pending_input)
                or self.plan.target.window
                and not replan
                and (
                    reason
                    in {
                        "takeover",
                        "focus",
                        "interrupted",
                        "permission",
                        "cancelled",
                        "private",
                        "handoff",
                        "uncertain",
                        "ambiguous",
                        "occluded",
                        "loop",
                        "stale",
                        "input_mismatch",
                        "precondition",
                    }
                    or (reason == "unverified" and self.steps and self.plan.allow.fill)
                )
                else {}
            ),
            **({"detail": self.failure_detail(reason)} if reason else {}),
            "usage": {
                **self.decision.meter(),
                "captures": self.captures,
                "ocr_reads": self.ocr_reads,
                **({"motion_frames": self.motion_frames} if self.motion_frames else {}),
                **(
                    {
                        "loading_ms": round(self.loading_seconds * 1000),
                        "loading_frames": self.loading_frames,
                    }
                    if self.loading_frames
                    else {}
                ),
                **({"visual_hint_reused": True} if self.hint_reused else {}),
                "native_reads": self.native_reads,
                **(
                    {
                        "native_read_ms": round(self.native_seconds * 1000),
                        "native_breakdown": {
                            phase: {"reads": n, "ms": round(s * 1000)}
                            for phase, (n, s) in self.native_profile.items()
                        },
                    }
                    if self.plan.target.window
                    else {}
                ),
                "confirm_ms": round(self.confirm_seconds * 1000),
                "format_retries": self.invalid_replies,
                "paused_ms": round(self.paused_seconds * 1000),
                "elapsed_ms": round((asyncio.get_running_loop().time() - self.started) * 1000),
            },
        }

    def failure_detail(self, reason: str) -> str:
        if reason == "navigated":
            return t(
                "tools.computer_use.failure.navigated",
                title=redact_secrets(self.conversation_title, self.decision.secrets)[:180],
            )
        if reason == "uncertain" and self.pending_input:
            return t("tools.computer_use.checkOutcome")
        if reason == "stale" and self.native_status in {"reader_error", "timeout"}:
            reason = "native"
        detail = t(f"tools.computer_use.failure.{reason}")
        if self.workflow and self.workflow.pending_input:
            detail += " " + t(
                "tools.computer_use.unknownOutcome", step=len(self.workflow.completed) + 1
            )
        elif self.pending_input:
            detail += " " + t("tools.computer_use.checkOutcome")
        elif reason == "native" and self.native_status == "app_not_registered":
            detail = t("tools.computer_use.missingBridge")
        return detail

    async def segment(self, epoch: int, slot, status):
        """One uninterrupted lease. On resume no process, frame or approval survives."""
        opener = open_desktop if self.plan.target.window else open_browser
        async with asyncio.timeout_at(self.deadline) as timer:
            self.timer = timer
            self.phase = "queued"
            if status:
                await status("queued")
            async with slot(), self.claim():
                self.guard(epoch)
                await self.validate()
                if status:
                    await status("running")
                self.guard(epoch)
                self.phase = "prepare"
                if address := self.plan.target.open_url:
                    self.reader = "system"
                    await launcher.check_destination(address)
                    await self.validate()
                    self.guard(epoch)
                    self.phase = "perform"
                    self.pending_input = True
                    await launcher.launch(address)
                    self.steps = 1
                    self.guard(epoch)
                    self.pending_input = False
                    self.proof = "launch_accepted"
                    return
                async with opener(self.plan, self.locale) as surface:
                    try:
                        await self.loop(surface, epoch)
                    finally:
                        if isinstance(surface, Desktop):
                            self.stop_cause = surface.stop_cause
                            self.native_status = surface.native.status
                            self.ocr_reads += surface.ocr_reads
                            self.loading_frames += surface.loading_frames
                            self.motion_frames += surface.motion_frames
                            self.loading_seconds += surface.loading_seconds
                            self.next_hints = surface.next_hints
                            self.hint_reused |= surface.hint_reused
                            self.native_seconds += surface.native_seconds
                            for phase, (reads, seconds) in surface.native_profile.items():
                                count, total = self.native_profile.get(phase, (0, 0.0))
                                self.native_profile[phase] = count + reads, total + seconds
                            self.scoped_updates += surface.scoped_updates
                            self.relocations += surface.relocations
                        if self.plan.verify.check in {"controls", "locate"}:
                            if isinstance(surface, Desktop):
                                if surface.bound and surface.tree:
                                    size = (surface.bound.width, surface.bound.height)
                                    self.coverage = coverage(surface.tree, size, surface.region)
                            elif isinstance(surface, Browser) and surface.snapshot:
                                self.coverage = coverage(
                                    surface.snapshot, (WIDTH, HEIGHT), surface.region
                                )
                        self.captures += surface.captures
                        self.native_reads += surface.native_reads
                        self.stream.notifications += surface.notifications
                        self.stream.fallbacks += surface.fallbacks

    async def execute(
        self,
        *,
        slot: Callable[[], AbstractAsyncContextManager] = nullcontext,
        status: Callable[[str], Awaitable[None]] | None = None,
    ) -> dict:
        try:
            with record_usage_for(self.ctx.session, self.ctx.user_id):
                while not self.stopped and not self.proof:
                    if not self.ready.is_set() and status:
                        await status("paused")
                    await self.ready.wait()
                    epoch = self.epoch
                    self.guard(epoch)
                    self.attempt = asyncio.create_task(self.segment(epoch, slot, status))
                    try:
                        await self.attempt
                        self.guard(epoch)
                    except (asyncio.CancelledError, Refresh):
                        parent = asyncio.current_task()
                        if (parent and parent.cancelling()) or epoch == self.epoch:
                            raise
                        if self.stopped:
                            break
                        # A named input may have moved focus or inserted text.
                        # Releasing the lease also loses native fill tracking
                        # and the temporary browser's navigation history.
                        if self.phase == "perform" or (
                            self.steps
                            and (self.plan.target.url or self.plan.allow.control or self.workflow)
                        ):
                            raise Halt("interrupted") from None
                        self.proof = ""
                        self.reviewed = False
                        self.history.clear()
                        self.stream.reset()
                    finally:
                        self.attempt = None
        except TimeoutError:
            return self.result("timeout")
        except Halt as exc:
            self.taken_over = bool(self.plan.target.window and str(exc) in {"takeover", "focus"})
            return self.result(str(exc))
        except asyncio.CancelledError:
            self.stop()
            raise
        return self.result("cancelled" if self.stopped else "")
