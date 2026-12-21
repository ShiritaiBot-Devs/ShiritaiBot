import asyncio
import base64
import io
import json
import uuid
import wave
from contextlib import asynccontextmanager
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import WebSocketException

from shiritaibot.config import SttProviderConfig
from shiritaibot.core import PublicError
from shiritaibot.stt.audio import BYTES_PER_SECOND, Audio, resample
from shiritaibot.stt.base import TranscriptEvent
from shiritaibot.stt.drivers.realtime import (
    Deepgram,
    SherpaOnnx,
    Volcengine,
    volc_frame,
    volc_response,
)

BATCH = {"openai_audio", "deepseek_asr", "deepgram_ws"}
STREAMING = {"dashscope_ws", "openai_realtime", "deepgram_ws", "volcengine_ws", "sherpa_onnx_ws"}
UPSTREAM_ERRORS = (
    PublicError,
    httpx.HTTPError,
    WebSocketException,
    OSError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    TimeoutError,
    EOFError,
)


def endpoint(base: str, suffix: str = "", *, websocket: bool = False, query=None) -> str:
    url = urlsplit(base.strip().rstrip("/"))
    _ = url.port
    if (
        url.scheme not in {"http", "https", "ws", "wss"}
        or not url.hostname
        or url.username is not None
        or url.fragment
    ):
        raise ValueError("invalid STT endpoint")
    scheme = url.scheme
    if websocket:
        scheme = {"http": "ws", "https": "wss"}.get(scheme, scheme)
    elif scheme not in {"http", "https"}:
        raise ValueError("invalid STT HTTP endpoint")
    return urlunsplit(
        (
            scheme,
            url.netloc,
            url.path + suffix,
            urlencode({**dict(parse_qsl(url.query)), **(query or {})}),
            "",
        )
    )


def accepts(provider: SttProviderConfig, audio: Audio) -> bool:
    if provider.protocol != "deepseek_asr":
        return provider.protocol in BATCH and not (
            provider.protocol == "deepgram_ws" and provider.model.startswith("flux")
        )
    if len(audio.data) > 8 * 1024**2 or audio.duration > 120:
        return False
    if audio.mime == "audio/ogg":
        return audio.data[28:36] == b"OpusHead"
    if audio.mime != "audio/wav":
        return False
    with wave.open(io.BytesIO(audio.data)) as wav:
        return (
            wav.getsampwidth() == 2
            and wav.getnchannels() in (1, 2)
            and wav.getframerate() in (8000, 16000, 22050, 24000, 32000, 44100, 48000)
        )


async def transcribe(provider: SttProviderConfig, key: str, audio: Audio, language: str):
    if provider.protocol == "deepgram_ws":
        return await deepgram_batch(provider, key, audio, language)
    deepseek = provider.protocol == "deepseek_asr"
    url = endpoint(provider.base_url, "/tools/asr" if deepseek else "/audio/transcriptions")
    fields = (
        {}
        if deepseek
        else {
            "model": provider.model,
            "response_format": "json",
            **({"language": language} if language else {}),
            **({"prompt": provider.prompt} if provider.prompt else {}),
        }
    )
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with (
        asyncio.timeout(provider.timeout),
        httpx.AsyncClient(
            proxy=provider.proxy or None, timeout=provider.timeout, trust_env=False
        ) as client,
    ):
        response = await client.post(
            url,
            headers=headers,
            data=fields,
            files={"file": ("recording." + audio.extension, audio.data, audio.mime)},
        )
        response.raise_for_status()
        result = response.json()
    text = result["text"]
    if not isinstance(text, str):
        raise ValueError("invalid STT response")
    duration = result.get("duration_ms")
    return (
        text.strip(),
        duration / 1000 if isinstance(duration, (int, float)) and duration > 0 else audio.duration,
        result.get("language") or language,
    )


def deepgram_endpoint(base_url, *, flux=False, websocket=False, query=None):
    base = urlsplit(base_url)
    path = base.path.rstrip("/")
    path = path.removesuffix("/listen")
    if path.endswith(("/v1", "/v2")):
        path = path[:-3]
    scheme = (
        base.scheme if websocket else {"ws": "http", "wss": "https"}.get(base.scheme, base.scheme)
    )
    base_url = urlunsplit((scheme, base.netloc, path, base.query, base.fragment))
    return endpoint(
        base_url, "/v2/listen" if flux else "/v1/listen", websocket=websocket, query=query
    )


async def deepgram_batch(provider, key, audio, language):
    query = {"model": provider.model}
    if language:
        query["language"] = language
    else:
        query["detect_language"] = "true"
    async with (
        asyncio.timeout(provider.timeout),
        httpx.AsyncClient(
            proxy=provider.proxy or None, timeout=provider.timeout, trust_env=False
        ) as client,
    ):
        response = await client.post(
            deepgram_endpoint(provider.base_url, query=query),
            headers={"Authorization": f"Token {key}", "Content-Type": audio.mime},
            content=audio.data,
        )
        response.raise_for_status()
        result = response.json()
    channel = result["results"]["channels"][0]
    alternatives = channel["alternatives"]
    return (
        alternatives[0]["transcript"] if alternatives else "",
        result.get("metadata", {}).get("duration") or audio.duration,
        channel.get("detected_language") or language,
    )


@asynccontextmanager
async def open_extended(provider, key, language):
    scheme_headers = {"Authorization": f"Bearer {key}"} if key else {}
    if provider.protocol == "deepgram_ws":
        flux = provider.model.startswith("flux")
        query = {"model": provider.model, "encoding": "linear16", "sample_rate": "16000"}
        if flux:
            if threshold := provider.extra.get("eot_threshold"):
                query["eot_threshold"] = str(threshold)
        else:
            query.update(
                {
                    "language": language or "multi",
                    "interim_results": "true",
                    "endpointing": str(provider.extra.get("endpointing", 300)),
                    "punctuate": "true",
                }
            )
        url = deepgram_endpoint(provider.base_url, flux=flux, websocket=True, query=query)
        headers = {"Authorization": f"Token {key}"}
    elif provider.protocol == "volcengine_ws":
        url = endpoint(provider.base_url, websocket=True)
        headers = {
            "X-Api-Key": key,
            "X-Api-Resource-Id": str(
                provider.extra.get("resource_id", "volc.seedasr.sauc.duration")
            ),
            "X-Api-Connect-Id": uuid.uuid4().hex,
        }
    else:
        url = endpoint(provider.base_url, websocket=True)
        headers = scheme_headers
    socket = await connect_upstream(provider, url, headers)
    try:
        if provider.protocol == "deepgram_ws":
            yield Deepgram(socket)
        elif provider.protocol == "volcengine_ws":
            config = {
                "user": {"uid": provider.id},
                "audio": {"format": "pcm", "codec": "raw", "rate": 16000, "bits": 16, "channel": 1},
                "request": {
                    "model_name": provider.model or "bigmodel",
                    "enable_itn": True,
                    "enable_punc": True,
                },
            }
            async with asyncio.timeout(min(8, provider.timeout)):
                await socket.send(volc_frame(1, json.dumps(config).encode(), json_payload=True))
                volc_response(await socket.recv())
            yield Volcengine(socket)
        else:
            yield SherpaOnnx(socket)
    finally:
        await socket.close()


async def send_json(socket: ClientConnection, value: dict) -> None:
    await socket.send(json.dumps(value))


async def connect_upstream(provider, url, headers):
    return await connect(
        url,
        additional_headers=headers,
        proxy=provider.proxy or None,
        open_timeout=min(8, provider.timeout),
        close_timeout=1,
        max_size=256 * 1024,
    )


class DashScope:
    def __init__(self, socket, task_id):
        self.socket, self.task_id = socket, task_id

    async def command(self, action, payload):
        await send_json(
            self.socket,
            {
                "header": {"action": action, "task_id": self.task_id, "streaming": "duplex"},
                "payload": payload,
            },
        )

    async def send_audio(self, pcm):
        await self.socket.send(pcm)

    async def finish(self):
        await self.command("finish-task", {"input": {}})

    async def close(self):
        await self.socket.close()

    async def events(self):
        while True:
            event = json.loads(await self.socket.recv())
            kind = event["header"]["event"]
            if kind == "task-failed":
                raise ValueError("DashScope task failed")
            if kind == "task-finished":
                return
            if kind == "result-generated":
                sentence = event["payload"]["output"]["sentence"]
                if sentence.get("heartbeat"):
                    continue
                yield TranscriptEvent(
                    "final" if sentence.get("sentence_end") else "partial",
                    sentence.get("text", ""),
                    str(sentence.get("begin_time", 0)),
                )


class OpenAIRealtime:
    def __init__(self, socket):
        self.socket = socket
        self.audio_bytes = 0

    async def send_audio(self, pcm):
        self.audio_bytes += len(pcm)
        await send_json(
            self.socket,
            {
                "type": "input_audio_buffer.append",
                "audio": base64.b64encode(resample(pcm, 24_000)).decode("ascii"),
            },
        )

    async def finish(self):
        missing = BYTES_PER_SECOND // 10 - self.audio_bytes
        if missing > 0:
            await self.send_audio(bytes(missing))
        await send_json(self.socket, {"type": "input_audio_buffer.commit"})

    async def close(self):
        await self.socket.close()

    async def events(self):
        delta = ""
        while True:
            event = json.loads(await self.socket.recv())
            kind = event.get("type", "")
            if kind in {"error", "conversation.item.input_audio_transcription.failed"}:
                raise ValueError("OpenAI transcription failed")
            if kind == "conversation.item.input_audio_transcription.delta":
                delta += event["delta"]
                yield TranscriptEvent("partial", delta, event["item_id"])
            if kind == "conversation.item.input_audio_transcription.completed":
                yield TranscriptEvent("final", event["transcript"], event["item_id"])
                return


@asynccontextmanager
async def open_stream(provider: SttProviderConfig, key: str, language: str):
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if provider.protocol in {"deepgram_ws", "volcengine_ws", "sherpa_onnx_ws"}:
        async with open_extended(provider, key, language) as session:
            yield session
        return
    dashscope = provider.protocol == "dashscope_ws"
    if dashscope:
        url = endpoint(provider.base_url, websocket=True)
        if workspace := provider.extra.get("workspace_id"):
            headers["X-DashScope-WorkSpace"] = str(workspace)
    else:
        base = urlsplit(provider.base_url)
        suffix = "" if base.path.rstrip("/").endswith("/realtime") else "/realtime"
        url = endpoint(provider.base_url, suffix, websocket=True, query={"intent": "transcription"})
    async with asyncio.timeout(min(8, provider.timeout)):
        socket = await connect_upstream(provider, url, headers)
    try:
        async with asyncio.timeout(min(8, provider.timeout)):
            if dashscope:
                session = DashScope(socket, uuid.uuid4().hex)
                parameters = {"format": "pcm", "sample_rate": 16000}
                if language:
                    parameters["language_hints"] = [language]
                if vocabulary_id := provider.extra.get("vocabulary_id"):
                    parameters["vocabulary_id"] = vocabulary_id
                await session.command(
                    "run-task",
                    {
                        "task_group": "audio",
                        "task": "asr",
                        "function": "recognition",
                        "model": provider.model,
                        "parameters": parameters,
                        "input": {},
                    },
                )
                if json.loads(await socket.recv())["header"]["event"] != "task-started":
                    raise ValueError("DashScope rejected task")
            else:
                session = OpenAIRealtime(socket)
                transcription: dict[str, str | list[str]] = {"model": provider.model}
                if language:
                    transcription.update(
                        {"languages": [language]}
                        if provider.model == "gpt-live-transcribe"
                        else {"language": language}
                    )
                if provider.prompt:
                    transcription["prompt"] = provider.prompt
                await send_json(
                    socket,
                    {
                        "type": "session.update",
                        "session": {
                            "type": "transcription",
                            "audio": {
                                "input": {
                                    "format": {"type": "audio/pcm", "rate": 24000},
                                    "transcription": transcription,
                                    "turn_detection": None,
                                }
                            },
                        },
                    },
                )
                while True:
                    kind = json.loads(await socket.recv())["type"]
                    if kind == "session.updated":
                        break
                    if kind == "error":
                        raise ValueError("OpenAI rejected session")
        yield session
    finally:
        await socket.close()
