from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal, Protocol

Mode = Literal["streaming", "batch"]


@dataclass(frozen=True)
class TranscriptEvent:
    kind: Literal["partial", "final"]
    text: str
    segment_id: str


@dataclass(frozen=True)
class TranscriptResult:
    text: str
    provider_id: str
    protocol: str
    mode: Mode
    duration_seconds: float
    language: str = ""


class SttStreamSession(Protocol):
    async def send_audio(self, pcm: bytes) -> None: ...
    async def finish(self) -> None: ...
    async def close(self) -> None: ...
    def events(self) -> AsyncIterator[TranscriptEvent]: ...
