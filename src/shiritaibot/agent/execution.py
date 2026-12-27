"""Shared execution limits and context projection for tool-driven turns."""

from __future__ import annotations

import asyncio
import json
from enum import StrEnum

from shiritaibot.agent.context import context_tokens
from shiritaibot.core import PublicError, canonical, fingerprint, turn_context_usage
from shiritaibot.core.tool_bundle import ToolBundle
from shiritaibot.i18n import t
from shiritaibot.tokens import (
    CONVERSATION_OVERHEAD,
    count_message_tokens,
    count_text_tokens,
    truncate_to_tokens,
)


class TurnState(StrEnum):
    PREPARING = "preparing"
    RUNNING = "running"
    PRUNING = "pruning"
    COMPACTING = "compacting"
    WRAPPING_UP = "wrapping_up"
    COMPLETED = "completed"
    WAITING_INPUT = "waiting_input"
    BUDGET_STOPPED = "budget_stopped"
    CANCELLED = "cancelled"
    FAILED = "failed"


# Mid-turn pruning rewrites earlier tool results and so invalidates the provider's prompt
# cache from that point on. It therefore starts late and runs in batches: once triggered
# it folds every older large output at once, and runs again only after the history has
# grown by PRUNE_STRIDE of the budget over at least PRUNE_MIN_ROUNDS tool rounds, instead
# of shifting the cut by one step per call.
PRUNE_TRIGGER = 1.4
PRUNE_STRIDE = 0.25
PRUNE_MIN_ROUNDS = 3
COMPACT_TRIGGER = 1.6


class TurnLimit(Exception):
    pass


class TurnExecution:
    def __init__(self, cfg, llm, session, *, seconds=None, steps=None, exhausted=None, time_limited=True, context_session=""):
        self.cfg, self.llm, self.session = cfg, llm, session
        self.context_session = context_session
        self.skill_prompt = ""
        self.wrap_streamed = False
        self.tool_bundle = ToolBundle([])
        self.state = TurnState.PREPARING
        self.steps = 0
        policy_steps = cfg.policy.max_steps or None
        self.max_steps: int | None = (
            min(policy_steps, steps)
            if steps is not None and policy_steps is not None
            else steps
            if steps is not None
            else policy_steps
        )
        self.deadline = self.soft_deadline = None
        if time_limited:
            seconds = min(cfg.policy.max_turn_seconds, seconds) if seconds is not None else cfg.policy.max_turn_seconds
            self.deadline = asyncio.get_running_loop().time() + seconds
            self.soft_deadline = self.deadline - min(60, seconds / 5)
        self.exhausted = exhausted
        self.compactions = 0
        self.recovered_windows: dict[str, int] = {}
        self.summary = ""
        self.through = 0
        # Bumped whenever reduce() rewrites earlier history, so callers can re-show notes.
        self.revision = 0
        # History size and tool rounds right after the last pruning pass (hysteresis).
        self.pruned_size: int | None = None
        self.pruned_rounds = 0
        self.last_repeat = ""
        self.repeat_count = 0

    async def history_budget(self, route, system, tools, *, tool_free=False):
        budget = getattr(self.llm, "history_budget", None)
        return await budget(self.cfg, route, system, tools, tool_free=tool_free) if budget else None

    async def complete(self, route, system, messages, tools, **kwargs):
        token = turn_context_usage.set((self.context_session, self.skill_prompt))
        try:
            recovered = self.recovered_windows.get(route)
            if recovered is not None and context_tokens(messages) > recovered:
                messages = retry_history(messages, recovered, rejected=False) or messages
            try:
                return await self.llm.complete(route, system, messages, tools, **kwargs)
            except PublicError as exc:
                if exc.args != ("llm.contextTooLong",):
                    raise
                window = await self.history_budget(route, system, tools, tool_free=kwargs.get("tool_free", False))
                shortened = retry_history(messages, window)
                if shortened is None:
                    raise
            reply = await self.llm.complete(route, system, shortened, tools, **kwargs)
            # Later tool steps rebuild their prompt from the immutable history.
            # Reuse the size this route actually accepted, without repeatedly
            # cutting a quarter off an already reduced request.
            self.recovered_windows[route] = context_tokens(shortened)
            return reply
        finally:
            turn_context_usage.reset(token)

    def check(self):
        if self.exhausted and self.exhausted():
            raise TurnLimit("goal")
        if self.soft_deadline is not None and asyncio.get_running_loop().time() >= self.soft_deadline:
            raise TurnLimit("time")

    async def work(self, action, *args, **kwargs):
        self.check()
        timer = asyncio.timeout_at(self.soft_deadline)
        try:
            async with timer:
                return await action(*args, **kwargs)
        except TimeoutError:
            if timer.expired():
                raise TurnLimit("time") from None
            raise

    def reserve_step(self, *, tool_free=False):
        self.check()
        if self.max_steps is not None and self.steps >= self.max_steps - (0 if tool_free else 1):
            raise TurnLimit("steps")
        self.steps += 1

    @property
    def repeat_limit_reached(self) -> bool:
        return self.repeat_count >= self.cfg.limits.tool_repeats

    def observe_result(self, function, output):
        signature = fingerprint([function, output])
        self.repeat_count = self.repeat_count + 1 if signature == self.last_repeat else 1
        self.last_repeat = signature
        if self.repeat_count == min(3, self.cfg.limits.tool_repeats - 1) and self.repeat_count > 1:
            try:
                value = json.loads(output)
            except ValueError:
                value = output
            if not isinstance(value, dict):
                value = {"output": value}
            return canonical({**value, "warning": t("agent.execution.repeat", count=self.repeat_count)})
        return output

    async def reduce(self, history, start, anchors, checkpoint, *, window=None):
        self.state = TurnState.RUNNING
        base = self.cfg.policy.max_context_tokens
        anchor_tokens = count_text_tokens(anchors)
        # A configured model can fill up before the policy's high watermarks.
        prune_at = base * PRUNE_TRIGGER - anchor_tokens
        compact_at = base * COMPACT_TRIGGER - anchor_tokens
        if window is not None:
            prune_at = min(prune_at, window * 0.8)
            compact_at = min(compact_at, window * 0.9)
        size = context_tokens(history)
        if size < prune_at:
            return
        steps = [i for i, m in enumerate(history) if m.get("tool_calls")]
        cutoff = steps[-3] if len(steps) >= 3 else (steps[0] if steps else len(history))
        if self.pruned_size is None or (
            size >= self.pruned_size + min(base, window if window is not None else base) * PRUNE_STRIDE
            and len(steps) - self.pruned_rounds >= PRUNE_MIN_ROUNDS
        ):
            self.state = TurnState.PRUNING
            self.prune(history, cutoff)
            size = context_tokens(history)
            self.pruned_size, self.pruned_rounds = size, len(steps)
        if size < compact_at:
            self.state = TurnState.RUNNING
            return
        if self.compactions >= 3:
            raise TurnLimit("context")
        older = history[start:cutoff]
        if not any(m["role"] != "user" for m in older):
            if size + anchor_tokens >= base * 2:
                raise TurnLimit("context")
            self.state = TurnState.RUNNING
            return
        await self.compact(history, start, cutoff, size + anchor_tokens, checkpoint)
        if context_tokens(history) + anchor_tokens >= base * 2:
            raise TurnLimit("context")
        self.state = TurnState.RUNNING

    def prune(self, history, cutoff):
        """Fold large tool outputs before `cutoff` into previews (artifact pointers kept)."""
        for i, message in enumerate(history[:cutoff]):
            if message["role"] != "tool":
                continue
            output = message["content"]
            if not isinstance(output, str) or count_text_tokens(output) <= 300:
                continue
            self.revision += 1
            history[i] = folded_tool_message(message)

    async def compact(self, history, start, cutoff, size, checkpoint):
        base = self.cfg.policy.max_context_tokens
        older = history[start:cutoff]
        self.state = TurnState.COMPACTING
        self.compactions += 1
        cfg = self.cfg.model_copy(deep=True)
        cfg.routes["light"] = list(dict.fromkeys(filter(None, [
            cfg.context.compression_model, *cfg.routes.get("light", [])
        ])))
        material = [
            {k: v for k, v in m.items() if not k.startswith("_")}
            for m in older if m["role"] != "user" and not m.get("_work_summary")
        ]
        try:
            reply = await self.work(
                self.llm.complete, "light", t("agent.execution.compact"),
                [{"role": "user", "content": canonical({"previous": self.summary, "steps": material})}],
                [], settings=cfg, scope=self.session, tool_free=True,
            )
            if not reply.text.strip() or reply.calls:
                raise PublicError("agent.context.compressFailed")
        except PublicError:
            if cfg.context.compression_failure == "error":
                raise
            if size >= base * 2 or self.compactions >= 3:
                raise TurnLimit("context") from None
            self.state = TurnState.RUNNING
            return
        summary = truncate_to_tokens(reply.text.strip(), max(400, min(2000, base // 3)))
        through = max((m.get("_seq", 0) for m in older if m["role"] != "user"), default=0)
        projected = [
            *history[:start],
            *(
                m for m in older
                if m["role"] == "user" and not m.get("_work_summary") and not m.get("_runtime_note")
            ),
            summary_message(summary),
            *history[cutoff:],
        ]
        await checkpoint(projected, summary, max(through, self.through))
        history[:] = projected
        self.revision += 1
        self.pruned_size = None
        self.summary, self.through = summary, max(through, self.through)

    async def wrap(self, reason, route, system, history, repair, **usage_options):
        self.state = TurnState.WRAPPING_UP
        if (self.max_steps is not None and self.steps >= self.max_steps) or (self.exhausted and self.exhausted()):
            self.state = TurnState.BUDGET_STOPPED
            return t("agent.execution.localHandoff")
        self.steps += 1
        limit = self.cfg.policy.max_context_tokens
        # Retain the instructions and the tail of the evidence even when the
        # ordinary provider history no longer fits.
        evidence = []
        remaining = limit
        for item in reversed(repair(history, None)):
            preview = str(item.get("_original_content", item.get("content", "")))
            preview = truncate_to_tokens(preview, min(remaining, max(300, limit // 4)))
            evidence.append({"role": item["role"], "content": preview})
            remaining -= count_text_tokens(preview) + 12
            if remaining <= 0:
                break
        original = next((m for m in reversed(history) if m.get("_turn_input")), {})
        material = {
            "reason": reason,
            "instruction": truncate_to_tokens(
                str(original.get("_original_content", original.get("content", ""))), limit
            ),
            "evidence": list(reversed(evidence)),
        }
        async with asyncio.timeout_at(self.deadline):
            reply = await self.complete(
                route, system + "\n\n" + t("agent.execution.wrap"),
                [{"role": "user", "content": canonical(material)}], [],
                settings=self.cfg, scope=self.session, tool_free=True, **usage_options,
            )
        if reply.calls or not reply.text.strip():
            raise PublicError("agent.execution.wrapFailed")
        self.state = TurnState.BUDGET_STOPPED
        self.wrap_streamed = getattr(reply, "streamed", False)
        return reply.text


def retry_history(messages, window, *, rejected=True):
    """Build one smaller request, preserving this turn's instructions and tool pairs."""
    if not messages:
        return None
    # Plugin-rebuilt requests may have lost all turn markers. Keep their users.
    start = next((i for i in reversed(range(len(messages))) if messages[i].get("_turn_input")), 0)
    costs = [count_message_tokens(message) for message in messages]
    size = sum(costs) + CONVERSATION_OVERHEAD
    needed = max(1, size // 4) if rejected else 1
    if window is not None:
        needed = max(needed, size - window)
    cut = removed = 0
    for index in range(start):
        removed += costs[index]
        if messages[index + 1].get("role") == "user":
            cut = index + 1
            if removed >= needed:
                return messages[cut:]
    trimmed = list(messages[cut:])
    # Preserve call/result pairs, steering and the archived originals. Shrink
    # the biggest tool outputs first so recent evidence usually stays intact.
    for index in sorted(range(cut, len(messages)), key=costs.__getitem__, reverse=True):
        message = messages[index]
        if message.get("role") != "tool" or not isinstance(message.get("content"), str) or costs[index] <= 300:
            continue
        preview = folded_tool_message(message)
        saved = costs[index] - count_message_tokens(preview)
        if saved > 0:
            trimmed[index - cut] = preview
            removed += saved
        if removed >= needed:
            break
    return trimmed if removed else None


def folded_tool_message(message):
    output = message["content"]
    try:
        value = json.loads(output)
    except ValueError:
        value = None
    artifact = value.get("artifact") if isinstance(value, dict) else None
    return {**message, "content": canonical({
        "preview": output[:500] + " … " + output[-250:],
        **({"artifact": artifact, "read_with": "artifact_read"} if artifact else {}),
    })}


def summary_message(summary):
    return {
        "role": "user",
        "content": t("agent.execution.summary", summary=summary),
        "_work_summary": True,
    }
