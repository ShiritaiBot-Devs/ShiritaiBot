"""Extract candidate labels from a selected window without sending pixels to a model."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
from contextlib import suppress
from pathlib import Path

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


async def accessible(win: Window, size: tuple[int, int]) -> dict:
    if sys.platform != "linux" or not win.pid or os.getenv("NO_AT_BRIDGE") == "1":
        return {}
    # Run PyGObject out of process. Its ABI follows the OS Python interpreter.
    env = {
        key: os.environ[key]
        for key in (
            "DBUS_SESSION_BUS_ADDRESS",
            "AT_SPI_BUS_ADDRESS",
            "XDG_RUNTIME_DIR",
            "DISPLAY",
            "XAUTHORITY",
            "LANG",
        )
        if key in os.environ
    }
    raw = await pipe(
        json.dumps({"pid": win.pid, "title": win.title}).encode(),
        1.5,
        "/usr/bin/python3",
        "-I",
        "-B",
        str(Path(__file__).with_name("atspi.py")),
        env=env,
    )
    if not raw:
        return {}
    try:
        tree = json.loads(raw)
    except ValueError:
        return {}
    if tree.get("private"):
        raise Halt("private")
    controls = []
    for item in tree.get("controls", []):
        x, y, w, h = item["bounds"]
        x, y = x - win.left, y - win.top
        if x < 0 or y < 0 or x + w > win.width or y + h > win.height:
            continue
        item["bounds"] = [
            x * size[0] // win.width,
            y * size[1] // win.height,
            max(1, w * size[0] // win.width),
            max(1, h * size[1] // win.height),
        ]
        controls.append(item)
    if tree:
        tree["controls"] = controls
    return tree


async def read_text(image: bytes, locale: str) -> list[tuple[str, list[int]]]:
    """Use an installed OCR engine when available. Pixels stay on stdin/stdout."""
    binary = shutil.which("tesseract")
    if not binary:
        return []
    langs = "eng" if locale == "en" else "chi_sim+eng"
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
        "11",
        "tsv",
        env={**env, "OMP_THREAD_LIMIT": "1"},
    )
    lines: dict[tuple[str, ...], list[tuple[str, int, int, int, int]]] = {}
    for line in output.decode("utf-8", "replace").splitlines()[1:]:
        parts = line.split("\t", 11)
        if len(parts) != 12 or parts[0] != "5" or not parts[-1].strip():
            continue
        x, y, w, h = map(int, parts[6:10])
        if w > 0 and h > 0 and float(parts[10]) >= 30:
            lines.setdefault(tuple(parts[2:5]), []).append((parts[-1].strip(), x, y, x + w, y + h))
    result = []
    for words in lines.values():
        label = " ".join(w[0] for w in words)
        label = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", label)
        left, top = min(w[1] for w in words), min(w[2] for w in words)
        right, bottom = max(w[3] for w in words), max(w[4] for w in words)
        result.append((label[:320], [left, top, right - left, bottom - top]))
    return result
