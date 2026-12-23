"""A passive first view for an explicitly named window, before planning."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from dataclasses import replace

from shiritaibot.core import Context, canonical
from shiritaibot.core.text import redact_secrets
from shiritaibot.i18n import t

from .desktop import PRIVATE
from .perception import BUTTONS
from .platforms import connect


def named_window(request: str) -> tuple[str, bool]:
    # Match a full title literally present in an action request, never an
    # arbitrary substring of a document title. No list reaches the provider.
    driver = connect()
    try:
        matches = []
        # Distinguish an app qualifier ("in Calendar") from text being
        # searched or typed, which may itself happen to be a window title.
        request = re.sub(r'"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’|`[^`\n]*`', " ", request)
        for window in driver.windows():
            title = window.title
            if (
                not 2 <= len(title) <= 64
                or title.casefold() in {"list", "active"}
                or PRIVATE.search(title)
                or redact_secrets(title) != title
                or re.search(r"[\x00-\x1f<>\x7f]", title)
            ):
                continue
            token = re.escape(title)
            start = r"(?<![a-z0-9])" + token + r"(?![a-z0-9])"
            for found in re.finditer(start, request, re.I):
                before = request[: found.start()].rstrip()
                after = request[found.end() :].lstrip()
                if (
                    re.search(
                        r"(?:在|进入|切到|切换到|转到|打开|查看|操作|使用|通过|(?<![a-z])(?:in|on|inspect|open|using|use))$",  # i18n: ok
                        before,
                        re.I,
                    )
                    or re.match(r"^(?:的?(?:当前)?(?:窗口|界面)|window\b)", after, re.I)  # i18n: ok
                    or (not before and re.match(r"^(?:里|中|上)", after))  # i18n: ok
                ):
                    matches.append(window)
                    break
        if len(matches) != 1:
            return "", False
        window = matches[0]
        try:
            return window.title, driver.active().identity == window.identity
        except Exception:
            # A passive native query works even if no surface has focus.
            return window.title, False
    finally:
        driver.close()


def local_screen_allowed(request: str) -> bool:
    """Only a direct, affirmative local-reading request enables pixel preflight."""
    request = re.sub(r'"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’|`[^`\n]*`', " ", request)
    # A separate "no clicks or typing" clause restricts input. It must not
    # cancel an explicit local reading grant or hide any restriction on pixels.
    inputs = r"(?:点击|输入|页面操作|操作|按键|切换窗口)"  # i18n: ok
    request = re.sub(
        rf"(?:禁止|不要|不得)(?:任何)?{inputs}(?:[、和或]{inputs})*(?=[。；;]|$)",  # i18n: ok
        "",
        request,
    )
    return bool(
        re.search(
            r"(?:^|[。！？；，、,;.!?\s])(?:可以|允许|请)(?:在)?本地读屏|"  # i18n: ok
            r"\b(?:allow local screen reading|please read the screen locally)\b",
            request,
            re.I,
        )
        and not re.search(
            r"禁止|不要|不得|别|不允许|不可|不要截图|不用|仅用|只用|\b(?:not|never|avoid|without|only)\b|n't",  # i18n: ok
            request,
            re.I,
        )
    )


def untrusted(info: dict) -> str:
    data = canonical(info).replace("<", "\\u003c").replace(">", "\\u003e")
    return "\n<untrusted_screen>" + data + "</untrusted_screen>"


def visual_preview(result: dict) -> str:
    """Offer only text and bounded, untrusted hints to the planner."""
    hints = result.get("untrusted_visual_hints", [])[:12]
    note = t("tools.computer_use.localPreview") + t("tools.computer_use.layout")
    if result.get("loading"):
        note += result["loading_note"]
    if any("control" in hint for hint in hints):
        note += t("tools.computer_use.visualNext")
    return note + untrusted(
        {
            "window": result.get("window"),
            "view": result.get("untrusted_evidence", "")[:1400],
            "untrusted_layout": result.get("untrusted_layout", [])[:48],
            "untrusted_visual_hints": hints,
            "partial": bool(
                result.get("truncated") or len(result.get("untrusted_evidence", "")) > 1400
            ),
        }
    )


async def preview(registry, ctx: Context, request: str) -> str:
    # Only the AT-SPI reader can guarantee a passive named inventory here.
    # Never activate, run an unrequested screenshot, or ask for an approval.
    if (
        sys.platform != "linux"
        or not ctx.owner
        or ctx.mode != "agent"
        or ctx.background
        or ctx.subagent_run
        or ctx.interject
        or ctx.goal_id
        or ctx.group
        or ctx.routine_event
        or ctx.require_manual_approval
        or ctx.collaborative
        or not ctx.access.granted("computer_use:desktop")
        or not re.search(
            r"computer[ _-]*use|\bcua\b|窗口|界面|\bwindow\b",  # i18n: ok
            request,
            re.I,
        )
        or re.search(
            r"(?:不要|禁止|别|不得|不许|不允许|不能|无须|无需).{0,24}?(?:读|查看|访问|看窗口|检查界面)|"  # i18n: ok
            r"(?:do not|don't|never|without|avoid)\s+(?:read|inspect|view|look|access)",
            request,
            re.I,
        )
    ):
        return ""
    ctx = replace(ctx, desktop_preview=True)
    tool = registry.tools.get("computer_use")
    if not tool:
        return ""
    try:
        # Discovery itself reads local titles. Check the desktop policy
        # before touching the display, then check the specific window too.
        discovery = {"goal": request, "target": {"window": "list"}, "verify": {"check": "observe"}}
        if registry.permissions.evaluate(ctx, tool, discovery)[0] != "allow":
            return ""
        async with asyncio.timeout(2.7):
            window, foreground = await asyncio.to_thread(named_window, request)
            if not window:
                return ""
            args = {
                "goal": request,
                "target": {"window": window},
                "verify": {"check": "controls"},
            }
            if registry.permissions.evaluate(ctx, tool, args)[0] != "allow":
                return ""
            # A single observation attempts native semantics first. Only an
            # explicit local read on an already active window can fall through
            # to pixels. The executor rechecks foreground on every capture.
            if foreground and local_screen_allowed(request):
                local = {**args, "strategy": "dom", "verify": {"check": "observe"}}
                if registry.permissions.evaluate(ctx, tool, local)[0] == "allow":
                    args = local
        async with asyncio.timeout(5 if "strategy" in args else 2.7):
            result = json.loads(await registry.execute(ctx, "computer_use", args))
    except Exception:  # A disconnected display must not prevent planning.
        return ""
    if not isinstance(result, dict) or result.get("end_turn"):
        return ""
    if result.get("source") == "ocr" and result.get("verified") and "strategy" in args:
        return visual_preview(result)
    if result.get("native_status") in {"app_not_registered", "empty_tree"}:
        return t("tools.computer_use.noWidgets", window=window)
    if not result.get("verified") or result.get("source") != "atspi":
        return ""
    key = "untrusted_controls" if "strategy" in args else "untrusted_evidence"
    try:
        rows = [json.loads(line) for line in result[key].splitlines()]
    except (KeyError, TypeError, ValueError):
        return ""
    if not rows or not all(isinstance(row, dict) for row in rows):
        return ""
    controls = [row for row in rows if row.get("control")]
    # Collect compact one-character buttons before truncating a long
    # inventory. Only advertise a sequence for a focused, empty native field.
    keys = [
        row["control"]
        for row in controls
        if row.get("role") in BUTTONS and len(row["control"]) == 1 and not row.get("disabled")
    ]
    keyboard = (
        sum(key.isalnum() for key in keys) >= 6
        and len(keys) == len(set(keys))
        and any(
            row.get("empty") and row.get("state", {}).get("focused") == "true" for row in controls
        )
        and not result.get("truncated")
    )
    info = {
        "window": window,
        **({"keys": keys} if keyboard else {}),
        "current_title": result.get("untrusted_conversation_title", ""),
        "controls": controls[:18],
        "partial": bool(result.get("truncated") or len(controls) > 18),
    }
    # Never concatenate window-derived text as a system instruction.
    return t("tools.computer_use.keys" if keyboard else "tools.computer_use.preview") + untrusted(
        info
    )
