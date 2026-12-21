import io
import wave
from dataclasses import dataclass

import numpy as np

from shiritaibot.core import PublicError

SAMPLE_RATE = 16_000
BYTES_PER_SECOND = SAMPLE_RATE * 2
FRAME_BYTES = BYTES_PER_SECOND // 10


@dataclass(frozen=True)
class Audio:
    data: bytes
    mime: str
    extension: str
    duration: float

    @classmethod
    def pcm(cls, data: bytes) -> "Audio":
        output = io.BytesIO()
        with wave.open(output, "wb") as writer:
            writer.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
            writer.writeframes(data)
        return cls(output.getvalue(), "audio/wav", "wav", len(data) / BYTES_PER_SECOND)

    @classmethod
    def upload(cls, data: bytes) -> "Audio":
        if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
            try:
                reader = wave.open(io.BytesIO(data))
                with reader:
                    frames = reader.getnframes()
                    width = reader.getsampwidth()
                    if len(reader.readframes(frames)) != frames * width * reader.getnchannels():
                        raise ValueError
                    return cls(data, "audio/wav", "wav", frames / reader.getframerate())
            except (EOFError, wave.Error, ValueError, ZeroDivisionError):
                raise PublicError("stt.invalidAudio") from None

        from mutagen import File, MutagenError

        if data.startswith(b"OggS"):
            mime, extension = "audio/ogg", "ogg"
        elif data[4:8] == b"ftyp":
            mime, extension = "audio/mp4", "m4a"
        elif data.startswith(b"ID3") or data[:1] == b"\xff":
            mime, extension = "audio/mpeg", "mp3"
        elif data.startswith(b"\x1a\x45\xdf\xa3"):
            return cls(data, "audio/webm", "webm", webm_duration(data))
        else:
            raise PublicError("stt.invalidAudio")
        try:
            parsed = File(io.BytesIO(data))
            if parsed is not None and parsed.info.length > 0:  # type: ignore[attr-defined]
                return cls(data, mime, extension, float(parsed.info.length))  # type: ignore[attr-defined]
        except (MutagenError, ValueError, EOFError):
            pass
        raise PublicError("stt.invalidAudio")


def webm_duration(data: bytes) -> float:
    """Read WebM segment timing, including browser recordings without a Duration element."""

    def vint(offset: int, limit: int, *, identifier: bool = False) -> tuple[int, int, bool]:
        if offset >= limit or not data[offset]:
            raise ValueError
        width = 9 - data[offset].bit_length()
        end = offset + width
        if end > limit:
            raise ValueError
        value = int.from_bytes(data[offset:end], "big")
        if identifier:
            return value, end, False
        value ^= 1 << (7 * width)
        return value, end, value == (1 << (7 * width)) - 1

    # Unknown-size clusters end at the next segment-level element.
    segment_elements = {0x1F43B675, 0x1549A966, 0x1654AE6B, 0x1C53BB6B, 0x1254C367}

    def elements(start: int, limit: int):
        while start < limit:
            kind, start, _ = vint(start, limit, identifier=True)
            size, start, unknown = vint(start, limit)
            end = limit if unknown else start + size
            if end > limit:
                raise ValueError
            yield kind, start, end, unknown
            start = end

    import math
    import struct

    scale, declared, latest = 1_000_000, 0.0, -1

    def block(start, end, timestamp):
        _, offset, _ = vint(start, end)
        if offset + 3 > end:
            raise ValueError
        return timestamp + int.from_bytes(data[offset : offset + 2], "big", signed=True)

    try:
        segment = next((item for item in elements(0, len(data)) if item[0] == 0x18538067), None)
        if segment is None:
            raise ValueError
        _, offset, end, _ = segment
        while offset < end:
            kind, start, stop, unknown = next(elements(offset, end))
            offset = stop
            if kind == 0x1549A966:
                for key, low, high, _ in elements(start, stop):
                    if key == 0x2AD7B1 and high - low <= 8:
                        scale = int.from_bytes(data[low:high], "big")
                    elif key == 0x4489 and high - low in (4, 8):
                        declared = struct.unpack(">f" if high - low == 4 else ">d", data[low:high])[
                            0
                        ]
            elif kind == 0x1F43B675:
                timestamp = 0
                child = start
                while child < stop:
                    key, low, high, child_unknown = next(elements(child, stop))
                    if unknown and key in segment_elements:
                        offset = child
                        break
                    if child_unknown:
                        raise ValueError
                    child = high
                    if key == 0xE7 and high - low <= 8:
                        timestamp = int.from_bytes(data[low:high], "big")
                    elif key == 0xA3:
                        latest = max(latest, block(low, high, timestamp))
                    elif key == 0xA0:
                        for inner, first, last, _ in elements(low, high):
                            if inner == 0xA1:
                                latest = max(latest, block(first, last, timestamp))
        duration = max(declared, latest + 1) * scale / 1e9
        if latest < 0 or not math.isfinite(duration) or duration <= 0:
            raise ValueError
        return duration
    except (ValueError, OverflowError):
        raise PublicError("stt.invalidAudio") from None


def resample(pcm: bytes, rate: int) -> bytes:
    if rate == SAMPLE_RATE:
        return pcm
    samples = np.frombuffer(pcm, dtype="<i2")
    indexes = np.arange(round(len(samples) * rate / SAMPLE_RATE)) * SAMPLE_RATE / rate
    return np.interp(indexes, np.arange(len(samples)), samples).astype("<i2").tobytes()
