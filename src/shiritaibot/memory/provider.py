"""Adapt the application's memory profiles to the agent's per-turn contract."""

from collections.abc import Callable
from dataclasses import dataclass

from shiritaibot.core import Context
from shiritaibot.memory.judge import recall_question
from shiritaibot.memory.longterm import MemoryManager
from shiritaibot.memory.recall import MemoryDelivery, MemoryRecall
from shiritaibot.prompts import prompt


@dataclass
class TurnRecall:
    pipeline: MemoryRecall
    ctx: Context
    text: str
    budget: int
    hint: float | None
    shared: bool
    chat_mode: bool
    delivery: MemoryDelivery | None

    async def render(self, *, cutoff: int | None) -> str:
        return await self.pipeline.render(
            self.ctx, self.text, self.budget, self.hint, shared=self.shared,
            chat_mode=self.chat_mode, cutoff=cutoff, delivery=self.delivery,
        )

    async def commit(self) -> None:
        if self.delivery is not None:
            await self.pipeline.record_delivery(self.ctx, self.delivery)


@dataclass
class ProfileMemory:
    resolve: Callable[[str], MemoryManager]

    def question(self, ctx: Context, settings) -> dict | None:
        if ctx.owner and not ctx.group and settings.memory.inject:
            return recall_question(prompt("ROUTER_RECALL_SUBJECT"))
        return None

    def probability(self, answer) -> float | None:
        if isinstance(answer, dict) and isinstance(answer.get("noul"), (int, float)):
            return float(answer["noul"])
        return None

    def history_judge(self, profile: str):
        return self.resolve(profile).judge

    async def anchor_user(self, ctx: Context) -> None:
        await self.resolve(ctx.memory_profile).anchor_user(ctx)

    async def search(self, profile: str, query: str, limit: int) -> list[dict]:
        return (await self.resolve(profile).search(query=query, limit=limit))["results"]

    def recall(
        self, ctx: Context, text: str, budget: int, hint: float | None, *,
        shared: bool, chat_mode: bool, dialogue: bool,
    ) -> TurnRecall:
        return TurnRecall(
            MemoryRecall(self.resolve(ctx.memory_profile)), ctx, text, budget, hint,
            shared, chat_mode, MemoryDelivery() if dialogue else None,
        )
