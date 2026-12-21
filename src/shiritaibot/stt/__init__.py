import asyncio
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace

from shiritaibot.config import SttConfig, SttProviderConfig
from shiritaibot.core import PublicError, canonical, uid
from shiritaibot.i18n import t
from shiritaibot.stt import drivers
from shiritaibot.stt.audio import BYTES_PER_SECOND, FRAME_BYTES, Audio
from shiritaibot.stt.base import TranscriptResult

Emit = Callable[[dict], Awaitable[None]]


class Recording:
    def __init__(self, config: SttConfig):
        self.audio = bytearray()
        self.limit = min(
            config.max_duration_seconds * BYTES_PER_SECOND, config.max_audio_mb * 1024**2
        )
        self.stopped = asyncio.Event()
        self.changed = asyncio.Event()

    def feed(self, frame: bytes) -> None:
        if self.stopped.is_set() or not frame or len(frame) % 2 or len(frame) > FRAME_BYTES:
            raise PublicError("stt.invalidAudio")
        if len(self.audio) + len(frame) > self.limit:
            raise PublicError("stt.audioLimit")
        self.audio.extend(frame)
        self.changed.set()

    def stop(self) -> None:
        self.stopped.set()
        self.changed.set()

    @property
    def duration(self) -> float:
        return len(self.audio) / BYTES_PER_SECOND

    async def frames(self):
        offset = 0
        while True:
            if offset < len(self.audio):
                frame = bytes(self.audio[offset : offset + FRAME_BYTES])
                offset += len(frame)
                yield frame
            elif self.stopped.is_set():
                return
            else:
                self.changed.clear()
                await self.changed.wait()


class SttManager:
    def __init__(self, config, vault, store, llm=None):
        self.config, self.vault, self.store = config, vault, store
        self.llm = llm
        self.active = 0
        self.failures: dict[tuple[str, str, str], tuple[int, float]] = {}

    @asynccontextmanager
    async def slot(self):
        if self.active >= 4:
            raise PublicError("stt.busy")
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1

    def candidates(self, config: SttConfig, *, batch: bool = False) -> list[SttProviderConfig]:
        providers = {provider.id: provider for provider in config.providers if provider.enabled}
        ids = (config.routes.batch or config.routes.realtime) if batch else config.routes.realtime
        return (
            [
                providers[id_]
                for id_ in dict.fromkeys(ids)
                if id_ in providers and (not batch or providers[id_].protocol in drivers.BATCH)
            ]
            if config.enabled
            else []
        )

    def status(self):
        config = self.config.value.stt
        candidates = self.candidates(config)
        provider = candidates[0] if candidates else None
        return {
            "ready": provider is not None,
            "mode": ("streaming" if provider.protocol in drivers.STREAMING else "batch")
            if provider
            else None,
            "auto_send": config.auto_send,
            "pet_default_voice": config.pet_default_voice,
            "silence_auto_stop_ms": config.silence_auto_stop_ms,
            "max_duration_seconds": config.max_duration_seconds,
            "max_audio_mb": config.max_audio_mb,
        }

    async def key(self, provider):
        value = provider.api_key
        if value.startswith(("secret:", "env:")):
            key = await self.vault.resolve(value)
            if not key:
                raise PublicError("stt.missingKey")
            return key
        return value

    async def record(self, provider, mode, duration, status):
        # Usage is independent of transcript delivery and contains no audio or text.
        await self.store.put(
            "usage",
            uid(),
            {
                "kind": "stt",
                "provider": provider.id,
                "model": provider.model,
                "protocol": provider.protocol,
                "mode": mode,
                "status": status,
                "duration_seconds": duration,
                "currency": provider.currency,
                "cost": duration / 60 * provider.price_per_minute if status == "ok" else 0,
            },
        )

    @staticmethod
    def fingerprint(provider):
        return provider.id, provider.protocol, provider.base_url

    def available(self, provider):
        return self.failures.get(self.fingerprint(provider), (0, 0))[1] <= time.monotonic()

    async def failed(self, provider, mode, duration):
        fingerprint = self.fingerprint(provider)
        count, until = self.failures.get(fingerprint, (0, 0))
        count = (0 if until and until < time.monotonic() else count) + 1
        if len(self.failures) >= 256:
            self.failures.pop(next(iter(self.failures)))
        self.failures[fingerprint] = (count, time.monotonic() + 20 if count >= 3 else 0)
        await self.record(provider, mode, duration, "failed")

    async def batch(self, audio, providers, language, *, test=False):
        compatible = [provider for provider in providers if drivers.accepts(provider, audio)]
        if not compatible:
            raise PublicError("stt.noCompatibleAudio")
        for provider in compatible:
            if not test and not self.available(provider):
                continue
            try:
                text, duration, recognized = await drivers.transcribe(
                    provider, await self.key(provider), audio, provider.language or language
                )
            except drivers.UPSTREAM_ERRORS:
                if not test:
                    await self.failed(provider, "batch", audio.duration)
                continue
            if not test:
                self.failures.pop(self.fingerprint(provider), None)
                await self.record(provider, "batch", duration, "ok")
            return TranscriptResult(
                text, provider.id, provider.protocol, "batch", duration, recognized
            )
        raise PublicError("stt.allFailed")

    async def polish(self, text: str, config: SttConfig) -> str:
        if not config.post_polish or not self.llm or not text.strip():
            return text
        settings = self.config.value
        if not settings.routes.get("light"):
            return text
        try:
            async with asyncio.timeout(12):
                reply = await self.llm.complete(
                    "light",
                    t("stt.polishPrompt"),
                    [{"role": "user", "content": canonical({"transcript": text[:32000]})}],
                    [],
                    settings=settings,
                    tool_free=True,
                )
            polished = reply.text.strip()
            if not reply.calls and 0 < len(polished) <= min(32000, max(64, len(text) * 2)):
                return polished
        except (PublicError, TimeoutError):
            pass
        return text

    async def channel_audio(self, download: Callable[[int], Awaitable[bytes]]) -> str:
        config = self.config.value.stt
        if not config.transcribe_im_voice or not self.candidates(config, batch=True):
            return ""
        from httpx import HTTPError

        try:
            async with asyncio.timeout(25):
                data = await download(config.max_audio_mb * 1024**2)
            audio = await asyncio.to_thread(Audio.upload, data)
            result = await self.transcribe(audio)
            return t("stt.channelTranscript", text=result.text) if result.text else ""
        except (PublicError, TimeoutError, OSError, HTTPError, ValueError):
            return ""

    async def transcribe(self, audio: Audio, language: str = "") -> TranscriptResult:
        config = self.config.value.stt
        if (
            not 0 < audio.duration <= config.max_duration_seconds
            or len(audio.data) > config.max_audio_mb * 1024**2
        ):
            raise PublicError("stt.audioLimit")
        if not (providers := self.candidates(config, batch=True)):
            raise PublicError("stt.unavailable")
        async with self.slot():
            result = await self.batch(audio, providers, language or config.language)
        return replace(result, text=await self.polish(result.text, config))

    async def native(self, session, provider, recording, emit):
        final: dict[str, str] = {}
        sent_stop = asyncio.Event()

        async def receive():
            async for event in session.events():
                if event.kind == "final":
                    final[event.segment_id] = event.text
                await emit({"type": event.kind, "text": event.text, "segment_id": event.segment_id})
            if not sent_stop.is_set():
                raise ValueError("STT upstream closed before stop")

        async def send():
            async for frame in recording.frames():
                async with asyncio.timeout(provider.timeout):
                    await session.send_audio(frame)
            sent_stop.set()
            async with asyncio.timeout(provider.timeout):
                await session.finish()
                await reader

        reader = asyncio.create_task(receive())
        writer = asyncio.create_task(send())
        try:
            done, _ = await asyncio.wait((reader, writer), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            await writer
            return " ".join(part.strip() for part in final.values() if part.strip())
        finally:
            for task in (reader, writer):
                task.cancel()
            await asyncio.gather(reader, writer, return_exceptions=True)

    async def stream(self, config, recording, emit: Emit, language: str = "", *, provider=None):
        test = provider is not None
        providers = [provider] if test else self.candidates(config)
        if not providers:
            raise PublicError("stt.unavailable")
        hint = language or config.language
        async with self.slot():
            for index, candidate in enumerate(providers):
                if not test and not self.available(candidate):
                    continue
                mode = "streaming" if candidate.protocol in drivers.STREAMING else "batch"

                async def ready():
                    await emit(
                        {
                            "type": "ready",
                            "provider": candidate.id,
                            "mode": mode,
                            "max_duration_seconds": config.max_duration_seconds,
                            "max_audio_mb": config.max_audio_mb,
                        }
                    )

                if mode == "batch":
                    await ready()
                    await recording.stopped.wait()
                    if not recording.audio:
                        return TranscriptResult("", candidate.id, candidate.protocol, mode, 0, hint)
                    batch = [item for item in providers[index:] if item.protocol in drivers.BATCH]
                    if not test:
                        batch = list(
                            {
                                item.id: item
                                for item in (*batch, *self.candidates(config, batch=True))
                            }.values()
                        )
                    return await self.batch(
                        Audio.pcm(bytes(recording.audio)), batch, hint, test=test
                    )

                started = False
                try:
                    async with drivers.open_stream(
                        candidate, await self.key(candidate), candidate.language or hint
                    ) as session:
                        started = True
                        await ready()
                        text = await self.native(session, candidate, recording, emit)
                except drivers.UPSTREAM_ERRORS:
                    if not test:
                        await self.failed(candidate, mode, recording.duration)
                    if not started:
                        continue
                    batch = (
                        {
                            item.id: item
                            for item in (
                                *self.candidates(config, batch=True),
                                *providers[index + 1 :],
                            )
                            if item.protocol in drivers.BATCH
                        }
                        if not test
                        else {}
                    )
                    if not batch:
                        raise PublicError("stt.allFailed") from None
                    await emit({"type": "reset"})
                    await recording.stopped.wait()
                    if not recording.audio:
                        return TranscriptResult("", candidate.id, candidate.protocol, mode, 0, hint)
                    return await self.batch(Audio.pcm(bytes(recording.audio)), batch.values(), hint)
                if not test:
                    self.failures.pop(self.fingerprint(candidate), None)
                    await self.record(candidate, mode, recording.duration, "ok")
                return TranscriptResult(
                    text,
                    candidate.id,
                    candidate.protocol,
                    mode,
                    recording.duration,
                    candidate.language or hint,
                )
        raise PublicError("stt.allFailed")

    async def test(self, provider: SttProviderConfig):
        async def discard(_event):
            pass

        if provider.protocol not in drivers.STREAMING:
            async with self.slot():
                return await self.batch(
                    Audio.pcm(bytes(BYTES_PER_SECOND)), [provider], provider.language, test=True
                )
        config = self.config.value.stt
        recording = Recording(config)
        for _ in range(10):
            recording.feed(bytes(FRAME_BYTES))
        recording.stop()
        return await self.stream(config, recording, discard, provider=provider)
