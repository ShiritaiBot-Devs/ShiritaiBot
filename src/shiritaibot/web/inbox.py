"""Dispatch Web messages from the existing SQLite records store."""

from __future__ import annotations

import asyncio

from shiritaibot.agent.commands import slash_command
from shiritaibot.api.event import MessageEvent
from shiritaibot.app import Application
from shiritaibot.core import LOCAL_CHAT, Context, PublicError
from shiritaibot.core.errors import describe_error
from shiritaibot.i18n import t, use_locale
from shiritaibot.plugin.core.hooks import builtin_control
from shiritaibot.store import branches, web_input_text


class WebInbox:
    def __init__(self, app: Application):
        self.app = app
        self.store = app.store

    async def save(self, row: dict, status: str, *, terminal: bool = False) -> None:
        data = {"client_id": row["client_id"]} if terminal else row
        await self.store.put("web_receipt", row["id"], {**data, "status": status}, row["scope"])

    async def dispatch(self, row: dict) -> str:
        """Caller holds the session submit lock, also used by cancellation."""
        session, key, payload = row["scope"], row["client_id"], row["payload"]
        with use_locale(payload["locale"]):
            text = web_input_text(payload)
            hooks = self.app.plugins.hooks
            control = builtin_control(text)
            if not row.get("hooks_done") and not control and (text.lstrip().startswith("/") or hooks.has("message")):
                # A process may stop while a plugin is performing an external action.
                await self.save(row, "executing")
                event = MessageEvent(
                    session=session,
                    text=text.strip(),
                    sender_id="owner",
                    sender_name=self.app.config.value.owner_name,
                    platform="web",
                    message_id=key,
                    is_owner=True,
                )
                if await hooks.dispatch(event):
                    await self.store.update_web_chat(session, None, None)
                    await self.save(row, "plugin", terminal=True)
                    return "plugin"
                row = {**row, "hooks_done": True}
            effect = slash_command(text.strip()) or (control and len(text.split()) == 1)
            # Write before submit: the actor may archive this ID as soon as it wakes.
            await self.save(row, "executing" if effect else "queued")
            try:
                status = await self.app.runtime.submit_locked(
                    Context(
                        session, "owner", "agent", True,
                        channel_capabilities=LOCAL_CHAT,
                        web_message_ids=(key,), web_edit_seq=payload.get("edit_seq", 0),
                        stream_reply=payload["stream_reply"],
                    ),
                    text,
                    actor_session=session,
                )
            except PublicError as exc:
                if exc.args != ("agent.queueFull",):
                    raise
                await self.save(row, "waiting")
                self.app.runtime.web_queue_wake.set()
                return "queued"
            if status not in {"queued", "steering"}:
                await self.save(row, status, terminal=True)
            return status

    async def recover(self) -> None:
        for row in await self.store.recoverable_web_receipts():
            if await self.store.has_web_message(row["scope"], row["client_id"]):
                await self.save(row, "archived", terminal=True)
            elif row["status"] == "executing":
                await self.store.fail_web_receipt(
                    row, t("web.chatDispatchFailed", locale=row["payload"]["locale"]), "interrupted",
                )
            elif seq := row["payload"].get("edit_seq"):
                # A reset or profile change can invalidate a queued edit before restart.
                session = row["scope"]
                profile = self.app.config.value.session_memory(session)
                async with self.store.transaction() as db:
                    valid = profile == row["payload"]["memory_profile"] and await branches.can_edit(
                        db, session, profile, seq
                    )
                await self.save(row, "waiting" if valid else "interrupted", terminal=not valid)
            else:
                await self.save(row, "waiting")

    async def run(self) -> None:
        runtime = self.app.runtime
        while True:
            runtime.web_queue_wake.clear()
            for waiting in await self.store.queued_web_receipts():
                session = waiting["scope"]
                async with runtime.submit_locks.setdefault(session, asyncio.Lock()):
                    if runtime.busy(session):
                        continue
                    # The user may have cancelled this row since the queue was read.
                    row = await self.store.get("web_receipt", waiting["id"])
                    if not row or row["status"] != "waiting":
                        continue
                    try:
                        await self.dispatch(row)
                    except Exception as exc:
                        with use_locale(row["payload"]["locale"]):
                            notice = describe_error(exc) if isinstance(exc, PublicError) else t("web.chatDispatchFailed")
                        await self.store.fail_web_receipt(row, notice)
                    self.app.bus.emit({"kind": "chat_queue", "session": session})
            await runtime.web_queue_wake.wait()
