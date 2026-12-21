from fastapi import FastAPI
from fastapi.responses import Response
from pydantic import Field

from shiritaibot.config import TtsProviderConfig
from shiritaibot.core import Model


class SpeechInput(Model):
    text: str = Field(min_length=1, max_length=1000)


class SpeechTestInput(SpeechInput):
    provider: TtsProviderConfig


def register_tts_routes(api: FastAPI, runtime, protected):
    @api.get("/api/tts/status", dependencies=protected)
    async def status():
        return runtime.tts.status()

    @api.post("/api/tts/speak", dependencies=protected)
    async def speak(body: SpeechInput):
        data, mime = await runtime.tts.speak(body.text)
        return Response(data, media_type=mime)

    @api.post("/api/tts/test", dependencies=protected)
    async def test(body: SpeechTestInput):
        data, mime = await runtime.tts.speak(body.text, draft=body.provider)
        return Response(data, media_type=mime)
