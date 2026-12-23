"""Validated, transport-neutral event and delivery schemas for adapter authors."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol

from pydantic import Field, TypeAdapter

from shiritaibot.api.channel import HintProvider, ReplyStream
from shiritaibot.core import DIRECT_CHAT, GROUP_CHAT, ChannelCapabilities, Context, Model

PeerId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.@-]{1,128}$")]


class IncomingMessage(Model):
    kind: Literal["message"] = "message"
    message_id: str = Field(min_length=1, max_length=256)
    sender_id: PeerId
    sender_name: str = ""
    group_id: PeerId | None = None
    text: str
    mentioned: bool = False
    segments: list[dict] = Field(default_factory=list)
    raw: dict = Field(default_factory=dict)


class GroupJoined(Model):
    kind: Literal["group_joined"] = "group_joined"
    group_id: PeerId


class AdapterNotice(Model):
    kind: Literal["notice"] = "notice"
    event_id: str = Field(min_length=1, max_length=256)
    topic: PeerId
    title: str = Field(min_length=1, max_length=200)
    payload: dict = Field(default_factory=dict)


AdapterEvent = Annotated[IncomingMessage | GroupJoined | AdapterNotice, Field(discriminator="kind")]
EVENT_SCHEMA = TypeAdapter(AdapterEvent)
EventSink = Callable[[AdapterEvent], Awaitable[None]]


@dataclass(frozen=True)
class Delivery:
    id: str
    kind: Literal["private", "group"]
    target: str
    text: str
    image: bytes | None = None
    file: bytes | None = None
    filename: str = ""


class Transport(Protocol):
    @property
    def status(self) -> str: ...
    async def run(self) -> None: ...
    async def send(self, message: Delivery) -> str: ...


@dataclass(frozen=True)
class Adapter:
    """The factory receives its instance config and an instance-bound event sink."""

    name: str
    connect: Callable[[Any, EventSink], Transport]
    direct: ChannelCapabilities = DIRECT_CHAT
    group: ChannelCapabilities = GROUP_CHAT
    hints: HintProvider | None = None
    stream: Callable[[Context], Awaitable[ReplyStream | None]] | None = None
    text_limit: int = 3500
