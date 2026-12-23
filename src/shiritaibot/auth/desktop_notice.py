"""Local, non-activating reminders. Decisions still go through the approval menu."""

from __future__ import annotations

import asyncio
import os
import sys
from contextlib import suppress

from shiritaibot.core import Context
from shiritaibot.i18n import t


async def approval_notice(ctx: Context, name: str) -> None:
    if (
        sys.platform != "linux"
        or not os.environ.get("DBUS_SESSION_BUS_ADDRESS")
        or not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        or not ctx.owner
        or not ctx.session.startswith("web:")
        or ctx.collaborative
        or ctx.background
        or ctx.group
        or ctx.routine_event
        or not (name == "computer_use" or (name == "shell" and ctx.require_manual_approval))
    ):
        return
    # The lock screen may show notifications. No command, target, approval
    # token or user content belongs in this process's argv or on the banner.
    try:
        proc = await asyncio.create_subprocess_exec(
            "/usr/bin/notify-send",
            "--app-name=ShiritaiBot",
            "--expire-time=12000",
            "ShiritaiBot",
            t("approvals.desktopWaiting"),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(1):
                await proc.wait()
        finally:
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
    except OSError:
        # No notification daemon (e.g. a headless server). Keep the usual menu.
        pass
