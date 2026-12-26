from __future__ import annotations

import asyncio
import json
import re
import time
from collections import deque
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

from shiritaibot.agent.commands import CommandHandler, cancel_web_queue, slash_command
from shiritaibot.agent.context import (
    ContextManager,
    ReviewHistory,
    context_tokens,
    dialogue_message,
    previous_screens,
)
from shiritaibot.agent.execution import TurnExecution, TurnLimit, TurnState
from shiritaibot.agent.goals import GOAL_USAGE, Goals, remaining
from shiritaibot.agent.group_context import GroupContextBlock, build_group_context
from shiritaibot.agent.plan import attach_notes, plan_anchor, read_plan
from shiritaibot.api.channel import ChannelHints, HintProvider, ReplyStream
from shiritaibot.api.event import AgentResult, LLMRequest, LLMResponse, Turn
from shiritaibot.api.memory import MemoryProvider
from shiritaibot.api.proactive import (
    PREPARE_SESSION,
    REPORT_TOOL,
    LoopResult,
    is_background_session,
    parse_loop_result,
    report_spec,
)
from shiritaibot.core import (
    NEEDS_INPUT,
    Context,
    InteractionRequired,
    PublicError,
    canonical,
    current_reply,
    delegated_workspace,
    fingerprint,
    handoff_message,
    now,
    record_usage_for,
    uid,
)
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import Logger, brief, describe_session, get_logger
from shiritaibot.core.tool_bundle import ToolBundle
from shiritaibot.i18n import Locale, Text, normalize, t, use_locale
from shiritaibot.prompts import prompt as prompt_text

# Minimum Jev probability for Chat; the LLM router is likewise told to prefer Work.
ROUTER_CHAT_THRESHOLD = 0.6
ROUTE_NAMES = {"chat": "Chat", "agent": "Agent Work", "agent_chat": "Agent Chat"}
WORK_HANDOFF = "<handoff_to_work/>"
# Inputs that clearly ask for tool work skip the text router call.
OBVIOUS_WORK_CHARS = 1500
_OBVIOUS_WORK = re.compile(
    r"```"  # code block
    r"|https?://\S"  # URL
    r"|(?:操作|查看|看看|切换到|切到|点击|双击|拖动|滚动|输入).{0,12}(?:桌面|屏幕|窗口|按钮|应用|浏览器)"  # i18n: ok
    r"|(?i:\b(?:click|double.click|scroll|drag|switch to|read my screen|use the computer)\b)"
    # POSIX path with two segments; CJK text may touch it, ASCII words, dates or URLs not.
    r"|(?<![A-Za-z0-9_.:/])(?:~|\.{1,2})?/[\w.@-]+/[\w.@/-]+"
    r"|(?<![A-Za-z0-9_])[A-Za-z]:\\[\w.\\ -]+"  # Windows path
    r"|(?m:^\s*\$ \S)",  # shell prompt line
)


def obvious_work(text: str) -> bool:
    return len(text) > OBVIOUS_WORK_CHARS or bool(_OBVIOUS_WORK.search(text))


def loop_logger(ctx: Context, store) -> Logger:
    if ctx.routine_event or ctx.session.startswith(PREPARE_SESSION):
        source = "Proactive Agent"
    else:
        source = t("agent.log.background") if ctx.background else t("agent.log.mainLoop")
    return get_logger(source, describe_session(ctx.session, store))


def runtime_session(ctx: Context) -> str:
    return PREPARE_SESSION + ctx.routine_event if ctx.routine_event else ctx.session


def tool_outcome(output: str) -> tuple[bool, str]:
    """(ok, readable summary) of a registry result string."""
    try:
        value = json.loads(output)
    except ValueError:
        return True, brief(output, 100)
    if isinstance(value, dict) and set(value) == {"error"}:
        return False, brief(value["error"], 160)
    if isinstance(value, dict) and isinstance(value.get("ok"), bool):
        if not value["ok"]:
            reason = value.get("message") or value.get("error") or value.get("detail") or value.get("status") or t("agent.businessFailure")
            return False, brief(reason, 160)
    if isinstance(value, dict) and value.get("truncated") and value.get("artifact"):
        return (
            True,
            prompt_text("RESULT_SAVED", value=value['artifact'][:8], brief=brief(value.get('preview', ''), 80)),
        )
    return True, brief(value, 100) or prompt_text("EMPTY_RESULT")


def repair_history(messages: list[dict], max_tokens: int | None) -> list[dict]:
    """Keep complete request/result pairs, including after interrupted turns."""
    result, pending = [], {}
    for message in messages:
        if message.get("_command"):
            continue
        if message["role"] != "tool" and pending:
            result.extend(
                {
                    "role": "tool",
                    "tool_call_id": key,
                    "content": prompt_text("INTERRUPTED_SIDE_EFFECTS"),
                }
                for key in pending
            )
            pending.clear()
        if message["role"] == "tool":
            # 损坏记录（缺 tool_call_id，如旧版审批备注）直接跳过，避免 KeyError 卡死会话。
            call_id = message.get("tool_call_id")
            if call_id is None or call_id not in pending:
                continue
            pending.pop(call_id)
        result.append(message)
        for call in message.get("tool_calls", []):
            pending[call["id"]] = True
    result.extend(
        {"role": "tool", "tool_call_id": key, "content": prompt_text("INTERRUPTED")}
        for key in pending
    )
    # Trim at user boundaries; never send an orphan tool result to a provider.
    while max_tokens is not None and context_tokens(result) > max_tokens:
        index = next((i for i, m in enumerate(result[1:], 1) if m["role"] == "user"), None)
        if index is None:
            break
        result = result[index:]
    while result and result[0]["role"] != "user" and not result[0].get("_proactive"):
        result.pop(0)
    if result and result[0].get("_proactive"):
        result.insert(0, {"role": "user", "content": prompt_text("CONTEXT_SENT_NOTICE")})
    return result


def localize(rows: list[dict], zone: ZoneInfo) -> list[dict]:
    """Render stored UTC timestamps as owner-local wall time so the model never reads UTC."""
    result = []
    for row in rows:
        row = dict(row)
        for key in ("created", "updated"):
            value = row.get(key)
            try:
                if isinstance(value, (int, float)):
                    stamp = datetime.fromtimestamp(value, zone)
                elif isinstance(value, str):
                    stamp = datetime.fromisoformat(value).astimezone(zone)
                else:
                    continue
            except (ValueError, OverflowError, OSError):
                continue
            row[key] = stamp.strftime("%Y-%m-%d %H:%M")
        result.append(row)
    return result


def recent_lines(rows: list[dict], zone: ZoneInfo) -> str:
    """Recent per-turn summaries as readable lines with absolute local times."""
    return "\n".join(
        prompt_text("CONTEXT_RECENT_SUMMARY", created=row['created'], summary=row['summary']) for row in localize(rows, zone)
    )


def local_clock(zone: ZoneInfo) -> str:
    local = now().astimezone(zone)
    # The weekday in the session's language (周一 / Monday).
    return local.strftime("%Y-%m-%d %H:%M ") + t(f"tools.weekdays.{local.weekday()}")


def _plain(message: dict) -> str:
    content = message.get("_original_content", message.get("content"))
    return content.split("\n<context")[0].strip() if isinstance(content, str) else ""


_PASS = re.compile(r"^[\s\"“”'‘’]*(?:<pass>|</pass>|/pass|pass)[\s.。!！\"“”'‘’]*$", re.I)  # i18n: ok


def _is_pass(text: str) -> bool:
    return bool(_PASS.match(text.strip()))


def _is_loop_result(text: str) -> bool:
    try:
        parse_loop_result(text)
    except (ValueError, TypeError):
        return False
    return True


def _report(arguments: str | dict) -> tuple[LoopResult | None, str]:
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else arguments
        return LoopResult.model_validate(args), canonical({"ok": True})
    except (ValueError, TypeError):
        return None, canonical({"error": t("agent.reportArgsInvalid")})


STOP_MESSAGES = {"/stop", "/cancel", "停", "停止", "停一下", "取消", "stop", "cancel"}  # i18n: ok


class SessionActor:
    def __init__(self, runtime, session: str):
        self.runtime, self.session = runtime, session
        self.queue: asyncio.Queue = asyncio.Queue()
        self.steering: deque[tuple[Context, str]] = deque()
        self.buffered: list[tuple[Context, str]] = []
        self.ready: deque[list[tuple[Context, str]]] = deque()
        self.first_buffered: float | None = None
        self.deadline = 0.0
        self.wake = asyncio.Event()
        self.current: asyncio.Task | None = None
        self.context: Context | None = None
        self.goal_wake: tuple[Context, str] | None = None
        self.goal_judge: asyncio.Task | None = None
        self.task = asyncio.create_task(self.run(), name=f"session:{session}")

    async def submit(self, ctx: Context, text: str) -> str:
        # Only a whole message counts, so "stop" inside a sentence never cancels.
        if text.strip().casefold() in STOP_MESSAGES:
            if self.current and self.context and (ctx.owner or ctx.actor == self.context.actor):
                loop_logger(ctx, self.runtime.store).log(Text("agent.log.cancelled", actor=ctx.actor))
                perms = self.runtime.registry.permissions
                if self.context.turn:
                    perms.revoke_scope_leases("turn", self.context.turn)
                if self.context.goal_id:
                    perms.revoke_scope_leases("goal", self.context.goal_id)
                self.current.cancel()
                self.steering.clear()
            self._discard_buffered(ctx)
            # Also discard queued work when no turn has started yet.
            retained = []
            while not self.queue.empty():
                item = self.queue.get_nowait()
                if not ctx.owner and item[0].actor != ctx.actor:
                    retained.append(item)
            for item in retained:
                self.queue.put_nowait(item)
            if retained:
                self.wake.set()
            await cancel_web_queue(self.runtime, ctx)
            return "cancelled"
        if (
            self.current
            and not self.current.done()
            and self.context
            and not ctx.background
            and ctx.actor == self.context.actor
            and ctx.memory_profile == self.context.memory_profile
            and ctx.mode == "agent"
        ):
            self.steering.append((ctx, text))
            if self.goal_judge:
                self.goal_judge.cancel()
            loop_logger(ctx, self.runtime.store).log(Text("agent.log.steered", brief=brief(text, 80)))
            return "steering"
        policy = self.runtime.config.value.policy
        if (
            self.current is None
            and not ctx.background
            and not ctx.routine_event
            and not ctx.interject
            and ctx.capabilities.debounce
            and self.queue.empty()
            and policy.debounce_enabled
            and policy.debounce_seconds > 0
        ):
            at = asyncio.get_running_loop().time()
            if self.buffered and (
                self.buffered[-1][0].actor != ctx.actor
                or self.buffered[-1][0].memory_profile != ctx.memory_profile
            ):
                self._finish_batch()
            if not self.buffered:
                self.first_buffered = at
            first = self.first_buffered if self.first_buffered is not None else at
            self.buffered.append((ctx, text))
            # A finished sentence ends the window early; the cap bounds total wait.
            immediate = bool(policy.debounce_suffixes) and text.rstrip().endswith(
                tuple(policy.debounce_suffixes)
            )
            wait = 0 if immediate else policy.debounce_seconds
            self.deadline = min(at + wait, first + policy.debounce_max_seconds)
            loop_logger(ctx, self.runtime.store).debug(
                Text("agent.log.mergeWindow", count=len(self.buffered), max=max(0.0, self.deadline - at))
            )
            self.wake.set()
            return "buffering"
        # Apply the current limit to new submissions without discarding queued work on reload.
        if self.queue.qsize() >= self.runtime.config.value.limits.session_queue:
            loop_logger(ctx, self.runtime.store).warning("agent.log.queueFull")
            raise PublicError("agent.queueFull")
        self.queue.put_nowait((ctx, text))
        self.wake.set()
        return "queued"

    def _finish_batch(self) -> None:
        if not self.buffered:
            return
        self.ready.append(self.buffered)
        self.buffered = []
        self.first_buffered = None
        self.wake.set()

    def _wake_web_queue(self) -> None:
        if self.context and self.context.capabilities.persistent_inbox:
            self.runtime.web_queue_wake.set()

    @staticmethod
    def _merge_batch(batch: list[tuple[Context, str]]) -> tuple[Context, str]:
        ctx = batch[-1][0]
        if len(batch) > 1 and ctx.group:
            ctx = replace(ctx, group_input_seqs=tuple(seq for item, _ in batch for seq in item.group_input_seqs))
        return ctx, "\n".join(text for _, text in batch)

    def _discard_buffered(self, ctx: Context) -> None:
        if ctx.owner:
            self.buffered, self.ready = [], deque()
        else:
            self.buffered = [item for item in self.buffered if item[0].actor != ctx.actor]
            self.ready = deque(batch for batch in self.ready if batch[0][0].actor != ctx.actor)
        if not self.buffered:
            self.first_buffered = None
            self.deadline = 0.0

    async def _next_input(self) -> tuple[Context, str] | None:
        while True:
            if self.ready:
                return self._merge_batch(self.ready.popleft())
            if self.buffered:
                remaining = self.deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    batch, self.buffered = self.buffered, []
                    self.first_buffered = None
                    return self._merge_batch(batch)
                try:
                    await asyncio.wait_for(self.wake.wait(), remaining)
                    self.wake.clear()
                except TimeoutError:
                    pass
                continue
            if not self.queue.empty():
                return self.queue.get_nowait()
            if self.goal_wake:
                item, self.goal_wake = self.goal_wake, None
                return item
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=1800)
                self.wake.clear()
            except TimeoutError:
                return None

    async def run(self) -> None:
        try:
            while True:
                item = await self._next_input()
                if item is None:
                    return
                ctx, text = item
                self.context = ctx
                self.current = asyncio.create_task(self.runtime.turn(self, ctx, text))
                try:
                    await self.current
                except asyncio.CancelledError:
                    task = asyncio.current_task()
                    if task and task.cancelling():
                        raise
                except Exception as exc:
                    loop_logger(ctx, self.runtime.store).error(Text("agent.log.sessionError", name=describe_error(exc)), exc=exc)
                    await self.runtime.store.activity(
                        "actor.failed", describe_error(exc), self.session
                    )
                finally:
                    self.current = None
                if self.steering:
                    origin, followup = self._merge_batch(list(self.steering))
                    ids = tuple(
                        key for origin, _ in self.steering for key in origin.web_message_ids
                    )
                    self.steering.clear()
                    self.ready.appendleft([(
                        replace(ctx, web_message_ids=ids, web_edit_seq=0,
                                group_input_seqs=origin.group_input_seqs, goal_id=""),
                        followup,
                    )])
                    self.wake.set()
                self._wake_web_queue()
        finally:
            if self.current:
                self.current.cancel()
                await asyncio.gather(self.current, return_exceptions=True)
            self._wake_web_queue()


class AgentRuntime:
    def __init__(
        self,
        config,
        store,
        llm,
        registry,
        memory: MemoryProvider | None,
        deliver,
        short_term=None,
        emotion=None,
        skills=None,
        command_handler: CommandHandler | None = None,
    ):
        self.config, self.store, self.llm = config, store, llm
        self.registry, self.memory, self.deliver = registry, memory, deliver
        self.wait_for_interaction: (
            Callable[[str, InteractionRequired, float], Awaitable[None]] | None
        ) = None
        # Turn -> P(the message relies on the past), from the router's decision model.
        self.recall_hints: dict[str, float] = {}
        self.history_index: Any = None
        self.short_term = short_term
        self.emotion = emotion
        self.skills = skills
        self.command_handler = command_handler or getattr(getattr(registry, "permissions", None), "command_handler", None)
        self.actors: dict[str, SessionActor] = {}
        self.title_tasks: set[asyncio.Task] = set()
        # Only fresh, user-initiated Web turns may request one ephemeral suggestion.
        self.prediction_turns: deque[tuple[str, str]] = deque(maxlen=128)
        self.web_queue_wake = asyncio.Event()
        # shiritaibot.plugin.core.hooks.HookBus: plugin LLM / agent lifecycle hooks.
        self.hooks: Any = None
        self.submit_locks: dict[str, asyncio.Lock] = {}
        self.context_locks: dict[str, asyncio.Lock] = {}
        self.history_locks: dict[str, asyncio.Lock] = {}
        self.dm_turns: dict[str, int] = {}
        self.ensure_user_memory: Callable[[Context], Awaitable[None]] | None = None
        self.goals = Goals(self)
        self.stop_computer_use: Callable[[Context], Awaitable[None]] | None = None
        self.deliver_group_reply: Callable[[str, str, str], Awaitable[None]] | None = None
        self.link_account: Callable[[Context, str], Awaitable[str | None]] | None = None
        self.channel_hints: HintProvider | None = None
        self.open_stream: Callable[[Context], Awaitable[ReplyStream | None]] | None = None

    async def session_locale(self, session: str) -> tuple[Locale, bool]:
        """The bot language for ``session`` and whether /lang chose it (docs/I18N.md).

        A /lang override is forced: replies use it whatever language the user writes in.
        Without one, the global default applies and replies follow the user.
        """
        if is_background_session(session):
            # Background work reports to the owner, so it speaks the owner chat's language.
            session = self.config.value.owner_notification_session()
        row = await self.store.get("session_locale", session)
        if locale := normalize(row.get("locale") if row else None):
            return locale, True
        return self.config.value.locale, False

    async def handoff(
        self, session: str, text: str, send, *, proactive_ids: list[str] | None = None
    ) -> None:
        # Append between turns, never between an assistant tool call and its result.
        async with self.context_locks.setdefault(session, asyncio.Lock()):
            await send(session, text)
            target = self.registry.permissions.context(
                await self.registry.permissions.stored_target_context(session)
            )
            await self.store.append(
                session,
                "handoff",
                handoff_message(text, proactive_ids),
                memory_profile=self.config.value.context_memory(target),
            )

    async def submit(self, ctx: Context, text: str) -> str:
        session = runtime_session(ctx)
        async with self.submit_locks.setdefault(session, asyncio.Lock()):
            return await self.submit_locked(ctx, text, actor_session=session)

    async def submit_locked(self, ctx: Context, text: str, *, actor_session: str) -> str:
        """Submit while the caller holds the matching session's submit lock."""
        if not self.config.value.adapter_context_valid(ctx):
            return "ignored"

        if not ctx.background:
            ctx = replace(ctx, memory_profile=self.config.value.context_memory(ctx))
        ctx = self.registry.permissions.context(ctx)
        if (ctx.personal_memory or ctx.collaborative) and self.ensure_user_memory:
            await self.ensure_user_memory(ctx)
        if not ctx.interject and not ctx.routine_event:
            # Observation and scheduled runs leave the active session registration alone.
            await self.store.put(
                "session",
                ctx.session,
                {
                    "mode": ctx.mode,
                    "actor": ctx.actor,
                    "owner": ctx.owner,
                    "group": ctx.group,
                    "background": ctx.background,
                    "tool_policy": ctx.tool_policy,
                    "memory_profile": ctx.memory_profile,
                    "user_id": ctx.user_id,
                    "user_tier": ctx.user_tier,
                    "channel_ref": ctx.channel,
                },
            )
            if not self.config.value.adapter_context_valid(ctx):
                return "ignored"
        if self.command_handler and not ctx.routine_event and slash_command(text.strip()):
            shown = "/link" if text.strip().split(maxsplit=1)[0].lower() == "/link" else brief(text, 80)
            loop_logger(ctx, self.store).log(Text("agent.log.command", value=prompt_text("ROLE_OWNER") if ctx.owner else ctx.actor, brief=shown))
            locale, _ = await self.session_locale(ctx.session)
            with record_usage_for(ctx.session, ctx.user_id), use_locale(locale):
                return await self.command_handler(self, ctx, text)
        if ctx.user_id and not ctx.owner and not ctx.routine_event and text.strip().casefold() not in STOP_MESSAGES:
            quota = self.config.value.tier_for(ctx.user_tier).quota
            try:
                await self.store.dm.reserve_request(ctx.user_id, quota, self.config.value.models)
            except PublicError as exc:
                await self.deliver(ctx.session, str(exc))
                return "ignored"
        if text.strip().casefold() in STOP_MESSAGES and self.stop_computer_use:
            await self.stop_computer_use(ctx)
        return await self.actor_for(actor_session).submit(ctx, text)

    def actor_for(self, actor_session: str) -> SessionActor:
        if actor_session not in self.actors or self.actors[actor_session].task.done():
            actor = SessionActor(self, actor_session)
            self.actors[actor_session] = actor

            def cleanup(task):
                if self.actors.get(actor_session) is actor:
                    self.actors.pop(actor_session, None)

            actor.task.add_done_callback(cleanup)
        return self.actors[actor_session]

    async def compact_context(self, ctx: Context) -> int:
        context = ContextManager(self.store, self.llm)
        async with self.history_locks.setdefault(ctx.session, asyncio.Lock()):
            actor = self.actors.get(ctx.session)
            active_turn = actor.context.turn if actor and actor.current and actor.context else ""
            await context.prepare(
                ctx.session, self.config.value.with_session_routes(ctx.session), None,
                owner=ctx.owner, memory_profile=ctx.memory_profile, current_turn=active_turn,
            )
        return context.compacted_turns

    def busy(self, session: str) -> bool:
        actor = self.actors.get(session)
        if actor is None:
            return False
        if actor.current is not None:
            return True
        return bool(actor.goal_wake or actor.steering or actor.buffered or actor.ready or not actor.queue.empty())

    async def cancel_user_turns(self, user_id: str) -> None:
        sessions = await self.store.user_sessions(user_id)
        tasks = [
            actor.task for key, actor in self.actors.items()
            if key in sessions or (actor.context and actor.context.user_id == user_id)
        ]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def cancel_reconfigured_sessions(self, previous) -> None:
        cfg = self.config.value
        for session, actor in list(self.actors.items()):
            ctx = actor.context
            if (ctx is not None and (
                not cfg.adapter_context_valid(ctx)
                or cfg.context_memory(ctx) != previous.context_memory(ctx)
                or (ctx.collaborative and cfg.team_library != previous.team_library)
            )) or (
                not is_background_session(session)
                and (
                    cfg.session_memory(session) != previous.session_memory(session)
                    or cfg.knowledge.library_for(session, owner=cfg.is_owner_session(session))
                    != previous.knowledge.library_for(session, owner=previous.is_owner_session(session))
                    or (session in cfg.knowledge.sessions)
                    != (session in previous.knowledge.sessions)
                )
            ):
                self.actors.pop(session, None)
                actor.task.cancel()
                await asyncio.gather(actor.task, return_exceptions=True)

    async def close(self) -> None:
        self.goals.stopping = True
        for actor in self.actors.values():
            actor.task.cancel()
        await asyncio.gather(*(a.task for a in self.actors.values()), return_exceptions=True)
        for task in self.title_tasks:
            task.cancel()
        await asyncio.gather(*self.title_tasks, return_exceptions=True)
        if self.emotion:
            await self.emotion.close()

    async def generate_web_title(self, session: str, seq: int, text: str, cfg) -> None:
        from shiritaibot.store import web_input_parts

        try:
            body, _ = web_input_parts(text, merged=True)
            if not body.strip() or not await self.store.needs_web_title(session, seq):
                return
            async with asyncio.timeout(15):
                reply = await self.llm.complete(
                    "light", prompt_text("WEB_CHAT_TITLE"),
                    [{"role": "user", "content": body.strip()[:2000]}], [], settings=cfg, tool_free=True,
                )
            title = reply.text.strip().strip('"').strip()
            if title and len(title.splitlines()) == 1 and len(title) <= 48:
                await self.store.save_web_title(session, seq, title)
        except Exception:
            # The existing opening excerpt remains usable when generation fails.
            return

    async def group_context(self, ctx: Context, cfg, tools: list[dict]) -> str:
        block = await build_group_context(
            self.store, self.llm, ctx, cfg, snapshot=True,
            can_query=any(t["function"]["name"] == "group_context_query" for t in tools),
        )
        return block.rendered

    async def history_hint(
        self, ctx: Context, cfg, text: str, recall: float | None, shown: dict[str, str],
        *, cutoff: int | None = None, verdicts: list[float | None] | None = None,
    ) -> str:
        """Excerpts of older owner chats this turn refers to; updates ``shown`` in place."""
        try:
            visible = await self.store.visible_turns(
                ctx.session, ctx.memory_profile, shown.values(), cutoff=cutoff
            )
            judge = self.memory.history_judge(ctx.memory_profile) if self.memory else None
            block, seqs = await self.history_index.hint(
                ctx.session,
                ctx.memory_profile,
                text,
                recall=recall,
                judge=judge,
                zone=ZoneInfo(cfg.proactive.timezone),
                names={"user": cfg.owner_name if ctx.owner else ctx.actor_name or ctx.actor, "assistant": cfg.assistant_name},
                shown={int(seq) for seq, turn in shown.items() if turn in visible},
                cutoff=cutoff,
                verdicts=verdicts,
                user_id="" if ctx.owner or ctx.collaborative else ctx.user_id,
                settings=cfg,
            )
        except Exception as exc:  # A missing hint must never cost the turn.
            loop_logger(ctx, self.store).warning(Text("agent.log.historyHintFailed", name=describe_error(exc)))
            return ""
        shown.update((str(seq), ctx.turn) for seq in seqs)
        return block

    async def route(self, ctx: Context, cfg, text: str) -> str:
        """Pick the model route: Chat, Agent Work, or (when split) Agent Chat."""
        if ctx.mode != "agent":
            return "chat"
        if (
            ctx.background
            or ctx.routine_event
            or not cfg.agent_split
            or not cfg.routes.get("agent_chat")
        ):
            return "agent"
        if not cfg.routes.get("router"):
            return "agent"
        recent = await self.store.history(
            ctx.session, limit=4, include_commands=False, memory_profile=ctx.memory_profile
        )
        lines = [
            t(
                "common.labeled",
                label=prompt_text("ROLE_USER") if m["role"] == "user" else prompt_text("ROLE_ASSISTANT"),
                value=_plain(m)[:300],
            )
            for m in recent
            if m.get("role") in {"user", "assistant"} and _plain(m)
            and not (ctx.web_edit_seq and m.get("_client_ids") == list(ctx.web_message_ids))
        ]
        material = (
            (prompt_text("ROUTER_RECENT") + "\n".join(lines) + "\n\n" if lines else "") + prompt_text("ROUTER_NEW") + text[:2000]
        )
        questions: dict = {
            "route": {
                "type": "choice",
                "instructions": prompt_text("ROUTER_TASK"),
                "criteria": {
                    "work": prompt_text("ROUTER_WORK"),
                    "chat": prompt_text("ROUTER_CHAT"),
                },
            }
        }
        if self.memory and (question := self.memory.question(ctx, cfg)):
            questions["recall"] = question
        answers = await self.llm.decide("router", material, questions, settings=cfg)
        if answers is not None:
            if self.memory and "recall" in questions:
                recall = self.memory.probability(answers.get("recall"))
                if recall is not None:
                    self.recall_hints[ctx.turn] = recall
            # Calibrated probabilities: only a clear Chat verdict leaves the Work route.
            answer = answers["route"] if isinstance(answers["route"], dict) else {}
            chat = (answer.get("probabilities") or {}).get("chat", 0)
            route = "agent_chat" if chat >= ROUTER_CHAT_THRESHOLD else "agent"
            loop_logger(ctx, self.store).log(
                Text("agent.log.routerDecision", value=ROUTE_NAMES[route], float=float(chat))
            )
            return route
        if obvious_work(text):
            loop_logger(ctx, self.store).log(Text("agent.log.routerRule", value=ROUTE_NAMES["agent"]))
            return "agent"
        try:
            reply = await self.llm.complete(
                "router",
                prompt_text("ROUTER_SYSTEM"),
                [{"role": "user", "content": material}],
                [],
                settings=cfg,
            )
        except Exception as exc:
            loop_logger(ctx, self.store).warning(
                Text("agent.log.routerFailed", name=describe_error(exc))
            )
            await self.store.activity("router.failed", describe_error(exc), ctx.session)
            return "agent"
        answer = reply.text.strip().lower()
        route = "agent_chat" if "chat" in answer and "work" not in answer else "agent"
        loop_logger(ctx, self.store).log(Text("agent.log.routerAnswer", value=ROUTE_NAMES[route], brief=brief(answer, 20)))
        return route

    async def turn(self, actor: SessionActor, ctx: Context, text: str) -> None:
        async with self.context_locks.setdefault(runtime_session(ctx), asyncio.Lock()):
            token = current_reply.set(ctx.reply_anchor)
            locale, _ = await self.session_locale(ctx.session)
            try:
                workspace = None
                if ctx.collaborative:
                    workspace = ctx.files(self.store.home).workspace
                elif ctx.capabilities.workspace:
                    row = await self.store.get("web_workspace", ctx.session)
                    workspace = Path(row["path"]) if row else None
                elif ctx.user_id and ctx.channel_ref and not ctx.group:
                    workspace = self.store.dm.workspace(ctx)
                with record_usage_for(ctx.session, ctx.user_id), use_locale(locale):
                    workspace_token = delegated_workspace.set((ctx.session, workspace)) if workspace else None
                    try:
                        await self.run_dm_turn(actor, ctx, text)
                    finally:
                        if workspace_token is not None:
                            delegated_workspace.reset(workspace_token)
            finally:
                current_reply.reset(token)

    async def run_dm_turn(self, actor, ctx: Context, text: str) -> None:
        if not ctx.user_id or ctx.owner:
            await self.run_actor_turn(actor, ctx, text)
            return
        quota = self.config.value.tier_for(ctx.user_tier).quota
        active = self.dm_turns.get(ctx.user_id, 0)
        if quota.max_concurrent_turns and active >= quota.max_concurrent_turns:
            await self.deliver(ctx.session, t("commands.dm.concurrent"))
            return
        self.dm_turns[ctx.user_id] = active + 1
        try:
            await self.run_actor_turn(actor, ctx, text)
        finally:
            if self.dm_turns[ctx.user_id] == 1:
                del self.dm_turns[ctx.user_id]
            else:
                self.dm_turns[ctx.user_id] -= 1

    async def run_actor_turn(self, actor, ctx, text):
        intent = ctx.goal_id
        attempt = None
        if isinstance(actor, SessionActor):
            ctx = self.registry.permissions.context(ctx)
            ctx, text, attempt = await self.goals.begin(actor, ctx, text)
        if intent and attempt is None:
            return
        token = GOAL_USAGE.set(attempt.charge if attempt else None)
        try:
            if attempt:
                await self._turn(actor, ctx, text, attempt=attempt)
            else:
                await self._turn(actor, ctx, text)
        except BaseException:
            if attempt:
                await self.goals.abandon_attempt(attempt)
            raise
        finally:
            GOAL_USAGE.reset(token)

    async def interjection_candidate(self, ctx: Context, text: str) -> str | None:
        """Generate without acquiring the passive actor, writing chat history or delivering."""
        assert ctx.interject and ctx.group and not ctx.owner
        locale, _ = await self.session_locale(ctx.session)
        with record_usage_for(ctx.session, ctx.user_id), use_locale(locale):
            return await self._turn(None, ctx, text)

    async def _turn(self, actor: SessionActor | None, ctx: Context, text: str, *, attempt=None) -> str | None:
        turn_started = now()
        settings = self.config.value
        # Resolve the collaboration boundary below, before the turn starts.
        if ctx.user_id and ctx.channel_ref and not await self.store.dm.identity_valid(ctx):
            return
        if not settings.adapter_context_valid(ctx) or (
            not ctx.background and ctx.memory_profile != settings.context_memory(ctx)
        ):
            return
        ctx = replace(
            self.registry.permissions.context(ctx), turn=ctx.turn if actor is None else uid()
        )
        if ctx.collaborative and self.memory and not ctx.interject:
            await self.memory.anchor_user(ctx)
        edited_seq = None
        if isinstance(actor, SessionActor):
            # Publish the new turn before it can append history. A manual summary
            # holding this lock can safely exclude the entire in-flight turn.
            async with self.history_locks.setdefault(ctx.session, asyncio.Lock()):
                if ctx.web_edit_seq:
                    edited_seq = await self.store.fork_input(ctx, text)
                actor.context = ctx
        execution_session = runtime_session(ctx)
        proactive = execution_session.startswith(PREPARE_SESSION)
        outstanding: dict[str, None] = {}

        async def archive_message(message, **kwargs):
            archived = message
            if message.get("_group_context"):
                # Passive image references belong to the live group input. Replaying
                # them in subsequent turns or a teammate's history reattaches media.
                from shiritaibot.core.text import IMAGE_REF

                compact = message["_group_context"]
                rendered = group_block.rendered
                archived = {
                    **message,
                    "_group_context": IMAGE_REF.sub(t("markers.image"), compact),
                    "content": IMAGE_REF.sub(t("markers.image"), rendered) + message["content"][len(rendered):],
                }
            seq = await self.store.append(
                execution_session, ctx.turn, archived, memory_profile=ctx.memory_profile, **kwargs
            )
            if isinstance(seq, int):
                message["_seq"] = seq

        async def repair_checkpoint():
            for call_id in tuple(outstanding):
                await archive_message({
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": prompt_text("INTERRUPTED_SIDE_EFFECTS"),
                })
                outstanding.pop(call_id, None)

        async def append(message, **kwargs):
            if message["role"] != "tool":
                await repair_checkpoint()
            await archive_message(message, **kwargs)
            if message["role"] == "tool":
                outstanding.pop(message["tool_call_id"], None)
            else:
                outstanding.update((call["id"], None) for call in message.get("tool_calls", []))
        if ctx.interject:
            # A passing remark is one cheap chat turn: no tools, no policy upgrade.
            ctx = replace(ctx, mode="chat", allowed_tools=())
        cfg = settings.with_session_routes(ctx.session, deep=True)
        selected_persona = await self.store.get("session_persona", ctx.session)
        locale, forced = await self.session_locale(ctx.session)
        system = cfg.system_prompt(
            selected_persona.get("persona", "") if selected_persona else "",
            owner=ctx.owner,
            guest=not ctx.owner and not ctx.group and not ctx.background,
            guest_name=ctx.user_name or ctx.actor_name,
            teammate=(ctx.user_id or ctx.actor) if ctx.collaborative and not ctx.owner else "",
            locale=locale,
            forced=forced,
        )
        hints = (
            self.channel_hints(ctx, cfg, self.registry)
            if self.channel_hints and not ctx.background else ChannelHints()
        )
        chat_system = system + hints.dialogue
        session_hints = hints.work
        if ctx.interject:
            session_hints += (
                prompt_text("INTERJECT")
            )
        emotion_block = emotion_key = ""
        if self.emotion and (ctx.memory_profile == "default" or ctx.personal_memory):
            emotion_block, emotion_key = await self.emotion.context_entry(ctx, cfg)
            if not ctx.interject and not ctx.routine_event:
                await self.emotion.observe(ctx, text)
        route = "agent" if attempt else await self.route(ctx, cfg, text)
        selected = await self.store.get("session_model", ctx.session)
        selected_model = selected.get("model") if selected else None
        if not ctx.access.account and selected_model not in cfg.tier_for(ctx.user_tier).allowed_models:
            selected_model = None
        if selected_model:
            cfg.routes[route] = [selected_model]
        log = loop_logger(ctx, self.store)
        started = time.monotonic()
        log.log(
            Text("agent.log.start", route=ROUTE_NAMES.get(route, route), models=brief(cfg.routes.get(route) or [t("agent.notConfigured")], 60), brief=brief(text, 80))
        )
        # The ambient block only annotates group history, so the triggering message
        # itself must carry the speaker's identity for the model to know who is talking.
        name, prefix = "", ""
        if ctx.group and not proactive and cfg.group_context.identify_sender:
            if ctx.owner:
                name = cfg.owner_name
            elif cfg.group_context_enabled(ctx.session):
                name = await self.store.group_sender_name(
                    ctx.session, ctx.actor, memory_profile=ctx.memory_profile
                )
            else:
                name = ctx.actor_name
            prefix = prompt_text("SPEAKER_TAG", value=name or ctx.actor, actor=ctx.actor)
            text = prefix + text
        body = {
            "status": "running",
            "actor": ctx.actor,
            "user_id": ctx.user_id,
            "channel_ref": ctx.channel,
            "started": turn_started.isoformat(),
            "steps": 0,
            "summary_eligible": ctx.summary_eligible and not ctx.routine_event,
            "memory_profile": ctx.memory_profile,
            "memory_scope": self.store.owner_memory_scope(ctx.memory_profile)
            if ctx.collaborative or ((ctx.owner and ctx.mode == "agent" or ctx.personal_memory) and not ctx.group)
            else f"shared:{ctx.memory_profile}"
            if cfg.shared_memory(ctx.memory_profile)
            else ctx.session,
            "loop": "proactive" if proactive or ctx.background else "main",
            "route": route,
            "assistant_name": cfg.assistant_name,
            "owner_name": cfg.owner_name if ctx.owner else ctx.user_name or name or ctx.actor_name or ctx.actor,
            "owner": ctx.owner,
            "collaborative": ctx.collaborative,
        }
        await self.store.put("turn", ctx.turn, body, execution_session)
        hooks = self.hooks
        info = Turn(
            ctx.turn,
            execution_session,
            ctx.actor,
            ctx.owner,
            ctx.group,
            ctx.background or bool(ctx.routine_event),
            ctx.mode,
            route,
            text,
            ctx,
        )
        final = ""
        execution = TurnExecution(
            cfg, self.llm, ctx.session,
            context_session=execution_session if actor is not None else "",
            steps=remaining(attempt.goal, "steps") if attempt else None,
            seconds=remaining(attempt.goal, "seconds") if attempt else None,
            exhausted=(lambda: remaining(attempt.goal, "tokens") == 0) if attempt else None,
        )
        history: list[dict] = []
        current_start = 0
        goal_anchor = (
            "\n\n" + t("agent.goal.objective", objective=attempt.goal["objective"], marker=NEEDS_INPUT)
            if attempt else ""
        )
        anchors = goal_anchor
        if hooks is not None:
            await hooks.call("agent_begin", info)

        preview_id = ""
        preview_text = ""
        answer_start: int | None = 0
        final_start: int | None = 0
        preview_timer: asyncio.TimerHandle | None = None

        def emit_preview() -> None:
            nonlocal preview_timer
            preview_timer = None
            self.store.bus.emit({
                "kind": "chat_reply", "session": ctx.session,
                "id": preview_id, "text": preview_text,
                "turn": ctx.turn, "answer_start": answer_start,
            })

        def preview_phase(phase: str) -> None:
            # A tool can appear after text. Keep that text in the web timeline,
            # but retract it immediately from clients previewing the final answer.
            nonlocal answer_start
            start = len(preview_text) if phase == "final_answer" else None
            if start == answer_start:
                return
            answer_start = start
            if preview_id and start is None:
                if preview_timer is not None:
                    preview_timer.cancel()
                emit_preview()

        def finish_preview(committed: bool = False, *, has_calls: bool = False) -> None:
            nonlocal preview_id, preview_text, preview_timer, answer_start
            if preview_timer is not None:
                preview_timer.cancel()
                preview_timer = None
            if preview_id:
                self.store.bus.emit({
                    "kind": "chat_reply_end", "session": ctx.session,
                    "id": preview_id, "committed": committed,
                    "turn": ctx.turn, "answer_start": None if has_calls else answer_start,
                    "text": preview_text if committed and not has_calls else "",
                })
            preview_id = preview_text = ""
            answer_start = 0

        def preview(delta: str, *, handoff: bool = False) -> None:
            nonlocal preview_id, preview_text, preview_timer
            if not delta:
                finish_preview()
                return
            preview_text += delta
            if not preview_id:
                visible = preview_text.strip()
                if not visible or (handoff and WORK_HANDOFF.startswith(visible)):
                    return
                preview_id = uid()
                emit_preview()
            elif answer_start is not None and len(preview_text) - len(delta) == answer_start:
                if preview_timer is not None:
                    preview_timer.cancel()
                emit_preview()
            elif preview_timer is None:
                preview_timer = asyncio.get_running_loop().call_later(0.04, emit_preview)

        stream = actor is not None and not ctx.background and execution_session == ctx.session and ctx.capabilities.preview and ctx.stream_reply
        # Response hooks can rewrite the entire output before it becomes visible.
        stream_text = stream and (hooks is None or not hooks.has("llm_response"))
        reply_stream = None

        async def finalize_reply_stream(text: str = "") -> str:
            nonlocal reply_stream
            if reply_stream is None:
                return text
            active, reply_stream = reply_stream, None
            return await active.finish(text)

        async def begin_reply_stream() -> ReplyStream | None:
            if (
                actor is not None
                and not (ctx.background or attempt or proactive)
                and execution_session == ctx.session and self.open_stream is not None
                and (hooks is None or not hooks.has("llm_response"))
            ):
                return await self.open_stream(ctx)
            return None

        async def collect_steering() -> list[dict]:
            messages = []
            while actor and actor.steering:
                origin, steering = actor.steering.popleft()
                item = {
                    "role": "user",
                    "content": prefix + prompt_text("STEER_TAG") + steering,
                    "_original_content": steering,
                    "_speaker": cfg.owner_name if ctx.owner else name or ctx.actor_name or ctx.actor,
                }
                if origin.web_message_ids:
                    item["_client_ids"] = list(origin.web_message_ids)
                await append(item)
                messages.append(item)
            return messages

        try:
            async with asyncio.timeout_at(execution.deadline):
                zone = ZoneInfo(cfg.proactive.timezone)
                personal = (ctx.owner and ctx.mode == "agent" or ctx.personal_memory) and not ctx.group
                private_memory = personal or (ctx.collaborative and not ctx.interject)
                if ctx.collaborative and not ctx.access.granted("memory_search", "memory"):
                    private_memory = False
                recent = []
                if private_memory and self.short_term:
                    recent = await self.short_term.recent(
                        limit=5, memory_profile=ctx.memory_profile
                    )
                # Skip context the conversation window already shows: this session's own
                # turns, summaries injected by a visible turn and an unchanged mood.
                # Background and routine turns read a different slice of history.
                injected_key = self.store.memory_context_key(ctx.session, ctx.memory_profile)
                injected: dict = {}
                foreground = actor is not None and not ctx.background and not ctx.routine_event
                if foreground:
                    injected = await self.store.get("context_injected", injected_key) or {}
                dialogue = (
                    cfg.agent_chat_handoff and route == "agent_chat" and actor is not None
                    and ctx.capabilities.dialogue
                )
                context = ContextManager(self.store, self.llm)
                cutoff = None
                if dialogue:
                    chat_system += prompt_text("WORK_HANDOFF", marker=WORK_HANDOFF)
                    chat_window = await execution.history_budget(route, chat_system, [], tool_free=True)
                    _, _, cutoff = await self.store.context_window(
                        ctx.session, ctx.memory_profile, dialogue_only=True
                    )
                chat_route = route in {"chat", "agent_chat"}
                memory_budget = cfg.memory.chat_inject_chars if chat_route else cfg.memory.inject_chars
                shared_memory = cfg.shared_memory(ctx.memory_profile)
                recall_hint = self.recall_hints.pop(ctx.turn, None)
                recall = None
                if self.memory and cfg.memory.inject and memory_budget > 0 and (private_memory or shared_memory):
                    recall = self.memory.recall(
                        ctx, text, memory_budget, recall_hint, shared=shared_memory,
                        chat_mode=chat_route, dialogue=dialogue,
                    )
                history_hint = (
                    foreground and private_memory and cfg.context.history_hint
                    and (not ctx.collaborative or ctx.access.granted("history_query", "core"))
                    and self.history_index is not None and not ctx.interject
                    and not (attempt and attempt.synthetic)
                )
                verdicts = [] if dialogue and history_hint and recall_hint is None else None
                prepare_error = None
                mood = emotion_block
                clock = local_clock(zone)
                group_block = GroupContextBlock()
                group_bundle = None
                if ctx.group and not ctx.background and cfg.group_context_enabled(ctx.session):
                    can_query = False
                    if not ctx.interject:
                        group_bundle = ToolBundle.for_turn(self.registry, ctx, cfg.context)
                        can_query = cfg.group_context.query_tool and (
                            "group_context_query" in group_bundle.deferred_names
                            or any(s["function"]["name"] == "group_context_query" for s in group_bundle.specs)
                        )
                    group_block = await build_group_context(
                        self.store, self.llm, ctx, cfg, can_query=can_query, snapshot=ctx.interject,
                    )
                while True:
                    summaries = recent
                    emotion_block = mood
                    if foreground:
                        shown_summaries = injected.get("short_term", {})
                        shown_emotion = injected.get("emotion") or {}
                        visible = await self.store.visible_turns(
                            ctx.session,
                            ctx.memory_profile,
                            [
                                *shown_summaries.values(),
                                shown_emotion.get("turn"),
                                *(row["id"] for row in summaries if row.get("session") == ctx.session),
                            ],
                            cutoff=cutoff,
                        )
                        summaries = [
                            row
                            for row in summaries
                            if not (row.get("session") == ctx.session and row["id"] in visible)
                            and shown_summaries.get(row["id"]) not in visible
                        ]
                        if (
                            emotion_block
                            and shown_emotion.get("hash") == fingerprint(emotion_key)
                            and shown_emotion.get("turn") in visible
                        ):
                            emotion_block = ""
                    blocks = [emotion_block] if emotion_block else []
                    recalled = await recall.render(cutoff=cutoff) if recall else ""
                    if recalled:
                        blocks.append(recalled)
                    history_shown = dict(injected.get("history", {}))
                    if history_hint:
                        blocks.append(
                            await self.history_hint(
                                ctx, cfg, text, recall_hint, history_shown, cutoff=cutoff, verdicts=verdicts
                            )
                        )
                    if summaries:
                        blocks.append(recent_lines(summaries, zone))
                    context_prefix = (
                        group_block.rendered + text
                        + f"\n<context local_time='{clock}' timezone='{cfg.proactive.timezone}'>\n"
                    )
                    user = {
                        "role": "user",
                        "_turn_input": True,
                        **({"_goal_continuation": True} if attempt and attempt.synthetic else {}),
                        "_speaker": cfg.owner_name if ctx.owner else name or ctx.actor_name or ctx.actor,
                        "_original_content": text,
                        **({"_group_context": group_block.compact_text} if group_block.compact_text else {}),
                        "content": context_prefix + "\n".join(block for block in blocks if block) + "\n</context>",
                    }
                    if recalled and ctx.web_message_ids:
                        # Record the exact slice produced by recall, never infer trust from XML tags.
                        start = len(context_prefix) + (len(emotion_block) + 1 if emotion_block else 0)
                        user["_recall_span"] = [start, start + len(recalled)]
                    if not dialogue:
                        break
                    try:
                        previous_chat = await context.prepare(
                            ctx.session, cfg, user, owner=ctx.owner, current_turn=ctx.turn,
                            memory_profile=ctx.memory_profile, dialogue_only=True, history_budget=chat_window,
                        )
                    except PublicError as exc:
                        prepare_error = exc
                        break
                    assert cutoff is not None
                    if context.dialogue_start <= cutoff or not (recent or mood or recall or history_hint):
                        break
                    # Only discarded rows can change visibility. The cutoff strictly advances
                    # until the actual injected input and its selected history fit together.
                    cutoff = context.dialogue_start
                # Persist the original input even if context compression fails.
                if ctx.web_message_ids:
                    user["_client_ids"] = list(ctx.web_message_ids)
                # Interject turns carry a synthetic observation, not something anyone said.
                if not ctx.interject:
                    if edited_seq is not None:
                        await self.store.complete_input(ctx, edited_seq, user)
                        user["_seq"] = edited_seq
                    elif group_block.cursor_seq:
                        await append(user, group_cursor=(group_block.cursor_seq, group_block.epoch_seq))
                    else:
                        await append(user)
                    if (
                        ctx.web_message_ids and ctx.session.startswith("web:") and ctx.session != "web:owner"
                        and cfg.routes.get("light") and isinstance(user.get("_seq"), int)
                    ):
                        task = asyncio.create_task(self.generate_web_title(ctx.session, user["_seq"], text, cfg))
                        self.title_tasks.add(task)
                        task.add_done_callback(self.title_tasks.discard)
                if prepare_error is not None:
                    raise prepare_error
                if dialogue and recall is not None and not ctx.interject:
                    await recall.commit()
                if foreground and not ctx.interject:
                    shown = dict(injected.get("short_term", {}))
                    shown.update((row["id"], ctx.turn) for row in summaries)
                    emotion_shown = injected.get("emotion")
                    if emotion_block:
                        emotion_shown = {"hash": fingerprint(emotion_key), "turn": ctx.turn}
                    elif not emotion_key:
                        # A calm mood is never stated, so a later mood must be shown again.
                        emotion_shown = None
                    record = {
                        "short_term": dict(list(shown.items())[-200:]),
                        "emotion": emotion_shown,
                        "history": dict(list(history_shown.items())[-100:]),
                    }
                    previous = {
                        "short_term": injected.get("short_term", {}),
                        "emotion": injected.get("emotion"),
                        "history": injected.get("history", {}),
                    }
                    if record != previous:
                        await self.store.put(
                            "context_injected", injected_key, record, ctx.session
                        )
                history = [user]
                chat_reply = None
                steering = []
                if dialogue:
                    steering = await collect_steering()
                    chat_history = repair_history(previous_chat, None)
                    chat_history.append({**dialogue_message(user), "_turn_input": True})
                    chat_history.extend(dialogue_message(message) for message in steering)
                    if context_tokens(chat_history) > cfg.policy.max_context_tokens * 2:
                        raise PublicError("agent.contextLimit")
                    # The tool-free request excludes plugin request injections as well as tool specs.
                    log.debug(Text("agent.log.agentChat", count=len(chat_history)))
                    reply_stream = await begin_reply_stream()
                    opening = ""

                    def dialogue_delta(delta: str) -> None:
                        nonlocal opening
                        assert reply_stream is not None
                        if not delta or reply_stream.handle.text:
                            reply_stream.handle.add(delta)
                            return
                        opening += delta
                        visible = opening.strip()
                        if visible and not WORK_HANDOFF.startswith(visible):
                            reply_stream.handle.add(opening)
                            opening = ""

                    chat_reply = await execution.work(
                        execution.complete,
                        route,
                        chat_system,
                        chat_history,
                        [],
                        settings=cfg,
                        scope=ctx.session,
                        tool_free=True,
                        **(
                            {"on_text": dialogue_delta} if reply_stream
                            else {"on_text": partial(preview, handoff=True)} if stream_text else {}
                        ),
                    )
                    if chat_reply.text.strip() == WORK_HANDOFF and not chat_reply.calls:
                        finish_preview()
                        await finalize_reply_stream()
                        chat_reply = None
                        route = "agent"
                        if selected_model:
                            cfg.routes[route] = [selected_model]
                        info = replace(info, route=route)
                        body.update(route=route, agent_chat_handoff=True)
                        await self.store.put("turn", ctx.turn, body, ctx.session)
                        log.log("agent.log.handoff")
                    elif chat_reply.calls:
                        raise PublicError("agent.chatToolCall")

                tools: list[dict] = []
                bundle = execution.tool_bundle
                if chat_reply is None:
                    if route == "agent":
                        system += cfg.work_prompt_block(locale=locale)
                    system += session_hints
                    if not ctx.interject:
                        bundle = group_bundle or ToolBundle.for_turn(self.registry, ctx, cfg.context)
                        if (
                            route == "agent" and ctx.owner and actor is not None
                            and not (proactive or attempt or ctx.group or ctx.background or ctx.routine_event)
                        ):
                            bundle = bundle.for_desktop(self.registry, text)
                    tools = bundle.specs
                    # Proactive turns report their conclusion through an internal tool.
                    if proactive:
                        tools = [*tools, report_spec()]
                    if self.skills and any(t["function"]["name"] == "skill_read" for t in tools):
                        skill_prompt = await self.skills.prompt()
                        system += skill_prompt
                        execution.skill_prompt = skill_prompt
                    if actor is not None:
                        system += bundle.catalog_prompt
                    offered_tools = [] if actor is None else tools
                    work_window = await execution.history_budget(route, system, offered_tools)
                    if actor is None or ctx.routine_event:
                        # Read the origin's history without altering its ongoing conversation.
                        history = repair_history(
                            await self.store.history(
                                ctx.session,
                                limit=20,
                                include_commands=False,
                                memory_profile=ctx.memory_profile,
                            ),
                            min(cfg.policy.max_context_tokens, work_window) if work_window is not None else cfg.policy.max_context_tokens,
                        )
                    else:
                        try:
                            async with self.history_locks.setdefault(ctx.session, asyncio.Lock()):
                                previous = await execution.work(
                                    context.prepare, ctx.session, cfg, user,
                                    owner=ctx.owner, current_turn=ctx.turn, memory_profile=ctx.memory_profile,
                                    history_budget=work_window,
                                    history_query=(
                                        any(spec["function"]["name"] == "history_query" for spec in tools)
                                        if ctx.user_id or ctx.owner or ctx.group else None
                                    ),
                                )
                        except PublicError as exc:
                            if exc.args == ("agent.context.limit",):
                                raise TurnLimit("context") from None
                            raise
                        history = previous_screens(
                            repair_history(previous, None), fresh=bundle.desktop_only
                        )
                    current_start = len(history)
                    history.extend([user, *steering])
                    if bundle.desktop_only and not steering and isinstance(user.get("content"), str):
                        from shiritaibot.cua.preview import preview as desktop_preview

                        note = await execution.work(desktop_preview, self.registry, ctx, text)
                        if note:
                            execution.desktop_observed = True
                            history[-1] = {**user, "content": user["content"] + "\n\n" + note}
                nudged = False
                last_plan = None
                last_plan_step = 0
                # What the conversation already shows the model; step-varying state is
                # appended to the tail only when it changes, never to the system prompt.
                shown_plan: list | None = None
                shown_subagents = ""
                shown_revision = execution.revision
                sent_tail: dict | None = None
                async def checkpoint(messages, summary, through):
                    await self.store.put(
                        "turn_context", ctx.turn, {"summary": summary, "seq": through},
                        execution_session,
                    )

                while True:
                    step = execution.steps
                    if chat_reply is None:
                        subagent_anchor = await self.goals.results(attempt) if attempt else ""
                        history.extend(await collect_steering())
                        work_window = await execution.history_budget(route, system + goal_anchor, offered_tools)
                        await execution.reduce(history, current_start, system + goal_anchor, checkpoint, window=work_window)
                        if execution.revision != shown_revision:
                            # Pruning or compaction may have dropped earlier notes.
                            shown_plan, shown_subagents = None, ""
                            shown_revision = execution.revision
                        notes = []
                        if ctx.mode == "agent" and not (ctx.background or ctx.interject or ctx.routine_event):
                            plan = await read_plan(self.store, ctx.session, ctx.memory_profile)
                            anchors = goal_anchor + plan_anchor(plan)
                            if last_plan != plan:
                                last_plan, last_plan_step = plan, step
                            elif step - last_plan_step == 6 and any(
                                item["status"] in {"pending", "in_progress", "blocked"} for item in plan
                            ):
                                notes.append(t("agent.execution.planReminder"))
                            if plan and plan != shown_plan:
                                notes.insert(0, plan_anchor(plan))
                            shown_plan = plan
                        if subagent_anchor and subagent_anchor != shown_subagents:
                            notes.append(subagent_anchor)
                        shown_subagents = subagent_anchor
                        attach_notes(history, notes, sent_tail)
                        execution.reserve_step(tool_free=not tools or actor is None or cfg.policy.max_steps == 1)
                        if attempt:
                            await self.goals.checkpoint_steps(attempt, execution.steps)
                        log.debug(Text("agent.log.step", value=step + 1, count=len(history)))
                        request = LLMRequest(system + goal_anchor, history, tools, route, step)
                        if hooks is not None and hooks.has("llm_request"):
                            # Plugins edit a copy: the stored conversation never changes.
                            request.messages, request.tools = deepcopy(history), deepcopy(tools)
                            await hooks.call("llm_request", info, request)
                        if not request.tools:
                            reply_stream = await begin_reply_stream()
                        reply = await execution.work(
                            execution.complete,
                            route,
                            request.system_prompt,
                            request.messages,
                            [] if actor is None else request.tools,
                            settings=cfg,
                            scope=ctx.session,
                            **(
                                {"on_text": reply_stream.handle.add} if reply_stream
                                else {"on_text": preview, "on_phase": preview_phase} if stream_text else {}
                            ),
                        )
                        sent_tail = history[-1] if history else None
                        if attempt:
                            await self.goals.ack_results(attempt)
                    else:
                        execution.steps += 1
                        reply = chat_reply
                    if hooks is not None and hooks.has("llm_response"):
                        response = LLMResponse(reply.text, tuple(reply.calls))
                        await hooks.call("llm_response", info, response)
                        if isinstance(response.text, str):
                            reply.text = response.text
                    waiting_text = ""
                    if attempt and not reply.calls and reply.text.lstrip().startswith(NEEDS_INPUT):
                        waiting_text = reply.text.lstrip().removeprefix(NEEDS_INPUT).strip()
                        if waiting_text:
                            reply.text = waiting_text
                    if actor is None:
                        body["status"] = "completed"
                        if reply.calls or not reply.text.strip():
                            return None
                        return "<pass>" if _is_pass(reply.text) else reply.text.strip()
                    if ctx.interject and not reply.calls and _is_pass(reply.text):
                        log.log("agent.log.noInterject")
                        body["status"] = "completed"
                        return
                    message = {
                        "role": "assistant",
                        "content": reply.text,
                        "_opaque": reply.opaque,
                        "_speaker": cfg.assistant_name,
                    }
                    if reply.calls:
                        message["tool_calls"] = reply.calls
                    if preview_id:
                        message["_stream_id"] = preview_id
                    await append(message)
                    if stream and not preview_id:
                        self.store.bus.emit({"kind": "chat_history", "session": ctx.session})
                    if not reply.calls:
                        final_start = answer_start
                    finish_preview(committed=True, has_calls=bool(reply.calls))
                    history.append(message)
                    if not reply.calls:
                        if proactive and not nudged and not _is_loop_result(reply.text):
                            nudged = True
                            log.warning("agent.log.noReport")
                            item = {"role": "user", "content": prompt_text("REPORT_REMINDER")}
                            await append(item)
                            history.append(item)
                            continue
                        if not proactive:
                            log.log(Text("agent.log.reply", value=brief(reply.text, 1000) or t("agent.log.empty")))
                        final = reply.text or t("agent.noDisplayable")
                        if not attempt or waiting_text:
                            if ctx.group_wake and self.deliver_group_reply:
                                await self.deliver_group_reply(ctx.session, final, ctx.group_wake)
                            else:
                                remaining_text = await finalize_reply_stream(final)
                                if remaining_text:
                                    await self.deliver(execution_session, remaining_text)
                        body["status"] = TurnState.WAITING_INPUT if waiting_text else TurnState.COMPLETED
                        return
                    if cfg.policy.max_steps == 1:
                        raise TurnLimit("steps")
                    await finalize_reply_stream()
                    # Main-loop text is visible before tools run; proactive turns
                    # deliver only their final structured notification decision.
                    if not proactive and not ctx.background and reply.text.strip():
                        log.log(Text("agent.log.reply", value=brief(reply.text, 1000)))
                        await self.deliver(ctx.session, reply.text)
                    report = None
                    for call_index, call in enumerate(reply.calls):
                        function = call["function"]
                        called = time.monotonic()
                        try:
                            function = bundle.resolve(function, self.registry, ctx)
                        except PublicError as exc:
                            output = canonical({"error": str(exc)})
                        else:
                            output = None
                        if output is None and proactive and call["function"]["name"] == REPORT_TOOL:
                            report, output = _report(function["arguments"])
                            if report is None:
                                log.warning("agent.log.reportInvalid")
                        elif output is None:
                            try:
                                shown = json.loads(function["arguments"] or "{}")
                            except (TypeError, ValueError):
                                shown = function["arguments"]
                            log.log(
                                Text("agent.log.toolCall", name=function['name'], value=brief(shown, 120) or t("agent.log.noArgs"))
                            )
                            requested_at = now().timestamp()
                            try:
                                output = await execution.work(
                                    bundle.execute, self.registry,
                                    execution.tool_context(ctx, function, call["id"], model_id=getattr(reply, "model_id", "")), function, hooks, info,
                                    history=ReviewHistory(history, current_start, actor.steering if actor else ()),
                                )
                            except InteractionRequired as interaction:
                                elapsed = time.monotonic() - called
                                if proactive and self.wait_for_interaction is not None:
                                    await self.wait_for_interaction(
                                        ctx.session, interaction, requested_at
                                    )
                                body["status"] = TurnState.WAITING_INPUT
                                await append(
                                    {
                                        "role": "tool",
                                        "tool_call_id": call["id"],
                                        "_tool_name": function["name"],
                                        "_tool_elapsed_ms": round(elapsed * 1000),
                                        "content": canonical({"waiting": interaction.reason}),
                                    }
                                )
                                if not proactive:
                                    final = interaction.reason
                                    await append({"role": "assistant", "content": final})
                                    await self.deliver(execution_session, final)
                                return
                            ok, summary = tool_outcome(output)
                            spent = time.monotonic() - called
                            if ok:
                                log.log(
                                    Text("agent.log.toolDone", name=function['name'], spent=spent, summary=summary)
                                )
                            else:
                                log.warning(
                                    Text("agent.log.toolFailed", name=function['name'], spent=spent, summary=summary)
                                )
                        result = {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "_tool_name": function["name"],
                            "_tool_elapsed_ms": round((time.monotonic() - called) * 1000),
                            "content": execution.observe_result(function, output),
                        }
                        await append(result)
                        if stream:
                            self.store.bus.emit({"kind": "chat_history", "session": ctx.session})
                        history.append(result)
                        if execution.handoff:
                            for skipped in execution.skipped_after_handoff(reply.calls[call_index + 1:]):
                                await append(skipped)
                            final = execution.handoff
                            body["status"] = TurnState.WAITING_INPUT
                            await append({"role": "assistant", "content": final})
                            await self.deliver(execution_session, final)
                            return
                        if (
                            bundle.desktop_only and ctx.owner and not proactive and not attempt
                            and not ctx.group and not ctx.background and not ctx.interject
                            and len(reply.calls) == 1 and not steering and not actor.steering
                        ):
                            from shiritaibot.cua.receipt import confirmed_reply

                            receipt = confirmed_reply(function, result["content"], text)
                            if receipt:
                                final = receipt
                                body["steps"] = step + 1
                                body["status"] = TurnState.COMPLETED
                                await append({"role": "assistant", "content": final})
                                await self.deliver(execution_session, final)
                                return
                        if execution.repeat_limit_reached:
                            raise TurnLimit("repeat")
                    if report is not None:
                        log.log(
                            Text("agent.log.notify", value=t("agent.log.send") if report.notify else t("agent.log.silent"), brief=brief(report.reason, 120))
                        )
                        final = canonical(report.model_dump())
                        await self.deliver(execution_session, final)
                        body["status"] = "completed"
                        return
                    body["steps"] = step + 1
                    await self.store.put("turn", ctx.turn, body, execution_session)
        except TurnLimit as limit:
            if actor is None:
                return None
            finish_preview()
            body["status"] = TurnState.WRAPPING_UP
            await self.store.put("turn", ctx.turn, body, execution_session)
            try:
                final = await execution.wrap(str(limit), route, system + anchors, history, repair_history)
                body["status"] = execution.state
            except asyncio.CancelledError:
                body["status"] = TurnState.CANCELLED
                raise
            except Exception as exc:
                body["status"] = TurnState.FAILED
                log.warning(Text("agent.log.turnFailed", error=describe_error(exc)))
                final = t("agent.execution.wrapFailed")
            await append({"role": "assistant", "content": final})
            if ctx.group_wake and self.deliver_group_reply:
                await self.deliver_group_reply(ctx.session, final, ctx.group_wake)
            else:
                await self.deliver(execution_session, final)
        except asyncio.CancelledError:
            body["status"] = "cancelled"
            log.log(Text("agent.log.turnCancelled", count=body['steps'], value=time.monotonic() - started))
            raise
        except TimeoutError:
            # asyncio.timeout(max_turn_seconds) 到期；工具自身超时已在 tools 层消化，
            # 走到这里的基本都是整轮时间超限。给出与步数超限一致的指引而非裸类型名。
            body["status"] = "failed"
            error = (
                t("agent.timeLimit", max_turn_seconds=cfg.policy.max_turn_seconds, count=body['steps'])
            )
            log.error(Text("agent.log.turnFailed", error=error))
            if actor is None:
                return None
            await append({"role": "assistant", "content": error})
            final = error
            await self.deliver(execution_session, error)
        except Exception as exc:
            body["status"] = "failed"
            log.error(
                Text("agent.log.turnFailed", error=describe_error(exc)),
                exc=None if isinstance(exc, (PublicError, TimeoutError)) else exc,
            )
            # The reply may land in a group chat: keep the error, its code and the provider's
            # detail, but not the request endpoint (that stays in the log line above).
            reason = describe_error(exc, endpoint=False)
            error = reason if isinstance(exc, PublicError) else t("agent.turnFailed", name=reason)
            if actor is None:
                return None
            await append({"role": "assistant", "content": error})
            final = error
            await self.deliver(execution_session, error)
        finally:
            finish_preview()
            await finalize_reply_stream()
            await repair_checkpoint()
            body["model_steps"] = execution.steps
            body["model_elapsed_ms"] = round(execution.model_seconds * 1000)
            body["elapsed_ms"] = round((time.monotonic() - started) * 1000)
            if hooks is not None and hooks.has("agent_done"):
                result = AgentResult(body["status"], body["steps"], final)
                # Shielded so a cancelled turn still reports its end to plugins.
                await asyncio.shield(hooks.call("agent_done", info, result))
            if body["status"] == "completed":
                log.log(
                    Text("agent.log.turnDone", count=body['steps'], value2=time.monotonic() - started)
                )
            body["finished"] = now().isoformat()
            await self.store.put("turn", ctx.turn, body, execution_session)
            if (
                cfg.web_input_prediction and cfg.routes.get("light")
                and ctx.web_message_ids and ctx.session.startswith("web:")
                and body["status"] == "completed" and not ctx.background
            ):
                self.prediction_turns.append((ctx.session, ctx.turn))
            if ctx.capabilities.persistent_inbox and not ctx.background:
                self.store.bus.emit({
                    "kind": "web_task_finished", "id": ctx.turn, "session": ctx.session,
                    "status": body["status"],
                    "text": final[final_start:final_start + 256]
                    if stream and body["status"] == "completed" and final_start is not None else "",
                })
            if self.short_term and body["summary_eligible"]:
                await self.short_term.enqueue(ctx, body["status"])
                body["summary_enqueued"] = True
                await self.store.put("turn", ctx.turn, body, ctx.session)
            if attempt:
                assert actor is not None
                report = await self.goals.finish(
                    actor, ctx, cfg, attempt, body["status"], execution.steps, history, final,
                )
                if body["status"] == TurnState.COMPLETED and final:
                    await self.deliver(execution_session, final)
                if report:
                    await append({"role": "assistant", "content": report})
                    await self.deliver(execution_session, report)
