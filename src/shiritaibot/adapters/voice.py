import base64
from collections.abc import Awaitable, Callable

import httpx

from shiritaibot.adapters.onebot11 import OneBot, qq_download_url
from shiritaibot.core import PublicError

VoiceTranscriber = Callable[[Callable[[int], Awaitable[bytes]]], Awaitable[str]]


async def download_qq_audio(url: str, limit: int) -> bytes:
    if not qq_download_url(url):
        return b""
    async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            result = bytearray()
            async for chunk in response.aiter_bytes():
                if len(result) + len(chunk) > limit:
                    raise PublicError("stt.audioLimit")
                result.extend(chunk)
    return bytes(result)


async def onebot_audio(bot: OneBot, data: dict, limit: int) -> bytes:
    file = data.get("file_id") or data.get("file")
    if (
        isinstance(file, str)
        and 0 < len(file) <= 512
        and "://" not in file
        and "/" not in file
        and "\\" not in file
    ):
        try:
            converted = await bot.get_record(file, limit)
        except PublicError:
            converted = {}
        raw = converted.get("base64")
        if isinstance(raw, str):
            raw = raw.removeprefix("base64://")
            if len(raw) > 4 * ((limit + 2) // 3):
                raise PublicError("stt.audioLimit")
            return base64.b64decode(raw, validate=True)
        if isinstance(url := converted.get("url"), str) and qq_download_url(url):
            return await download_qq_audio(url, limit)
    url = data.get("url") or file
    return await download_qq_audio(url, limit) if isinstance(url, str) else b""
