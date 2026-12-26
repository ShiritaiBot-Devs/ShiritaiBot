"""Coalesce sparse loading screens without sampling a language model per frame."""

from __future__ import annotations

import re

from PIL import Image, ImageChops

from .readers import read_text

_BUSY = re.compile(
    r"^(?:loading\b|connecting\b|reconnecting\b|please wait\b|"
    r"正在(?:加载|载入|连接|重连|解压|下载|更新|安装)|正在尝试.{0,40}连接|"  # i18n: ok
    r"(?:加载|载入|连接|重连)(?:中|[. …]|$)|请稍[候等])",  # i18n: ok
    re.IGNORECASE,
)
_PERCENT = re.compile(r"(?:[0-9]{1,2}|100)(?:\.\d+)?\s*[%％]")  # i18n: ok
_TRANSFER = re.compile(
    r"(?<![\d.])(\d{1,9}(?:\.\d{1,3})?)\s*([KMGT]i?B)\s*/\s*"
    r"(\d{1,9}(?:\.\d{1,3})?)\s*\2\b",
    re.IGNORECASE,
)
_RESPONSE = re.compile(
    r"\b(?:retry|failed|cancelled|error|continue|accept|complete|confirm)\b|"
    r"重试|失败|出错|继续|同意|确认|完成|确定|登录|领取",  # i18n: ok
    re.IGNORECASE,
)


def transfer(lines: list[tuple[str, list[int]]]) -> tuple[int, float] | None:
    """One byte counter and one standalone percentage on a sparse screen."""
    if len(lines) > 64 or any(_RESPONSE.search(s) for s, _ in lines):
        return None
    percents = [i for i, (s, _) in enumerate(lines) if _PERCENT.fullmatch(s)]
    counts = [(m, box) for s, box in lines for m in _TRANSFER.finditer(s)]
    if len(percents) != 1 or len(counts) != 1:
        return None
    count, (_, top, _, height) = counts[0]
    _, y, _, h = lines[percents[0]][1]
    if abs(top - y) > 3 * max(height, h):
        return None
    current, total = float(count[1]), float(count[3])
    if total and 0 <= current <= total:
        return percents[0], 100 * current / total
    return None


async def cross_check(frame: Image.Image, lines: list[tuple[str, list[int]]]) -> bool:
    """Read a contradictory digit again, never invent a value from the ratio."""
    pair = transfer(lines)
    if not pair:
        return False
    index, ratio = pair
    name, bounds = lines[index]
    if abs(float(name[:-1]) - ratio) <= 1.5:
        return False
    x, y, w, h = bounds
    if 0 < w <= 200 and 0 < h <= 100:
        crop = frame.crop(
            (
                max(0, x - 3),
                max(0, y - 1),
                min(frame.width, x + w + 3),
                min(frame.height, y + h + 1),
            )
        )
        digits = await read_text(crop, "en", single_line=True)
        if len(digits) == 1:
            label = digits[0][0]
            if _PERCENT.fullmatch(label) and abs(float(label[:-1]) - ratio) <= 1.5:
                lines[index] = (label, bounds)
                return True
    # Exclude the contradictory label from the reading and the click set.
    lines.pop(index)
    return True


def busy(lines: list[tuple[str, list[int]]]) -> bool:
    """Avoid treating a status bar, battery or a dashboard as a loading page."""
    if any(_RESPONSE.search(s) for s, _ in lines):
        return False
    if len(lines) <= 14 and any(_BUSY.match(s) for s, _ in lines):
        return True
    percentages = [s for s, _ in lines if _PERCENT.fullmatch(s)]
    if len(percentages) != 1:
        return False
    if len(lines) <= 4 and not any(_TRANSFER.search(s) for s, _ in lines):
        return True
    # A decorated transfer screen can contain static navigation and legal
    # text. Require both a live byte count and its matching progress value.
    pair = transfer(lines)
    return bool(pair and abs(float(percentages[0][:-1]) - pair[1]) <= 1.5)


def thumbnail(frame: Image.Image) -> Image.Image:
    return frame.convert("L").resize((96, 54), Image.Resampling.BOX)


def difference(first: Image.Image, second: Image.Image) -> int:
    return sum(ImageChops.difference(first, second).histogram()[24:])
