"""Extract candidate labels from a selected window without sending pixels to a model."""

from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import sys
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path

from PIL import Image, ImageOps

from .ocr import detect
from .options import ocr_label
from .plan import Halt
from .platforms import Window


async def pipe(data: bytes, seconds: float, *args, env: dict) -> bytes:
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return b""
    try:
        async with asyncio.timeout(seconds):
            output, _ = await proc.communicate(data)
            return output if proc.returncode == 0 else b""
    except TimeoutError:
        return b""
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()


class NativeReader:
    """Reuse one isolated interpreter for this stage only. Never reuse an observation."""

    def __init__(self, *, spatial=False):
        self.spatial = spatial
        self.background = False
        self.source = {"linux": "atspi", "win32": "uia", "darwin": "ax"}.get(sys.platform)
        self.proc: asyncio.subprocess.Process | None = None
        self.status = ""
        self.changed = asyncio.Event()
        self.notifications = self.folded = self.focus_epoch = 0
        self.pump: asyncio.Task | None = None
        self.reply: asyncio.Future[bytes] | None = None

    def notify(self):
        # No observations or input capabilities in this channel. A storm costs
        # one bit and the consumer always asks for the current window again.
        self.notifications += 1
        if self.changed.is_set():
            self.folded += 1
        self.changed.set()

    async def _listen(self, output: asyncio.StreamReader):
        try:
            while line := await output.readline():
                if line in {b"!\n", b"F\n"}:
                    if line == b"F\n":
                        self.focus_epoch += 1
                    self.notify()
                elif self.reply and not self.reply.done():
                    self.reply.set_result(line)
                else:
                    break  # An unsolicited response cannot satisfy the next read.
        except (OSError, ValueError):
            pass
        finally:
            if self.reply and not self.reply.done():
                self.reply.set_result(b"")
            self.changed.set()

    async def start(self):
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "DBUS_SESSION_BUS_ADDRESS",
                "AT_SPI_BUS_ADDRESS",
                "XDG_RUNTIME_DIR",
                "DISPLAY",
                "XAUTHORITY",
                "LANG",
                "LC_ALL",
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "TMPDIR",
                "USERPROFILE",
                "LOCALAPPDATA",
                "HOME",
            }
        }
        return await asyncio.create_subprocess_exec(
            "/usr/bin/python3" if self.source == "atspi" else sys.executable,
            "-I",
            "-B",
            str(Path(__file__).with_name("native.py")),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=8 * 1024 * 1024,
        )

    async def read(self, win: Window, point: tuple[int, int] | None = None) -> dict:
        # Expose only a categorical diagnostic. A missing window, a window
        # with no exported children and a hung reader need different remedies.
        self.status = "unavailable"
        if not self.source or not win.pid:
            return {}
        try:
            async with asyncio.timeout(2.5 if self.source == "atspi" else 5):
                if self.proc is None:
                    self.proc = await self.start()
                proc = self.proc
                if not proc.stdin or not proc.stdout:
                    return {}
                if self.pump is None:
                    self.pump = asyncio.create_task(self._listen(proc.stdout))
                window = asdict(win)
                if self.background and self.source == "atspi" and point is None:
                    window["background"] = True
                payload = json.dumps({"window": window, "point": point, "spatial": self.spatial})
                for attempt in range(3):
                    if self.pump.done():
                        raise OSError("worker stopped")
                    self.changed.clear()
                    started = asyncio.get_running_loop().time()
                    self.reply = asyncio.get_running_loop().create_future()
                    proc.stdin.write(payload.encode() + b"\n")
                    await proc.stdin.drain()
                    tree = json.loads(await self.reply)
                    self.reply = None
                    if tree.get("unavailable") == "changed_during_read":
                        if attempt == 2:
                            self.status = "changed_during_read"
                            raise Halt("stale")
                        # Only the failed observation is retried. The caller
                        # still compares identity and hit against its original.
                        await asyncio.sleep(0.025)
                        continue
                    if (tree and not tree.get("unavailable")) or self.source != "atspi" or attempt:
                        break
                    # A time-out in libatspi can look like an empty registry.
                    # Retry that read once, never an input. A missing bridge or
                    # a non-exporting app returns immediately.
                    if asyncio.get_running_loop().time() - started < 0.40:
                        break
                    await asyncio.sleep(0.05)
        except (OSError, TimeoutError, ValueError) as exc:
            self.status = "timeout" if isinstance(exc, TimeoutError) else "reader_error"
            await self.close()
            return {}
        except asyncio.CancelledError:
            # A late line from a cancelled read must never become the next reply.
            await self.close()
            raise
        if tree.get("private"):
            self.status = ""
            raise Halt("private")
        if tree.get("unavailable") == "app_not_registered":
            self.status = "app_not_registered"
            return {}
        if not tree:
            self.status = "window_not_matched"
        elif tree.get("controls"):
            self.status = "controls"
        else:
            self.status = "text_only" if tree.get("text") else "empty_tree"
        return {**tree, "reader": self.source} if tree else {}

    async def close(self):
        proc, self.proc = self.proc, None
        if proc and proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
        if self.pump:
            self.pump.cancel()
            await asyncio.gather(self.pump, return_exceptions=True)
            self.pump = None
        self.reply = None
        self.changed.clear()


def ocr_input(frame: Image.Image, scale: int) -> bytes:
    # Small, low-contrast UI labels often disappear in compressed screenshots.
    # Resample from the original thumbnail, keeping the model image separate.
    gray = frame.convert("L")
    if scale > 1:
        gray = gray.resize((gray.width * scale, gray.height * scale), Image.Resampling.LANCZOS)
    data = io.BytesIO()
    ImageOps.autocontrast(gray, cutoff=1).save(data, format="PNG", compress_level=1)
    return data.getvalue()


def bands(frame: Image.Image) -> list[tuple[int, int]]:
    """Partition dense screens only across horizontal whitespace."""
    import numpy as np

    w, h = frame.size
    count = min(6, os.cpu_count() or 1, max(1, h // 125), max(1, w * h // 125_000))
    if count < 2:
        return [(0, h)]
    gray = np.asarray(frame.convert("L"), dtype=np.int16)
    # A few continuous edges (pane borders) are not glyphs. Skip a cut
    # entirely if there is no clear gutter close to the ideal partition.
    edges = np.abs(np.diff(gray, axis=1)) > 26
    edges[:, edges.mean(axis=0) > 0.7] = False
    density = edges.sum(axis=1)
    quiet = np.where(np.convolve(density, np.ones(9), mode="same") <= 10)[0]
    cuts = [0]
    for k in range(1, count):
        y = h * k // count
        if quiet.size:
            best = int(quiet[np.abs(quiet - y).argmin()])
            if abs(y - best) < h // (count * 3) and best - cuts[-1] > 64:
                cuts.append(best)
    return list(zip(cuts, [*cuts[1:], h], strict=True))


def dense_text(frame: Image.Image) -> bool:
    """A page of small glyphs on a plain surface favors parallel line recognition."""
    import numpy as np

    gray = np.asarray(frame.convert("L"), dtype=np.int16)[::3]
    flat = np.bincount((gray // 8).ravel()).max() / gray.size
    return bool(flat > 0.30 and np.mean(np.abs(np.diff(gray, axis=1)) > 32) > 0.025)


async def read_text(
    frame: Image.Image, locale: str, *, sparse: bool = True, single_line: bool = False
) -> list[tuple[str, list[int]]]:
    """Recognize one frame, retaining coordinates and deterministic row order."""
    if single_line:
        return await recognize(frame, locale, mode="7", scale=3)
    backend = os.getenv("SHIRITAIBOT_CUA_OCR", "auto")
    if (
        sparse
        and frame.width * frame.height >= 250_000
        and (
            backend == "rapidocr"
            or (
                backend == "auto"
                and (
                    not shutil.which("tesseract") or not await asyncio.to_thread(dense_text, frame)
                )
            )
        )
    ):
        try:
            async with asyncio.timeout(6):
                if lines := await asyncio.to_thread(detect, frame):
                    return lines
        except TimeoutError:
            pass
    if not sparse or frame.width * frame.height < 250_000:
        return await recognize(frame, locale, mode="11" if sparse else "3")
    parts = await asyncio.to_thread(bands, frame)
    if len(parts) == 1:
        return await recognize(frame, locale, mode="11")
    async with asyncio.TaskGroup() as group:
        jobs = []
        for top, bottom in parts:
            stripe = frame.crop((0, top, frame.width, bottom))
            bg = stripe.getpixel((stripe.width // 2, 0))
            padded = ImageOps.expand(
                stripe, (0, 10), fill=bg if isinstance(bg, (tuple, int)) else 0
            )
            jobs.append(group.create_task(recognize(padded, locale, mode="11")))
    rows = []
    for (top, _), job in zip(parts, jobs, strict=True):
        for label, bounds in job.result():
            bounds[1] += top - 10
            rows.append((label, bounds))
    return rows


async def recognize(
    frame: Image.Image, locale: str, *, mode: str, scale: int = 0
) -> list[tuple[str, list[int]]]:
    """Use an installed OCR engine when available. Pixels stay on stdin/stdout."""
    binary = shutil.which("tesseract")
    if not binary:
        return []
    langs = "eng" if locale == "en" else "chi_sim+eng"
    scale = scale or (2 if locale != "en" else 1)
    image = await asyncio.to_thread(ocr_input, frame, scale)
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "LANG",
            "LC_ALL",
            "TESSDATA_PREFIX",
            "TEMP",
            "TMP",
        }
    }
    output = await pipe(
        image,
        8,
        binary,
        "stdin",
        "stdout",
        "-l",
        langs,
        "--psm",
        mode,
        "tsv",
        env={**env, "OMP_THREAD_LIMIT": "1"},
    )
    return parse_lines(output, scale)


def parse_lines(output: bytes, scale: int) -> list[tuple[str, list[int]]]:
    lines: dict[tuple[str, ...], list[tuple[str, int, int, int, int]]] = {}
    for line in output.decode("utf-8", "replace").splitlines()[1:]:
        parts = line.split("\t", 11)
        if len(parts) != 12 or parts[0] != "5" or not parts[-1].strip():
            continue
        try:
            x, y, w, h = map(int, parts[6:10])
            confidence = float(parts[10])
        except ValueError:
            continue
        if min(x, y) >= 0 and w > 0 and h > 0 and 30 <= confidence <= 100:
            lines.setdefault(tuple(parts[1:5]), []).append((parts[-1].strip(), x, y, x + w, y + h))
    result = []
    groups = []
    for line in lines.values():
        words = []
        for word in line:
            # Tesseract can join adjacent columns into a single line. Never aim
            # in the gap between unrelated controls.
            if words and word[1] - words[-1][3] > 2 * max(
                word[4] - word[2], words[-1][4] - words[-1][2]
            ):
                groups.append(words)
                words = []
            words.append(word)
        groups.append(words)
    for words in groups:
        label = " ".join(w[0] for w in words)
        label = ocr_label(label)
        left, top = min(w[1] for w in words), min(w[2] for w in words)
        right, bottom = max(w[3] for w in words), max(w[4] for w in words)
        left, top = left // scale, top // scale
        right, bottom = (right + scale - 1) // scale, (bottom + scale - 1) // scale
        result.append((label[:320], [left, top, right - left, bottom - top]))
    return result
