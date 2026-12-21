import asyncio
import hmac
import json
from dataclasses import asdict
from typing import Literal

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from pydantic import Field
from python_multipart import MultipartParser
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import parse_options_header

from shiritaibot.config import SttProviderConfig
from shiritaibot.core import Model, PublicError
from shiritaibot.i18n import use_locale
from shiritaibot.stt import Recording
from shiritaibot.stt.audio import Audio


class StreamStart(Model):
    type: Literal["start"]
    sample_rate: Literal[16000] = 16000
    channels: Literal[1] = 1
    format: Literal["pcm_s16le"] = "pcm_s16le"
    language: str = Field(default="", max_length=64)
    locale: Literal["en", "zh-CN"] | None = None
    source: Literal["webui", "pet"] = "webui"


def result_payload(result):
    result = asdict(result)
    result["provider"] = result.pop("provider_id")
    return result


async def read_upload(request: Request, limit: int) -> bytes:
    # Parse directly from ASGI chunks so multipart uploads cannot spool to disk.
    mime, params = parse_options_header(request.headers.get("content-type", ""))
    boundary = params.get(b"boundary", b"")
    if mime != b"multipart/form-data" or not 0 < len(boundary) <= 70:
        raise PublicError("stt.invalidAudio")

    audio = bytearray()
    header, value = bytearray(), bytearray()
    disposition = b""
    parts = 0
    complete = False

    def part_begin():
        nonlocal parts
        parts += 1
        if parts != 1:
            raise PublicError("stt.invalidAudio")

    def header_end():
        nonlocal disposition
        if header.lower() == b"content-disposition":
            disposition = bytes(value)
        header.clear()
        value.clear()

    def headers_finished():
        kind, options = parse_options_header(disposition)
        if kind != b"form-data" or options.get(b"name") != b"file":
            raise PublicError("stt.invalidAudio")

    def part_data(data, start, end):
        if len(audio) + end - start > limit:
            raise PublicError("stt.audioLimit")
        audio.extend(data[start:end])

    def finish():
        nonlocal complete
        complete = True

    parser = MultipartParser(
        boundary,
        {
            "on_part_begin": part_begin,
            "on_header_field": lambda data, start, end: header.extend(data[start:end]),
            "on_header_value": lambda data, start, end: value.extend(data[start:end]),
            "on_header_end": header_end,
            "on_headers_finished": headers_finished,
            "on_part_data": part_data,
            "on_end": finish,
        },
    )
    size = 0
    try:
        async with asyncio.timeout(60):
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit + 8192:
                    raise PublicError("stt.audioLimit")
                parser.write(chunk)
                if not audio and size > 8192 and not complete:
                    raise PublicError("stt.invalidAudio")
            parser.finalize()
    except (MultipartParseError, TimeoutError, ValueError):
        raise PublicError("stt.invalidAudio") from None
    if not complete or not audio:
        raise PublicError("stt.invalidAudio")
    return bytes(audio)


def register_stt_routes(api: FastAPI, runtime, protected):
    @api.get("/api/stt/status", dependencies=protected)
    async def status():
        return runtime.stt.status()

    @api.post("/api/stt/transcribe", dependencies=protected)
    async def transcribe(request: Request):
        limit = runtime.config.value.stt.max_audio_mb * 1024**2
        data = await read_upload(request, limit)
        audio = await asyncio.to_thread(Audio.upload, data)
        return result_payload(await runtime.stt.transcribe(audio))

    @api.post("/api/stt/test", dependencies=protected)
    async def test(provider: SttProviderConfig):
        return result_payload(await runtime.stt.test(provider))

    @api.websocket("/api/stt/stream")
    async def stream(ws: WebSocket):
        await ws.accept()
        locale = runtime.config.value.locale
        try:
            async with asyncio.timeout(5):
                supplied = await ws.receive()
                token = supplied.get("text") or ""
                if not hmac.compare_digest(token.encode(), api.state.token.encode()):
                    await ws.close(4401)
                    return
                frame = await ws.receive_text()
                if len(frame) > 2048:
                    raise ValueError
                start = StreamStart.model_validate_json(frame)
                locale = start.locale or locale
            cfg = runtime.config.value.stt
            recording = Recording(cfg)

            async def read_audio():
                deadline = asyncio.get_running_loop().time() + cfg.max_duration_seconds + 12
                while True:
                    try:
                        if recording.stopped.is_set():
                            message = await ws.receive()
                        else:
                            async with asyncio.timeout_at(deadline):
                                message = await ws.receive()
                    except TimeoutError:
                        recording.stop()
                        continue
                    if message["type"] == "websocket.disconnect":
                        return
                    if (pcm := message.get("bytes")) is not None:
                        recording.feed(pcm)
                        continue
                    control = message.get("text") or ""
                    if len(control) > 128:
                        raise ValueError
                    kind = json.loads(control)["type"]
                    if kind == "stop":
                        recording.stop()
                    elif kind == "cancel":
                        return
                    else:
                        raise ValueError

            async def recognize():
                result = await runtime.stt.stream(cfg, recording, ws.send_json, start.language)
                if result.mode == "batch" and result.text:
                    await ws.send_json(
                        {"type": "final", "text": result.text, "segment_id": "batch"}
                    )
                payload = result_payload(result)
                payload["text"] = await runtime.stt.polish(result.text, cfg)
                await ws.send_json({"type": "done", **payload})

            with use_locale(locale):
                tasks = [asyncio.create_task(read_audio()), asyncio.create_task(recognize())]
                try:
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        except (WebSocketDisconnect, OSError):
            return
        except (ValueError, KeyError, TypeError, TimeoutError):
            with use_locale(locale):
                error = PublicError("stt.invalidAudio")
                try:
                    await ws.send_json(
                        {"type": "error", "code": "stt.invalidAudio", "message": str(error)}
                    )
                except (WebSocketDisconnect, OSError):
                    return
        except PublicError as error:
            with use_locale(locale):
                try:
                    await ws.send_json(
                        {"type": "error", "code": error.args[0], "message": str(error)}
                    )
                except (WebSocketDisconnect, OSError):
                    return
        finally:
            from starlette.websockets import WebSocketState

            if (
                ws.application_state == WebSocketState.CONNECTED
                and ws.client_state == WebSocketState.CONNECTED
            ):
                try:
                    await ws.close()
                except (WebSocketDisconnect, OSError):
                    pass
