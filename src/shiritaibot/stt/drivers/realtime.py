import gzip
import io
import json
import struct

import numpy as np
from websockets.exceptions import ConnectionClosedOK

from shiritaibot.stt.base import TranscriptEvent


class Deepgram:
    def __init__(self, socket):
        self.socket = socket
        self.finished = False

    async def send_audio(self, pcm):
        await self.socket.send(pcm)

    async def finish(self):
        self.finished = True
        await self.socket.send('{"type":"CloseStream"}')

    async def events(self):
        try:
            while True:
                event = json.loads(await self.socket.recv())
                kind = event.get("type")
                if kind == "Error":
                    raise ValueError("Deepgram transcription failed")
                if kind == "Metadata" and self.finished:
                    return
                if kind == "Results":
                    alternatives = event["channel"]["alternatives"]
                    if alternatives and (text := alternatives[0].get("transcript")):
                        yield TranscriptEvent(
                            "final" if event.get("is_final") else "partial",
                            text,
                            str(event.get("start", 0)),
                        )
                if kind == "TurnInfo" and event.get("event") in {
                    "Update",
                    "EndOfTurn",
                    "EagerEndOfTurn",
                    "TurnResumed",
                }:
                    yield TranscriptEvent(
                        "final" if event["event"] == "EndOfTurn" else "partial",
                        event.get("transcript", ""),
                        str(event["turn_index"]),
                    )
        except ConnectionClosedOK:
            if not self.finished:
                raise


class SherpaOnnx:
    def __init__(self, socket):
        self.socket = socket
        self.finished = False

    async def send_audio(self, pcm):
        samples = np.frombuffer(pcm, dtype="<i2").astype("<f4") / 32768
        await self.socket.send(samples.tobytes())

    async def finish(self):
        self.finished = True
        await self.socket.send("Done")

    async def events(self):
        segment = ""
        text = ""
        try:
            while True:
                raw = await self.socket.recv()
                if raw == "Done" and self.finished:
                    break
                event = json.loads(raw)
                next_segment = str(event["segment"])
                if segment and next_segment != segment:
                    yield TranscriptEvent("final", text, segment)
                segment, text = next_segment, event["text"]
                yield TranscriptEvent("partial", text, segment)
        except ConnectionClosedOK:
            if not self.finished:
                raise
        if segment:
            yield TranscriptEvent("final", text, segment)


def volc_frame(kind: int, data: bytes, *, json_payload=False, last=False) -> bytes:
    # Four-byte v1 header, optional sequence is omitted for client audio frames.
    payload = gzip.compress(data)
    return (
        bytes((0x11, kind << 4 | (2 if last else 0), 0x11 if json_payload else 0x01, 0))
        + struct.pack(">I", len(payload))
        + payload
    )


def volc_response(frame):
    if not isinstance(frame, bytes) or len(frame) < 8 or frame[0] >> 4 != 1:
        raise ValueError("invalid Volcengine frame")
    offset = (frame[0] & 15) * 4
    kind, flags = frame[1] >> 4, frame[1] & 15
    if kind == 15:
        raise ValueError("Volcengine transcription failed")
    if offset < 4 or kind != 9:
        raise ValueError("invalid Volcengine response")
    if flags & 1:
        offset += 4
    if offset + 4 > len(frame):
        raise ValueError("invalid Volcengine frame size")
    size = int.from_bytes(frame[offset : offset + 4], "big")
    data = frame[offset + 4 :]
    if size != len(data):
        raise ValueError("invalid Volcengine payload size")
    if (frame[2] & 15) == 1:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as compressed:
            data = compressed.read(256 * 1024 + 1)
    if len(data) > 256 * 1024 or frame[2] >> 4 != 1:
        raise ValueError("invalid Volcengine payload")
    result = json.loads(data) if data else {}
    if result.get("code", 0) not in (0, 20000000):
        raise ValueError("Volcengine transcription failed")
    return bool(flags & 2), result


class Volcengine:
    def __init__(self, socket):
        self.socket = socket
        self.pending = b""

    async def send_audio(self, pcm):
        # Keep one chunk so the actual last audio packet can carry the end flag.
        if self.pending:
            await self.socket.send(volc_frame(2, self.pending))
        self.pending = pcm

    async def finish(self):
        await self.socket.send(volc_frame(2, self.pending, last=True))
        self.pending = b""

    async def events(self):
        while True:
            last, payload = volc_response(await self.socket.recv())
            result = payload.get("result") or {}
            text = result.get("text", "")
            if text or last:
                yield TranscriptEvent("final" if last else "partial", text, "volcengine")
            if last:
                return
