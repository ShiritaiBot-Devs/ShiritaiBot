"""Execute one bounded native tool call, inline or as a goal's tracked child."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from shiritaibot.core import Context, record_usage_for
from shiritaibot.core.text import redact_secrets
from shiritaibot.i18n import t

from .browser import Browser, open_browser
from .decision import Decision, compact
from .desktop import PRIVATE, Desktop, open_desktop
from .options import Option, candidates, evidence
from .plan import Halt, Plan, Refresh, Stale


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
    ):
        self.key, self.ctx, self.plan = key, ctx, plan
        self.decision, self.locale = decision, locale
        self.validate, self.confirm = validate, confirm
        self.deadline = asyncio.get_running_loop().time() + plan.seconds
        self.delegated = self.stopped = self.reloaded = False
        self.taken_over = False
        self.epoch = self.steps = 0
        self.ready = asyncio.Event()
        self.ready.set()
        self.pending: asyncio.Task | None = None
        self.proof = self.path = self.title = self.reader = ""
        self.truncated = False
        self.history: list[str] = []
        self.applied: set[tuple[bytes, tuple]] = set()

    def stop(self):
        self.on_goal("stop")

    def on_goal(self, action: str):
        if self.stopped:
            return
        self.epoch += 1
        if action == "pause":
            self.ready.clear()
        else:
            self.stopped = action == "stop"
            self.ready.set()
        if self.pending and not self.pending.done():
            self.pending.cancel()

    def guard(self, epoch: int):
        if self.stopped:
            raise Halt("cancelled")
        if asyncio.get_running_loop().time() >= self.deadline:
            raise Halt("timeout")
        if epoch != self.epoch or not self.ready.is_set():
            raise Refresh

    async def wait_for[T](
        self, epoch: int, call: Coroutine[Any, Any, T], surface: Browser | Desktop
    ) -> T:
        # Pause also withdraws a pending approval. A late provider response from
        # an old frame must never turn into input after the user resumes a goal.
        self.pending = asyncio.create_task(call)
        try:
            if isinstance(surface, Desktop) and surface.cursor is not None:
                while not self.pending.done():
                    await asyncio.wait({self.pending}, timeout=0.05)
                    self.guard(epoch)
                    surface.takeover()
                    surface.check()
            result = await self.pending
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current and current.cancelling():
                raise
            self.guard(epoch)
            raise
        finally:
            if not self.pending.done():
                self.pending.cancel()
            await asyncio.gather(self.pending, return_exceptions=True)
            self.pending = None
        self.guard(epoch)
        return result

    async def observe(self, surface: Browser | Desktop, epoch: int):
        await self.validate()
        self.guard(epoch)
        state, image = await surface.observe()
        self.guard(epoch)
        if isinstance(surface, Desktop):
            self.reader = state.get("reader", "window")
            if image and not state["text"]:
                if not self.decision.vision_id:
                    raise Halt("ocr")
                text = await self.wait_for(epoch, self.decision.transcribe(image), surface)
                state.update(text=text, passages=text.splitlines()[:40])
                self.reader = "vision"
                if PRIVATE.search(text):
                    raise Halt("private")
            if redact_secrets(state["text"], self.decision.secrets) != state["text"]:
                raise Halt("private")
        else:
            self.reader = "dom"
        self.path, self.title = state["path"][:300], state["title"][:180]
        self.truncated = state["overflow"] or (
            self.plan.verify.check == "observe" and len(state["text"]) > 2800
        )
        return state, image

    async def verify(self, surface: Browser | Desktop, epoch: int, state: dict, quote=""):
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

    async def step(self, surface: Browser | Desktop, epoch: int):
        state, image = await self.observe(surface, epoch)
        if await self.verify(surface, epoch, state):
            return
        if self.plan.verify.check in {"observe", "window"}:
            raise Halt("unverified")
        if self.steps >= self.plan.max_steps:
            raise Halt("budget")

        async def screenshot() -> bytes:
            self.guard(epoch)
            frame = await surface.screenshot() if isinstance(surface, Browser) else image
            self.guard(epoch)
            return frame

        options = candidates(self.plan, state, surface.can_go_back)
        choice = await self.wait_for(
            epoch, self.decision.choose(state, screenshot, options, self.history), surface
        )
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

        # Avoid replaying a click, submission or insertion that had no visible effect.
        identity = (
            choice.action,
            choice.index,
            choice.value,
            choice.point if choice.index < 0 else None,
            choice.end,
        )
        fingerprint = hashlib.sha256(compact(state).encode()).digest(), identity
        if fingerprint in self.applied or (
            choice.action == "fill" and any(item[0] == "fill" for _, item in self.applied)
        ):
            raise Halt("loop")
        if choice.confirm:
            await self.wait_for(epoch, self.confirm(choice), surface)
        await self.validate()
        self.guard(epoch)
        await surface.perform(choice.payload(self.plan), lambda: self.guard(epoch))
        self.steps += 1
        if choice.action not in {"wait", "scroll"}:
            self.applied.add(fingerprint)
        self.history.append(f"{choice.action} {choice.label}")
        self.guard(epoch)

    async def loop(self, surface: Browser | Desktop):
        stale = 0
        while not self.proof:
            await self.ready.wait()
            epoch = self.epoch
            try:
                self.guard(epoch)
                if isinstance(surface, Desktop) and not surface.bound:
                    await self.validate()
                    await surface.prepare(lambda: self.guard(epoch))
                await self.step(surface, epoch)
            except Refresh:
                continue
            except Stale:
                stale += 1
                if stale >= 3:
                    raise Halt("stale") from None
                await asyncio.sleep(0.15)

    def result(self, reason="") -> dict:
        def clean(value):
            return redact_secrets(value, self.decision.secrets)

        return {
            "status": "cancelled" if reason == "cancelled" else "failed" if reason else "completed",
            "verified": bool(self.proof and not reason),
            "isolated": bool(self.plan.target.url),
            "origin": self.plan.origin,
            **(
                {"window": clean(self.title)}
                if self.plan.target.window
                else {"path": clean(self.path)}
            ),
            "check": self.plan.verify.check,
            "source": self.reader,
            "truncated": self.truncated,
            "untrusted_evidence": clean(self.proof) if not reason else "",
            "reload_verified": self.reloaded,
            "steps": self.steps,
            "failure": reason,
            **({"detail": t(f"tools.computer_use.failure.{reason}")} if reason else {}),
            "usage": self.decision.meter(),
        }

    async def execute(self) -> dict:
        opener = open_desktop if self.plan.target.window else open_browser
        try:
            with record_usage_for(self.ctx.session, self.ctx.user_id):
                async with asyncio.timeout_at(self.deadline):
                    await self.ready.wait()
                    await self.validate()
                    await self.ready.wait()
                    self.guard(self.epoch)
                    async with opener(self.plan, self.locale) as surface:
                        await self.loop(surface)
        except TimeoutError:
            return self.result("timeout")
        except Halt as exc:
            self.taken_over = bool(self.plan.target.window and str(exc) in {"takeover", "focus"})
            return self.result(str(exc))
        except asyncio.CancelledError:
            self.stop()
            raise
        return self.result("cancelled" if self.stopped else "")
