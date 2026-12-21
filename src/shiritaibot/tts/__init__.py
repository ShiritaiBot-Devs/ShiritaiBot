import asyncio
from contextlib import asynccontextmanager

import httpx

from shiritaibot.config import TtsProviderConfig
from shiritaibot.core import PublicError
from shiritaibot.stt.drivers import endpoint

MAX_AUDIO_BYTES = 8 * 1024 * 1024


class TtsManager:
    def __init__(self, config, vault):
        self.config = config
        self.vault = vault
        self.active = 0

    def candidates(self):
        cfg = self.config.value.tts
        if not cfg.enabled:
            return []
        providers = {provider.id: provider for provider in cfg.providers if provider.enabled}
        return [providers[id_] for id_ in dict.fromkeys(cfg.route) if id_ in providers]

    def status(self):
        return {"ready": bool(self.candidates()), "auto_play": self.config.value.tts.auto_play}

    @asynccontextmanager
    async def slot(self):
        if self.active >= 4:
            raise PublicError("tts.busy")
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1

    async def request(self, provider: TtsProviderConfig, text: str) -> tuple[bytes, str]:
        key = provider.api_key
        if key.startswith(("env:", "secret:")):
            key = await self.vault.resolve(key)
            if not key:
                raise PublicError("tts.missingKey")
        deepseek = provider.protocol == "deepseek_tts"
        url = endpoint(provider.base_url, "/tools/tts" if deepseek else "/audio/speech")
        body = (
            {"text": text, "voice_id": provider.voice, "format": "wav"}
            if deepseek
            else {
                "input": text,
                "model": provider.model,
                "voice": provider.voice,
                "response_format": "mp3",
                "speed": provider.speed,
            }
        )
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        async with (
            asyncio.timeout(provider.timeout),
            httpx.AsyncClient(
                proxy=provider.proxy or None,
                timeout=provider.timeout,
                trust_env=False,
            ) as client,
            client.stream("POST", url, headers=headers, json=body) as response,
        ):
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > MAX_AUDIO_BYTES:
                    raise PublicError("tts.audioLimit")
                data.extend(chunk)
        if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
            return bytes(data), "audio/wav"
        if data.startswith(b"ID3") or (
            len(data) >= 2 and data[0] == 255 and data[1] & 0xE0 == 0xE0
        ):
            return bytes(data), "audio/mpeg"
        raise PublicError("tts.invalidAudio")

    async def speak(self, text: str, draft: TtsProviderConfig | None = None) -> tuple[bytes, str]:
        providers = [draft] if draft else self.candidates()
        if not providers:
            raise PublicError("tts.unavailable")
        if not text.strip():
            raise PublicError("tts.empty")
        async with self.slot():
            for provider in providers:
                try:
                    return await self.request(provider, text.strip())
                except (httpx.HTTPError, PublicError, OSError, ValueError):
                    continue
            raise PublicError("tts.allFailed")
