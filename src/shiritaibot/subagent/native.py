from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from pathlib import Path

from shiritaibot.agent import repair_history
from shiritaibot.agent.context import ReviewHistory
from shiritaibot.agent.execution import TurnExecution, TurnLimit, TurnState
from shiritaibot.api.event import Turn
from shiritaibot.auth.delegation import native_context
from shiritaibot.core import (
    NEEDS_INPUT,
    Context,
    InteractionRequired,
    PublicError,
    canonical,
    delegated_workspace,
    uid,
)
from shiritaibot.i18n import current_locale
from shiritaibot.prompts import prompt as prompt_text
from shiritaibot.tools.deferred import ToolBundle


@dataclass(frozen=True)
class DynamicSubagentSpec:
    id: str
    instructions: str = ""
    model: str = ""
    tools: tuple[str, ...] | None = None
    skills: tuple[str, ...] | None = None
    read_only: bool = False
    kind: str = "shiritaibot"


class NativeRunner:
    def __init__(self, config, store, llm, registry, skills, hooks=None):
        self.config, self.store, self.llm = config, store, llm
        self.registry, self.skills = registry, skills
        self.hooks = hooks

    async def run(
        self, key: str, ctx: Context, instance, workspace: Path, prompt: str, system: str
    ):
        cfg = self.config.value.model_copy(deep=True)
        if instance.model:
            cfg.routes["agent"] = [instance.model]
        execution = TurnExecution(cfg, self.llm, ctx.session, time_limited=False)
        ctx = native_context(
            replace(ctx, turn=uid(), tool_call_id="", subagent_run=key),
            instance, self.registry.tools, dynamic=isinstance(instance, DynamicSubagentSpec),
        )
        lang = current_locale.get() or cfg.locale
        system = (
            prompt_text("SUBAGENT_SYSTEM", lang, id=instance.id)
            + cfg.work_prompt_block(locale=lang)
            + system
        )
        if instance.instructions:
            system += "\n\n" + instance.instructions
        bundle = ToolBundle.for_turn(self.registry, ctx, cfg.context)
        execution.tool_bundle = bundle
        if any(t["function"]["name"] == "skill_read" for t in bundle.specs):
            execution.skill_prompt = await self.skills.prompt(ctx.access.skills)
            system += execution.skill_prompt
        system += bundle.catalog_prompt

        saved = await self.store.get("subagent_history", key) or {}
        history = repair_history(saved.get("messages", []), None)
        history.append({"role": "user", "content": prompt, "_turn_input": True})
        window = await execution.history_budget("agent", system, bundle.specs)
        history = repair_history(history, min(cfg.policy.max_context_tokens, window) if window is not None else cfg.policy.max_context_tokens)
        start = len(history) - 1

        async def checkpoint(messages=None, summary=None, through=0):
            await self.store.put(
                "subagent_history", key,
                {"messages": history if messages is None else messages,
                 "summary": execution.summary if summary is None else summary,
                 "steps": execution.steps, "status": execution.state},
                ctx.session,
            )

        await checkpoint()
        try:
            result = await self.run_steps(ctx, workspace, system, history, start, execution, checkpoint)
        except TurnLimit as limit:
            try:
                result = await execution.wrap(str(limit), "agent", system, history, repair_history)
            except asyncio.CancelledError:
                execution.state = TurnState.CANCELLED
                raise
            except Exception:
                execution.state = TurnState.FAILED
                raise
        except asyncio.CancelledError:
            execution.state = TurnState.CANCELLED
            raise
        except Exception:
            execution.state = TurnState.FAILED
            raise
        finally:
            history[:] = repair_history(history, None)
            if execution.state == TurnState.BUDGET_STOPPED:
                history.append({"role": "assistant", "content": result})
            await checkpoint()
        return result

    async def run_steps(self, ctx, workspace, system, history, start, execution, checkpoint):
        info = Turn(ctx.turn, ctx.session, ctx.actor, ctx.owner, ctx.group, ctx.background,
                    ctx.mode, "agent", history[start]["content"], ctx)
        while True:
            settings = self.config.value
            if not settings.adapter_context_valid(ctx) or (
                not ctx.background and ctx.memory_profile != settings.context_memory(ctx)
            ) or (
                ctx.user_id and ctx.channel_ref and not await self.registry.permissions.context_valid(ctx)
            ):
                raise PublicError("subagent.sourceChanged")
            bundle = execution.tool_bundle
            tools = bundle.specs
            window = await execution.history_budget("agent", system, tools)
            await execution.reduce(history, start, system, checkpoint, window=window)
            execution.reserve_step()
            reply = await execution.work(
                execution.complete, "agent", system, history, tools,
                settings=execution.cfg, scope=ctx.session,
            )
            message = {"role": "assistant", "content": reply.text, "_opaque": reply.opaque}
            if reply.calls:
                message["tool_calls"] = reply.calls
            history.append(message)
            await checkpoint()
            if not reply.calls:
                if not reply.text.strip():
                    raise PublicError("subagent.noResult")
                execution.state = (
                    TurnState.WAITING_INPUT if reply.text.lstrip().startswith(NEEDS_INPUT)
                    else TurnState.COMPLETED
                )
                return reply.text
            for call_index, call in enumerate(reply.calls):
                fn = call["function"]
                token = delegated_workspace.set((ctx.session, workspace))
                try:
                    fn = bundle.resolve(fn, self.registry, ctx)
                    output = await execution.work(
                        bundle.execute, self.registry, execution.tool_context(ctx, fn, call["id"], model_id=getattr(reply, "model_id", "")),
                        fn, self.hooks, info, history=ReviewHistory(history, start),
                    )
                except PublicError as exc:
                    output = canonical({"error": str(exc)})
                except InteractionRequired as request:
                    history.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "_tool_name": fn["name"],
                            "content": canonical({"waiting": request.reason}),
                        }
                    )
                    execution.state = TurnState.WAITING_INPUT
                    return f"{NEEDS_INPUT} {request.reason}"
                finally:
                    delegated_workspace.reset(token)
                history.append({
                    "role": "tool", "tool_call_id": call["id"],
                    "_tool_name": fn["name"],
                    "content": execution.observe_result(fn, output),
                })
                if execution.handoff:
                    history.extend(execution.skipped_after_handoff(reply.calls[call_index + 1:]))
                    await checkpoint()
                    execution.state = TurnState.WAITING_INPUT
                    return f"{NEEDS_INPUT} {execution.handoff}"
                await checkpoint()
                if execution.repeat_limit_reached:
                    raise TurnLimit("repeat")
