"""Transport-neutral services for a conversation turn."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from shiritaibot.core import Context


class StreamHandle(Protocol):
    @property
    def text(self) -> str: ...
    def add(self, delta: str) -> None: ...


@dataclass(frozen=True)
class ReplyStream:
    """The adapter owns finalization and returns any text still to be delivered."""

    handle: StreamHandle
    finish: Callable[[str], Awaitable[str]]



@dataclass(frozen=True)
class ChannelHints:
    work: str = ""
    dialogue: str = ""


class HintProvider(Protocol):
    def __call__(self, ctx: Context, settings: Any, registry: Any) -> ChannelHints: ...
