from __future__ import annotations

import asyncio
import base64
import hmac
import json
import os
import re
import secrets
import shutil
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from dotenv import dotenv_values
from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field, field_validator
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware

from shiritaibot import __version__ as BOT_VERSION
from shiritaibot.adapters.dm import thread_context
from shiritaibot.adapters.onebot11 import OneBot
from shiritaibot.adapters.qq_official import MAX_CALLBACK_BYTES, CallbackError, QQOfficial
from shiritaibot.agent import STOP_MESSAGES, repair_history
from shiritaibot.agent.context import ContextManager, context_usage
from shiritaibot.agent.plan import read_plan
from shiritaibot.app import Application
from shiritaibot.auth import denial_message
from shiritaibot.commands import help_section_titles, visible_builtin_commands
from shiritaibot.config import (
    BUILTIN_MEMORY_PROFILES,
    MAIN_SESSION,
    ConfigRevisionConflict,
    EditableRole,
    ModelConfig,
    ProviderConfig,
    Settings,
    is_feishu_session,
    is_qq_official_session,
    shell_command_for,
)
from shiritaibot.config.transfer import CONFIG_FILENAME, MAX_CONFIG_BYTES
from shiritaibot.core import (
    Context,
    ExternalEvent,
    Model,
    PublicError,
    canonical,
    logs,
    now,
    record_usage_for,
    session_dir,
    uid,
)
from shiritaibot.core.errors import describe_error
from shiritaibot.core.process import run_process
from shiritaibot.i18n import Text, localize, normalize, t, use_locale
from shiritaibot.llm.subscription import LOGIN_SECONDS
from shiritaibot.llm.subscription import PROTOCOL as SUBSCRIPTION_PROTOCOL
from shiritaibot.meme.core import MAX_MEME_BYTES
from shiritaibot.memory.graph import memory_graph
from shiritaibot.plugin.core.packages import MAX_ARCHIVE, download_github, validate_id
from shiritaibot.pricing import official_provider
from shiritaibot.proactive import PREPARE_SESSION
from shiritaibot.prompts import prompt as prompt_text
from shiritaibot.routine import RoutineItem
from shiritaibot.skill import MAX_ARCHIVE as MAX_SKILL_ARCHIVE
from shiritaibot.store import branches
from shiritaibot.store.statistics import (
    MAX_STATS_HOURS,
    statistics,
    statistics_sessions,
    subscription_usage,
)
from shiritaibot.tools.builtin import register_builtin
from shiritaibot.updater import Updater
from shiritaibot.watch.web import register_watch_routes
from shiritaibot.web.access import AccessPreview, access_directory
from shiritaibot.web.chat_files import (
    attachment_thumbnail,
    upload_attachment,
    workspace_for,
    workspace_suggestions,
)
from shiritaibot.web.exchange_rates import ExchangeRates
from shiritaibot.web.feishu_qr import FeishuQrApply, FeishuQrRegistration, FeishuQrStart
from shiritaibot.web.inbox import WebInbox
from shiritaibot.web.proactive import add_trace_summaries, event_trace, notification_ids
from shiritaibot.web.stt import register_stt_routes
from shiritaibot.web.tts import register_tts_routes


class UserTierInput(Model):
    tier: Literal["admin", "maintainer", "trusted", "member", "standard", "guest", "blocked"] | None = None
    grants: dict[str, bool] | None = Field(default=None, max_length=1000)
    preferred_channel: str | None = Field(default=None, max_length=512)


class UserMergeInput(Model):
    source_uid: str = Field(min_length=1, max_length=64)


class UserPointerInput(Model):
    binding: str = Field(min_length=1, max_length=200)
    scope: str = Field(min_length=1, max_length=200)
    actor_id: str = Field(min_length=1, max_length=256)


class SecretInput(Model):
    value: str = Field(min_length=1, max_length=10000)


class LogLevelInput(Model):
    level: str = Field(pattern=r"^(debug|info|warning|error)$")


class MessageInput(Model):
    stream_reply: bool = False
    enqueue_only: bool = False
    client_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    text: str = Field(max_length=32000)
    session: str = Field(default="web:owner", pattern=r"^web:[a-zA-Z0-9_-]{1,80}$")
    attachments: list[Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]] = Field(
        default_factory=list
    )


WebChatId = Annotated[str, Field(pattern=r"^web:[a-zA-Z0-9_-]{1,80}$")]
MessageSeq = Annotated[int, Field(gt=0, le=2**63 - 1)]


class PredictionInput(Model):
    seq: MessageSeq
    workspace: str


class EditMessageInput(Model):
    text: str = Field(min_length=1, max_length=32000)
    stream_reply: bool = True


class BranchInput(Model):
    target: MessageSeq


class WebChatUpdate(Model):
    title: str | None = Field(default=None, min_length=1, max_length=100)
    pinned: bool | None = None


class DirectRunInput(Model):
    instance: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=16000, pattern=r"\S")
    workspace: str | None = Field(default=None, max_length=4096)


class SubagentReply(Model):
    message: str = Field(min_length=1, max_length=4000, pattern=r"\S")


class WebWorkspaceInput(Model):
    path: str = Field(max_length=4096)
    create: bool = False


class RoutineInput(RoutineItem):
    session: str = "web:owner"

    @field_validator("session")
    @classmethod
    def validate_session(cls, value: str) -> str:
        if not MAIN_SESSION.fullmatch(value):
            raise ValueError(t("web.invalidSession"))
        return value


class ApprovalInput(Model):
    allow: bool
    feedback: str = Field(default="", max_length=500)
    grant: Literal["once", "quick", "always"] = "once"


class GrantRevokeInput(Model):
    key: str = Field(min_length=1, max_length=120)
    session: str = Field(default="", max_length=200)


class ModelTestInput(Model):
    provider: ProviderConfig
    model: ModelConfig


class SubscriptionCallback(Model):
    callback: str = Field(min_length=1, max_length=16000)


class MemeInput(Model):
    category: str | None = Field(default=None, max_length=32)
    description: str | None = Field(default=None, max_length=300)


class UpdateInput(Model):
    kind: str = Field(pattern=r"^(release|commit)$")
    ref: str = Field(min_length=1, max_length=100)


class PluginRepositoryInput(Model):
    id: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    url: str = Field(max_length=300)


def ensure_token(home: Path) -> str:
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = home / "web.token"
    if not path.exists():
        with path.open("x", encoding="utf-8") as stream:
            os.chmod(path, 0o600)
            stream.write(secrets.token_urlsafe(32))
    return path.read_text(encoding="utf-8").strip()


class LocaleMiddleware:
    """Renders API text in the WebUI's language for the duration of each request.

    The WebUI sends its interface language in ``X-ShiritaiBot-Locale``. Without it, the
    instance's bot language applies; Accept-Language is ignored so the default never
    depends on a client's environment.
    """

    def __init__(self, app, settings):
        self.app, self.settings = app, settings

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", ())
        }
        locale = normalize(headers.get("x-shiritaibot-locale")) or self.settings().locale
        with use_locale(locale):
            await self.app(scope, receive, send)


def create_app(
    home: Path,
    token: str | None = None,
    allowed_hosts: list[str] | None = None,
    log_level: str | None = None,
    request_restart: Callable[[], None] | None = None,
    updater: Updater | None = None,
    *,
    desktop: bool = False,
) -> FastAPI:
    runtime = Application(home, desktop=desktop)
    inbox = WebInbox(runtime)
    feishu_qr = FeishuQrRegistration(runtime)
    manager = logs.LogManager(home, log_level)
    web_log = logs.get_logger("WebUI")
    exchange_rates = ExchangeRates()
    instance_id = secrets.token_hex(16)
    # Desktop development starts the backend in its data directory.
    project_env = Path(__file__).resolve().parents[3] / ".env"
    env_file = project_env if project_env.is_file() else Path.cwd() / ".env"
    onboard = os.getenv("ONBOARD")
    if onboard is None:
        onboard = dotenv_values(env_file, interpolate=False).get("ONBOARD")
    force_onboarding = (onboard or "").strip().lower() == "true"
    restarting = False

    def restart_once() -> bool:
        nonlocal restarting
        if restarting or request_restart is None:
            return False
        restarting = True
        request_restart()
        return True

    updater = updater or Updater(
        Path(__file__).resolve().parents[3],
        restart_once if request_restart is not None else None,
        home=home,
    )

    @asynccontextmanager
    async def lifespan(api):
        api.state.token = token or await asyncio.to_thread(ensure_token, home)
        await asyncio.to_thread(manager.install)
        try:
            await runtime.start()
            try:
                await inbox.recover()
                runtime.tasks.append(asyncio.create_task(inbox.run()))
                yield
            finally:
                await feishu_qr.close()
                await runtime.close()
        finally:
            manager.uninstall()

    api = FastAPI(title="ShiritaiBot", version=BOT_VERSION, lifespan=lifespan)
    api.state.runtime = runtime
    api.add_middleware(LocaleMiddleware, settings=lambda: runtime.config.value)
    api.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["localhost", "127.0.0.1", "[::1]", "testserver", *(allowed_hosts or [])],
    )

    @api.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    async def auth(request: Request):
        supplied = request.headers.get("authorization", "").removeprefix("Bearer ")
        if not supplied or not hmac.compare_digest(supplied, api.state.token):
            raise HTTPException(401, t("web.token_required"))

    protected = [Depends(auth)]
    register_watch_routes(api, runtime, protected)
    register_stt_routes(api, runtime, protected)
    register_tts_routes(api, runtime, protected)

    async def source_deployment():
        if desktop:
            raise HTTPException(404)

    source_update = [*protected, Depends(source_deployment)]

    @api.exception_handler(PublicError)
    async def public_error(request, exc):
        return JSONResponse(status_code=400, content={"detail": describe_error(exc)})

    @api.exception_handler(Exception)
    async def unexpected_error(request, exc):
        # Starlette still re-raises after this, so the traceback reaches the log as before;
        # the WebUI gets a readable reason instead of a bare "Internal Server Error".
        return JSONResponse(status_code=500, content={"detail": describe_error(exc)})

    @api.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # Pydantic's default response includes rejected inputs, possibly credentials.
        detail = "\n".join(
            ".".join(map(str, error["loc"][1:])) + ": " + error["msg"] for error in exc.errors()
        )
        return JSONResponse(status_code=422, content={"detail": detail})

    @api.get("/api/session-locales", dependencies=protected)
    async def session_locales():
        """Sessions whose language was set with /lang (docs/I18N.md)."""
        rows = await runtime.store.list("session_locale")
        return [
            {"session": row["id"], "locale": locale}
            for row in rows
            if (locale := normalize(row.get("locale")))
        ]

    @api.delete("/api/session-locales", dependencies=protected)
    async def clear_session_locale(session: str = Query(min_length=1, max_length=400)):
        await runtime.store.delete("session_locale", session)
        return {"status": "ok"}

    @api.post("/api/providers/discover", dependencies=protected)
    async def discover(body: ProviderConfig):
        return await runtime.llm.discover(body, runtime.config.pricing.book)

    @api.post("/api/providers/pricing", dependencies=protected)
    async def provider_pricing(body: ProviderConfig):
        """Local defaults for the editor, including manually entered model IDs."""
        book = runtime.config.pricing.book
        provider = official_provider(body)
        return {
            key: {
                "checked_at": book.checked_at[provider],
                "default": tariff.fields(),
                "cny": tariff.fields("CNY") if tariff.peak_cny else None,
                "long_context": tariff.long_context,
                "writes": tariff.writes,
            }
            for key, tariff in book.providers.get(provider, {}).items()
        }

    def subscription_provider(provider_id: str) -> ProviderConfig | None:
        return next(
            (
                provider
                for provider in runtime.config.value.providers
                if provider.id == provider_id and provider.protocol == SUBSCRIPTION_PROTOCOL
            ),
            None,
        )

    def saved_subscription(provider_id: str) -> ProviderConfig:
        provider = subscription_provider(provider_id)
        if provider is None:
            raise PublicError("web.subscriptionUnsaved")
        return provider

    @api.get("/api/providers/subscriptions/{provider_id}", dependencies=protected)
    async def subscription_status(provider_id: str):
        if subscription_provider(provider_id) is None:
            return {"saved": False}
        return {
            "saved": True,
            **await runtime.llm.subscriptions.status(provider_id),
            "usage": await subscription_usage(
                runtime.store, provider_id, runtime.config.value.proactive.timezone
            ),
        }

    @api.post("/api/providers/subscriptions/{provider_id}/start", dependencies=protected)
    async def subscription_start(provider_id: str):
        async with runtime.configure_lock:
            url = await runtime.llm.subscriptions.start(saved_subscription(provider_id))
        helper = Path(__file__).with_name("chatgpt_login_helper.py")
        source = await asyncio.to_thread(helper.read_text, encoding="utf-8")
        text = {
            key: t(f"web.chatgptHelper.{key}")
            for key in ("lang", "title", "intro", "label", "copy", "copied", "manual")
        }
        source = re.sub(
            r"^TEXT = .*$",
            lambda _: "TEXT = " + json.dumps(text, ensure_ascii=False),
            source,
            count=1,
            flags=re.M,
        )
        return {
            "script": source + f"\nif __name__ == '__main__':\n    main({url!r})\n",
            "expires_in": LOGIN_SECONDS,
        }

    @api.post("/api/providers/subscriptions/{provider_id}/finish", dependencies=protected)
    async def subscription_finish(provider_id: str, body: SubscriptionCallback):
        async with runtime.configure_lock:
            await runtime.llm.subscriptions.finish(saved_subscription(provider_id), body.callback)
        return {"ok": True}

    @api.delete("/api/providers/subscriptions/{provider_id}", dependencies=protected)
    async def subscription_disconnect(provider_id: str):
        async with runtime.configure_lock:
            revoked = await runtime.llm.subscriptions.disconnect(saved_subscription(provider_id))
        return {"revoked": revoked}

    @api.get("/api/stats", dependencies=protected)
    async def stats(
        hours: int = Query(default=24, ge=1, le=MAX_STATS_HOURS),
        session: str | None = Query(default=None, max_length=400),
    ):
        return await statistics(
            runtime.store,
            hours,
            models=runtime.config.value.models,
            session=session,
            zone=runtime.config.value.proactive.timezone,
        )

    @api.get("/api/stats/sessions", dependencies=protected)
    async def stats_sessions():
        return await statistics_sessions(runtime.store)

    @api.get("/api/exchange-rate", dependencies=protected)
    async def exchange_rate():
        return await exchange_rates.get()

    @api.get("/api/commands", dependencies=protected)
    async def commands(session: WebChatId = "web:owner"):
        ctx = Context(session, "owner", owner=True, memory_profile=runtime.config.value.session_memory(session))
        return [
            {"name": name, "description": description}
            for name, description in visible_builtin_commands(ctx, runtime.registry).items()
        ] + [
            {"name": handler.command[1:], "description": t(handler.description) or handler.plugin}
            for handler in runtime.plugins.hooks.commands_for_context(ctx)
        ]

    @api.get("/api/help-menu/sections", dependencies=protected)
    async def help_menu_sections():
        return [
            {"id": key, "title": title}
            for key, title in help_section_titles(runtime.plugins.hooks.of("command")).items()
        ]

    @api.get("/api/health", dependencies=protected)
    async def health():
        return {
            "status": "ok",
            "version": BOT_VERSION,
            "instance_id": instance_id,
            "restart_available": request_restart is not None,
            "config_version": runtime.config.version,
            "adapters": {k: x.status for k, x in runtime.adapters.instances.items()},
            "adapter_diagnostics": runtime.adapters.diagnostics(),
            "plugins": list(runtime.plugins.loaded),
            "mcp": {k: x.status for k, x in runtime.mcp.servers.items()},
            "tools": sorted(runtime.registry.tools),
            "actors": len(runtime.runtime.actors),
            "subagents": len(runtime.subagents.tasks),
        }

    @api.post("/api/restart", dependencies=protected, status_code=202)
    async def restart():
        if request_restart is None:
            raise HTTPException(503, t("web.restartUnsupported"))
        background = None
        if not restarting:
            web_log.log("web.log.restart")
            background = BackgroundTask(restart_once)
        return JSONResponse(
            {"status": "restarting", "instance_id": instance_id},
            status_code=202,
            background=background,
        )

    @api.get("/api/update/status", dependencies=source_update)
    def update_status():
        return updater.status()

    @api.get("/api/update/releases", dependencies=source_update)
    async def update_releases(
        page: int = Query(1, ge=1, le=1000),
        size: int = Query(8, ge=1, le=50),
        prerelease: bool = False,
        refresh: bool = False,
    ):
        return await updater.releases(page, size, prerelease, refresh)

    @api.get("/api/update/preview", dependencies=source_update)
    async def update_preview(refresh: bool = False):
        return {"commit": await updater.preview(refresh)}

    @api.post("/api/update/inspect", dependencies=source_update)
    async def update_inspect(body: UpdateInput):
        return await updater.inspect(body.kind, body.ref)

    @api.post("/api/update/apply", dependencies=source_update, status_code=202)
    async def update_apply(body: UpdateInput):
        web_log.log(Text("web.log.update", kind=body.kind, ref=body.ref))
        return await updater.apply(body.kind, body.ref)

    def config_etag() -> str:
        return f'"{instance_id}-{runtime.config.version}"'

    @api.get("/api/config", dependencies=protected)
    async def config(response: Response):
        # Keep the application revision independent of proxy ETag transformations.
        response.headers["X-Config-Revision"] = config_etag()
        if force_onboarding:
            response.headers["X-Force-Onboarding"] = "true"
        response.headers["ETag"] = config_etag()
        data = runtime.config.value.model_dump()
        for adapter in data["adapters"]:
            configured = bool(adapter.pop("app_secret"))
            if adapter["type"] in {"feishu", "qq_official"}:
                adapter.update(app_secret="", app_secret_configured=configured)
        return data

    def expected_config_version(request: Request) -> int | None:
        # Cloudflare may weaken ETags when compressing JSON. Prefer the opaque
        # application revision; retain If-Match for older WebUI clients.
        revision = request.headers.get("x-config-revision", request.headers.get("if-match"))
        if revision is None:
            return None
        if revision != config_etag():
            raise HTTPException(412, t("web.configChanged"))
        return runtime.config.version

    async def config_save_result():
        return {
            "ok": True,
            "version": runtime.config.version,
            "warnings": await runtime.diagnostics(),
        }

    @api.put("/api/config", dependencies=protected)
    async def save_config(body: Settings, request: Request):
        try:
            await runtime.reconfigure(body, expected_version=expected_config_version(request))
        except ConfigRevisionConflict:
            raise HTTPException(412, t("web.configChanged")) from None
        return await config_save_result()

    @api.get("/api/config/export", dependencies=protected)
    async def export_config():
        return Response(
            await runtime.export_config(),
            media_type="application/toml",
            headers={"Content-Disposition": f'attachment; filename="{CONFIG_FILENAME}"'},
        )

    @api.post("/api/config/import", dependencies=protected)
    async def import_config(request: Request):
        expected_version = expected_config_version(request)
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > MAX_CONFIG_BYTES:
                raise HTTPException(413, t("config.transferTooLarge"))
            content.extend(chunk)
        try:
            await runtime.import_config(bytes(content), expected_version=expected_version)
        except ConfigRevisionConflict:
            raise HTTPException(412, t("web.configChanged")) from None
        return await config_save_result()

    @api.get("/api/diagnostics", dependencies=protected)
    async def diagnostics():
        return {"warnings": await runtime.diagnostics()}

    @api.get("/api/config/schema", dependencies=protected)
    async def config_schema():
        return Settings.model_json_schema()

    @api.get("/api/config/shells", dependencies=protected)
    async def config_shells():
        if os.name == "nt":
            candidates = [
                ("PowerShell 7", "pwsh.exe"),
                ("PowerShell", "powershell.exe"),
                ("Command Prompt", "cmd.exe"),
                ("Git Bash", "bash.exe"),
                ("WSL", "wsl.exe"),
            ]
        else:
            candidates = [
                ("Bash", "bash"),
                ("Zsh", "zsh"),
                ("Fish", "fish"),
                ("POSIX shell", "sh"),
                ("Dash", "dash"),
                ("KornShell", "ksh"),
                ("PowerShell 7", "pwsh"),
            ]
        options = []
        for label, executable in candidates:
            if path := shutil.which(executable):
                command = shell_command_for(executable)
                options.append({
                    "name": label,
                    "path": path,
                    "prefix_args": command[1:-1],
                    "command_arg": command[-1],
                })
        return options

    @api.get("/api/config/defaults", dependencies=protected)
    async def config_defaults():
        return {"default_work_prompt": prompt_text("DEFAULT_WORK_PROMPT")}

    @api.post("/api/adapters/qq-official/{adapter_id}/callback")
    async def qq_official_callback(adapter_id: str, request: Request):
        bot = runtime.adapters.instances.get(adapter_id)
        if not isinstance(bot, QQOfficial) or bot.config.qq_transport != "webhook":
            raise HTTPException(404, t("web.qqOfficialMissing"))
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > MAX_CALLBACK_BYTES:
                raise HTTPException(413, t("web.callbackTooLarge"))
        try:
            return await bot.callback(bytes(body), request.headers)
        except CallbackError as exc:
            raise HTTPException(exc.status, t("web.qqCallbackRejected")) from None

    @api.post("/api/adapters/feishu/qr", dependencies=protected)
    async def feishu_qr_start(body: FeishuQrStart):
        return await feishu_qr.start(body.domain)

    @api.get("/api/adapters/feishu/qr/{session_id}", dependencies=protected)
    async def feishu_qr_status(session_id: str):
        return feishu_qr.status(session_id)

    @api.delete("/api/adapters/feishu/qr/{session_id}", dependencies=protected, status_code=204)
    async def feishu_qr_cancel(session_id: str):
        await feishu_qr.cancel(session_id)

    @api.post("/api/adapters/feishu/qr/{session_id}/apply", dependencies=protected)
    async def feishu_qr_apply(session_id: str, body: FeishuQrApply):
        return await feishu_qr.apply(session_id, body)

    async def main_session_context(session: str):
        thread = await runtime.store.dm.session(session) if session.startswith(("private:", "sess:")) else {}
        settings = runtime.config.value
        channel = thread.get("channel_ref", session)
        group = channel.startswith("group:")
        feishu = is_feishu_session(channel)
        # A group preview represents the shared defaults, never its last speaker.
        actor = "" if group else (await runtime.store.get("session", session) or {}).get("actor", "")
        memory_profile = settings.session_memory(session, channel)
        official = is_qq_official_session(channel)
        active = True
        if thread:
            ctx = await runtime.permissions.stored_target_context(session)
            active = thread["bound_user"] == thread["user_id"] and settings.adapter_context_valid(ctx)
            ctx = replace(ctx, memory_profile=settings.context_memory(ctx))
        else:
            if feishu or official:
                adapter = settings.active_feishu_session(channel) if feishu else settings.active_qq_official_session(channel)
                active = adapter is not None
                actor = ("ou_preview" if feishu else "preview") if group else channel.rpartition("/")[2]
            owner = not group and settings.is_owner_session(channel)
            ctx = Context(session, actor, owner=owner, group=group, memory_profile=memory_profile)
        return runtime.permissions.context(ctx), active

    @api.get("/api/tools", dependencies=protected)
    async def tools(response: Response, session: str = "web:owner"):
        if not MAIN_SESSION.fullmatch(session):
            raise HTTPException(422, t("web.mainOnly"))
        ctx, active = await main_session_context(session)
        policy, policy_source = runtime.permissions.resolve_session_policy(ctx)
        # A DM grant can supplement an inherited base without replacing it.
        source = "default" if policy_source.endswith("_default") else policy_source
        if (source in {"default", "tier", "channel"} and session in runtime.permissions.dm_policies
                and policy != runtime.permissions.resolve_session_policy(ctx, inherited=True)[0]):
            source = "dm_policy_overrides"
        # Keep the application revision independent of proxy ETag transformations.
        response.headers["X-Config-Revision"] = config_etag()
        response.headers["ETag"] = config_etag()
        tool_items = []
        for tool in sorted(runtime.registry.tools.values(), key=lambda item: item.name):
            decision, trace = runtime.permissions.evaluate(ctx, tool)
            tool_items.append(
                {
                    "name": tool.name,
                    "description": t(tool.description),
                    "plugin": tool.plugin,
                    "category": tool.category or "core",
                    "risk": tool.risk,
                    "safe": tool.safe,
                    "chat": tool.chat,
                    "read_only": tool.read_only,
                    "permission": runtime.permissions.configured(ctx, tool),
                    "decision": decision,
                    "trace": trace.to_dict(),
                    "explanation": denial_message(trace) if decision == "deny" else "",
                }
            )
        return {
            "session": session,
            "platform": "feishu"
            if is_feishu_session(ctx.channel)
            else "qq_official"
            if is_qq_official_session(ctx.channel)
            else "web"
            if session.startswith("web:")
            else "qq",
            "active": active,
            "config_version": runtime.config.version,
            "policy": policy.model_dump(),
            "policy_source": policy_source,
            "source": source,
            "tools": tool_items,
        }

    @api.get("/api/secrets", dependencies=protected)
    async def secret_names():
        return [r["id"] for r in await runtime.store.list("secret")]

    @api.put("/api/secrets/{name}", dependencies=protected)
    async def secret_set(name: str, body: SecretInput):
        await runtime.vault.set(name, body.value)
        await runtime.refresh_secret_list()
        await register_builtin(runtime)
        return {"ok": True}

    @api.get("/api/records/{kind}", dependencies=protected)
    async def records(
        kind: str,
        page: int | None = Query(default=None, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
        mode: Literal["", "direct", "delegated"] = "",
        status: str = Query(default="", max_length=32),
        approval_filter: str = Query(default="", pattern=r"^(pending|history)?$"),
    ):
        if kind not in {
            "activity",
            "turn",
            "session",
            "approval",
            "routine",
            "event",
            "notification",
            "short_term",
            "proactive_trace",
            "memory_summary",
            "memory_judgment",
            "memory_extract",
            "subagent_run",
            "outbox",
            "reply",
            "usage",
        }:
            raise HTTPException(404)
        if page is not None:
            return await runtime.store.page(kind, page, page_size, approval_filter, mode=mode, status=status)
        return await runtime.store.list(kind)

    @api.get("/api/logs/raw", dependencies=protected)
    async def raw_logs(lines: int = 500, q: str = ""):
        lines = max(1, min(lines, 5000))
        return {"lines": await asyncio.to_thread(manager.tail, lines, q[:200])}

    @api.get("/api/logs", dependencies=protected)
    async def structured_logs(limit: int = 500, level: str = "", source: str = "", q: str = ""):
        limit = max(1, min(limit, 5000))
        return await asyncio.to_thread(
            manager.entries, limit, level[:10], source[:200], q[:200], store=runtime.store
        )

    @api.get("/api/logs/level", dependencies=protected)
    async def log_level_get():
        return {"level": manager.level_name}

    @api.put("/api/logs/level", dependencies=protected)
    async def log_level_set(body: LogLevelInput):
        before = manager.level_name
        # Announce at whichever of the two levels still lets a LOG line through.
        if body.level in {"warning", "error"}:
            web_log.log(Text("web.log.level", old=before.upper(), new=body.level.upper()))
        level = await asyncio.to_thread(manager.set_level, body.level)
        if body.level not in {"warning", "error"}:
            web_log.log(Text("web.log.level", old=before.upper(), new=level.upper()))
        return {"level": level}

    async def stored_memory_profile(session: str) -> str:
        settings = runtime.config.value
        thread = await runtime.store.dm.session(session) if session.startswith(("private:", "sess:")) else {}
        if not thread:
            return settings.session_memory(session)
        ctx = runtime.permissions.context(await runtime.permissions.stored_target_context(session))
        return settings.context_memory(ctx)

    async def branch_busy(session: str) -> bool:
        # Routine turns have their own actor key but read their origin's history.
        if runtime.runtime.busy(session) or any(
            actor.current and actor.context and actor.context.session == session
            for actor in runtime.runtime.actors.values()
        ):
            return True
        return bool(await runtime.store.query(
            """SELECT 1 FROM records WHERE scope=? AND (
              (kind IN ('turn','approval','subagent_run') AND json_extract(data,'$.status')
                  IN ('queued','running','waiting_approval','pending'))
              OR (kind='session_goals' AND json_extract(data,'$.status')
                  IN ('active','evaluating','continuing','waiting_subagent'))
              OR (kind='web_receipt' AND json_extract(data,'$.status')='waiting')
            ) LIMIT 1""", (session,),
        ))

    @api.get("/api/history", dependencies=protected)
    async def history(
        session: str = "web:owner", profile: str | None = None, timeline: bool = False
    ):
        rows = await runtime.store.history(
            session,
            limit=runtime.config.value.limits.web_history,
            memory_profile=profile or await stored_memory_profile(session),
            timeline=timeline,
            hide_settings_commands=session.startswith("web:"),
        )
        rows = [row for row in rows if not row.get("_goal_continuation")]
        if timeline:
            if session.startswith("web:"):
                await branches.annotate(runtime.store, session, rows, await branch_busy(session))
            await add_trace_summaries(runtime.store, rows, runtime.config.value.owner_notification_session())
        for row in rows:
            row.pop("_proactive_ids", None)
        return rows

    @api.get("/api/history/proactive", dependencies=protected)
    async def proactive_history(session: str, seq: int = Query(ge=1), profile: str | None = None):
        rows = await runtime.store.history(
            session, limit=1, memory_profile=profile or await stored_memory_profile(session),
            timeline=True, message_seq=seq,
        )
        linked = await notification_ids(runtime.store, rows, runtime.config.value.owner_notification_session())
        if seq not in linked:
            raise HTTPException(404)
        return [await event_trace(runtime.store, key, session) for key in linked[seq]]

    @api.get("/api/task-plan", dependencies=protected)
    async def task_plan(session: str):
        return await read_plan(
            runtime.store, session, await stored_memory_profile(session)
        )

    @api.get("/api/access", dependencies=protected)
    async def access():
        return await access_directory(runtime)

    @api.post("/api/access/preview", dependencies=protected)
    async def preview_access(body: AccessPreview):
        return await access_directory(runtime, body)

    @api.delete("/api/access/policy", dependencies=protected, status_code=204)
    async def clear_access_policy(session: str):
        if not MAIN_SESSION.fullmatch(session) or not session.startswith(("private:", "sess:")):
            raise HTTPException(422, t("web.mainOnly"))
        await runtime.permissions.clear_dm_policy(session)

    @api.get("/api/users", dependencies=protected)
    async def users():
        rows = await runtime.store.dm.list_users()
        pointers = await runtime.store.query("SELECT * FROM user_pointers ORDER BY last_seen DESC, binding, scope")
        identities = await runtime.store.query("SELECT * FROM user_identities ORDER BY adapter_id, platform_user_id")
        sessions = await runtime.store.query(
            "SELECT s.*, s.id=i.active_session AS active FROM chat_sessions s JOIN user_identities i USING(channel_ref) "
            "WHERE s.deleted=0 AND s.archived=0 AND s.user_id=i.user_id ORDER BY s.number"
        )
        usage = await runtime.store.query(
            "SELECT COALESCE(NULLIF(json_extract(r.data,'$.user_id'),''),s.user_id) AS user_id, "
            "SUM(CASE WHEN r.created>=unixepoch('now','start of day') THEN count ELSE 0 END) AS tokens_today, "
            "SUM(count) AS tokens_month FROM (SELECT scope,created,data,COALESCE("
            "json_extract(data,'$.total_tokens'),json_extract(data,'$.usage.total_tokens'),"
            "json_extract(data,'$.usage.totalTokenCount'),"
            "COALESCE(json_extract(data,'$.usage.input_tokens'),0)+COALESCE(json_extract(data,'$.usage.output_tokens'),0)) "
            "AS count FROM records WHERE kind='usage' AND created>=unixepoch('now','start of month')) r "
            "LEFT JOIN chat_sessions s ON r.scope=s.id GROUP BY 1"
        )
        by_user = {row["user_id"]: row for row in usage}
        for row in rows:
            user = row["id"]
            row["identities"] = [dict(item, reachable=bool(item["reachable"])) for item in identities if item["user_id"] == user]
            row["pointers"] = [item for item in pointers if item["user_id"] == user]
            row["sessions"] = [item for item in sessions if item["user_id"] == user]
            row["tokens_today"] = by_user.get(user, {}).get("tokens_today", 0)
            row["tokens_month"] = by_user.get(user, {}).get("tokens_month", 0)
            report = {"kind": "unlimited", "period": "day", "used": 0, "limit": 0, "reset_at": None}
            if user != "owner":
                report = await runtime.store.dm.usage(
                    user, runtime.config.value.tier_for(row["tier"]).quota, runtime.config.value.models
                )
            row["quota"] = report
        return rows

    def capabilities(tier: str, grants: dict[str, bool], user_id: str = "preview", *, preview: Context | None = None):
        # Without a selected conversation show grant defaults only. Never execute a tool.
        ctx = Context(
            "private:preview:" + user_id, user_id, owner=user_id == "owner", user_id=user_id,
            user_tier=tier, user_grants=grants, memory_profile=f"user:{user_id}",
            role_grants=runtime.config.value.grants_for_role(tier),
        )
        isolated = ctx.access
        team = replace(ctx, collaborative=True, memory_profile=runtime.config.value.team_memory).access
        catalog: dict[str, tuple[str, str | Text]] = {
            "shell": ("shell", "tools.shell.description"),
            "subagent": ("subagent", "tools.subagent_spawn.description"),
            "subagent_cli": ("", "tools.subagent_cli.description"),
            "job": ("routine", "routine.kinds.job"),
            "team_send": ("team", "tools.team.description"),
            "memory_forget": ("memory", "memory.tools.forget"),
            "memory_resolve": ("memory", "memory.tools.resolve"),
        }
        for tool in runtime.registry.tools.values():
            catalog[tool.name] = (tool.category, tool.description)
        rows = []
        for name, (category, description) in sorted(catalog.items()):
            tool = runtime.registry.tools.get(name)
            targets = [(name, preview.access if preview else team if name == "team_send" else isolated)]
            if name == "memory_forget":
                targets = [(f"{name}:personal", isolated), (f"{name}:team", team)]
            for key, access in targets:
                rule = access.grant_rule(name, category)
                matches = name != "memory_forget" or (
                    preview and (preview.personal_memory and not preview.collaborative) == (access is isolated)
                )
                trace = None
                if tool and preview and matches:
                    _, trace = runtime.permissions.evaluate(preview, tool)
                rows.append({
                    "name": key, "category": category, "description": t(description),
                    "trace": trace.to_dict() if trace else None,
                    "explanation": denial_message(trace) if trace and trace.decision == "deny" else "",
                    "virtual": tool is None,
                    "granted": access.tool_granted(tool) if tool else access.granted(name, category),
                    "builtin": access.tool_builtin_granted(tool) if tool else access.builtin_granted(name, category),
                    "source": rule[1] if rule else None,
                    "scope": rule[0] if rule else None,
                })
        return {"tools": rows}

    @api.get("/api/roles/{role}/capabilities", dependencies=protected)
    async def role_capabilities(role: EditableRole):
        return capabilities(role, {})

    @api.get("/api/users/{user_id}/capabilities", dependencies=protected)
    async def user_capabilities(user_id: str, session: str = "", actor: str = "", runner: str = ""):
        rows = await runtime.store.query("SELECT tier,grants FROM users WHERE id=?", (user_id,))
        if not rows:
            raise HTTPException(404, t("commands.dm.missing"))
        groups = await runtime.store.query(
            "SELECT a.session,a.actor_id FROM identity_group_activity a "
            "JOIN user_pointers p USING(binding,scope,actor_id) "
            "WHERE p.user_id=? ORDER BY a.last_seen DESC,a.actor_id", (user_id,),
        )
        result: dict = {"groups": list(dict.fromkeys(row["session"] for row in groups))}
        if not session:
            return result | capabilities(rows[0]["tier"], json.loads(rows[0]["grants"]), user_id)

        # Reconstruct the verified sender. Never fall back to the owner or a group's last speaker.
        if session.startswith("group:"):
            actor = next((g["actor_id"] for g in groups if g["session"] == session
                          and (not actor or actor == g["actor_id"])), "")
            identity = await runtime.store.dm.group_identity(session, actor) if actor else {}
            if identity.get("user_id") != user_id:
                raise HTTPException(404, t("approvals.bindingChanged"))
            ctx = thread_context(Context(session, actor, group=True), identity)
        else:
            thread = await runtime.store.dm.session(session)
            if (not thread or thread["user_id"] != user_id or thread["bound_user"] != user_id
                    or thread["archived"] or thread["deleted"]):
                raise HTTPException(404, t("approvals.bindingChanged"))
            ctx = await runtime.permissions.stored_target_context(session)
            if ctx.user_id != user_id:
                raise HTTPException(404, t("approvals.bindingChanged"))
        settings = runtime.config.value
        ctx = runtime.permissions.context(replace(ctx, memory_profile=settings.context_memory(ctx)))
        _, source = runtime.permissions.resolve_session_policy(ctx)
        approval = source
        if ctx.user_autonomy and ctx.access.approval_scope != "session":
            group_override = ctx.group and await runtime.store.query(
                "SELECT 1 FROM group_user_autonomy WHERE user_id=? AND session=?", (user_id, session),
            )
            approval = "group_user" if group_override else "user"
        result["preview"] = {
            "mode": ctx.mode, "source": source, "approval": approval, "collaborative": ctx.collaborative,
            "forced_chat": ctx.group and runtime.permissions.caps(ctx.channel).force_chat_in_group,
        }
        if runner:
            from shiritaibot.auth.delegation import native_context
            from shiritaibot.subagent.native import DynamicSubagentSpec

            dynamic = runner == "dynamic"
            if dynamic:
                instance = DynamicSubagentSpec(id="preview")
            else:
                instance = next((item for item in settings.subagents if item.enabled
                                 and item.kind == "shiritaibot" and runner == f"instance:{item.id}"), None)
                if instance is None:
                    raise HTTPException(404, t("approvals.block.instances"))
            entry = runtime.registry.tools["subagent_spawn" if dynamic else "subagent_start"]
            decision, trace = runtime.permissions.evaluate(ctx, entry)
            result["preview"]["launch"] = {
                "decision": decision, "explanation": denial_message(trace) if decision == "deny" else "",
            }
            ctx = native_context(replace(ctx, subagent_run="preview"), instance, runtime.registry.tools, dynamic=dynamic)
        return result | capabilities(ctx.user_tier, ctx.user_grants, user_id, preview=ctx)

    @api.put("/api/users/{user_id}", dependencies=protected)
    async def update_user(user_id: str, body: UserTierInput):
        changes = body.model_dump(exclude_none=True, exclude_unset=True)
        if not changes or (user_id == "owner" and body.tier is not None):
            raise HTTPException(400, t("identity.invalidSettings"))
        async with runtime.store.dm.transaction() as db:
            if body.preferred_channel and not await db.execute_fetchall(
                "SELECT 1 FROM user_identities WHERE user_id=? AND channel_ref=?", (user_id, body.preferred_channel)
            ):
                raise HTTPException(400, t("identity.invalidSettings"))
            assignments = ", ".join(f"{key}=?" for key in changes)
            args = [canonical(value) if isinstance(value, dict) else value for value in changes.values()]
            updated = await db.execute(f"UPDATE users SET {assignments},updated=? WHERE id=?",
                                       (*args, int(now().timestamp()), user_id))
            if not updated.rowcount:
                raise HTTPException(404, t("commands.dm.missing"))
        await runtime.runtime.cancel_user_turns(user_id)
        return changes

    @api.post("/api/users/{user_id}/link-code", dependencies=protected)
    async def link_code(user_id: str, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return await runtime.store.dm.link_code(user_id, "web:owner")

    @api.post("/api/users/{user_id}/merge", dependencies=protected)
    async def merge_users(user_id: str, body: UserMergeInput):
        await runtime.store.dm.merge_users(user_id, body.source_uid)
        await runtime.runtime.cancel_user_turns(body.source_uid)
        return {"user_id": user_id}

    @api.post("/api/users/{user_id}/unlink", dependencies=protected)
    async def unlink_pointer(user_id: str, body: UserPointerInput):
        await runtime.store.dm.unlink(user_id, (body.binding, body.scope, body.actor_id),
                                      runtime.config.value.dm_access.default_tier)
        await runtime.runtime.cancel_user_turns(user_id)
        return {"user_id": user_id}

    @api.get("/api/identity/group", dependencies=protected)
    async def recent_members(session: str = Query(pattern="^group:", max_length=512)):
        return await runtime.store.query(
            "SELECT p.binding,p.scope,p.actor_id,p.nickname,p.source,p.user_id,a.last_seen "
            "FROM identity_group_activity a JOIN user_pointers p USING(binding,scope,actor_id) "
            "WHERE a.session=? ORDER BY a.last_seen DESC,p.actor_id LIMIT 100", (session,),
        )

    @api.get("/api/web-chats", dependencies=protected)
    async def web_chats():
        return await runtime.store.web_chats()

    def collaborative_workspace(session: str) -> bool:
        return runtime.config.value.collaborative(Context(session, "owner", owner=True))

    @api.get("/api/web-workspaces", dependencies=protected)
    async def web_workspaces(session: WebChatId = "web:owner") -> list[str]:
        if collaborative_workspace(session):
            return []
        return [
            item["path"] for item in await runtime.store.web_workspaces()
            if not collaborative_workspace(item["session"])
        ]

    @api.get("/api/onebot/groups", dependencies=protected)
    async def onebot_groups() -> list[dict[str, str | bool]]:
        instances = runtime.adapters.instances
        bots = [(bot, bot.self_id) for bot in instances.values() if isinstance(bot, OneBot)]
        directories = await asyncio.gather(*(bot.group_names() for bot, _ in bots))
        result = [
            {
                "id": bot.config.session(group_id, group=True),
                "name": name,
                "enabled": runtime.config.value.access.group_allowed(bot.config, group_id),
            }
            for (bot, account), groups in zip(bots, directories, strict=True)
            if instances.get(bot.config.id) is bot and bot.self_id == account
            for group_id, name in groups.items()
        ]
        for adapter in runtime.config.value.adapters:
            if adapter.enabled and adapter.type == "qq_official":
                prefix = adapter.session("", group=True)
                result.extend(
                    {
                        "id": row["id"],
                        "name": row.get("name") or row["id"].removeprefix(prefix),
                        "enabled": runtime.config.value.access.group_allowed(adapter, row["id"].removeprefix(prefix)),
                    }
                    for row in await runtime.store.list("qq_official_chat", adapter.id)
                    if row["id"].startswith(prefix) and row.get("present", True)
                )
        return result

    @api.get("/api/adapters/qq-official/{adapter_id}/chats", dependencies=protected)
    async def qq_official_chats(adapter_id: str):
        adapter = next(
            (item for item in runtime.config.value.adapters if item.id == adapter_id and item.type == "qq_official"),
            None,
        )
        if adapter is None:
            raise HTTPException(404, t("web.qqOfficialMissing"))
        prefixes = (adapter.session(""), adapter.session("", group=True))
        return [
            {
                "session": row["id"], "name": row.get("name", ""),
                "present": row.get("present"),
                "active_messages": row.get("active_messages"),
                "full_messages": row.get("full_messages"),
            }
            for row in await runtime.store.list("qq_official_chat", adapter.id, limit=50)
            if row["id"].startswith(prefixes)
        ]

    @api.get("/api/web-chats/{session}/workspace", dependencies=protected)
    async def get_workspace(session: WebChatId):
        path = await workspace_for(runtime.store, runtime.home, session)
        return {"path": str(path), "custom": path != session_dir(runtime.home, "workspaces", session)}

    async def require_idle_workspace(session: str):
        if (
            runtime.runtime.busy(session)
            or await runtime.store.queued_web_receipts(session)
            or await runtime.store.with_status("subagent_run", ("queued", "running"), limit=1, scope=session)
        ):
            raise HTTPException(409, t("web.workspaceBusy"))

    @api.put("/api/web-chats/{session}/workspace", dependencies=protected)
    async def set_workspace(session: WebChatId, body: WebWorkspaceInput):
        if collaborative_workspace(session):
            raise HTTPException(409, t("web.workspaceUnavailable"))
        value = body.path.strip()
        path = Path(value)
        if value:
            if not path.is_absolute() or "\x00" in value:
                raise HTTPException(422, t("web.workspaceUnavailable"))
            try:
                if not await asyncio.to_thread(path.is_dir):
                    if await asyncio.to_thread(path.exists):
                        raise HTTPException(422, t("web.workspaceUnavailable"))
                    if not body.create:
                        return {"missing": True, "path": value,
                                "suggestions": await asyncio.to_thread(workspace_suggestions, path)}
            except OSError as exc:
                raise HTTPException(422, t("web.workspaceUnavailable")) from exc
        async with runtime.runtime.submit_locks.setdefault(session, asyncio.Lock()):
            if value:
                try:
                    if body.create:
                        await require_idle_workspace(session)
                        await asyncio.to_thread(path.mkdir, parents=True, exist_ok=True)
                    from shiritaibot.subagent import checked_workspace

                    path = await checked_workspace(path)
                except (OSError, PublicError) as exc:
                    raise HTTPException(422, t("web.workspaceUnavailable")) from exc
            # A subagent can be resumed by another session or wake its parent goal.
            async with runtime.subagents.enqueue_lock, runtime.runtime.goals.lock(session):
                await require_idle_workspace(session)
                # A composer can select a workspace before its first message.
                if await runtime.store.query("SELECT 1 FROM web_chat WHERE id=? AND deleted=1", (session,)):
                    await runtime.store.update_web_chat(session, None, None)
                await runtime.store.set_web_workspace(session, path if value else None)
        return await get_workspace(session)

    @api.post("/api/web-chats/{session}/attachments", dependencies=protected)
    async def add_chat_attachment(session: WebChatId, request: Request, name: str = Query(max_length=250)):
        workspace = await workspace_for(runtime.store, runtime.home, session)
        document = await upload_attachment(request, workspace, name, runtime.config.value.limits.web_attachment_mb)
        return await runtime.store.put("web_attachment", document["id"], document, session)

    thumbnail_slots = asyncio.Semaphore(2)

    @api.get("/api/web-chats/{session}/attachments/{key}/thumbnail", dependencies=protected)
    async def chat_attachment_thumbnail(session: WebChatId, key: str):
        if not re.fullmatch(r"[0-9a-f]{32}", key):
            raise HTTPException(404)
        row = await runtime.store.get("web_attachment", key)
        if not row or row.get("scope") != session or row.get("id") != key:
            raise HTTPException(404)
        async with thumbnail_slots:
            png = await asyncio.to_thread(attachment_thumbnail, row)
        if png is None:
            raise HTTPException(404)
        return Response(png, media_type="image/png")

    @api.get("/api/web-chats/{session}/context", dependencies=protected)
    async def web_chat_context(session: WebChatId):
        return await context_usage(runtime.store, session, runtime.config.value.policy.max_context_tokens)

    prediction_slot = asyncio.Lock()

    @api.post("/api/web-chats/{session}/prediction", dependencies=protected)
    async def web_prediction(session: WebChatId, body: PredictionInput) -> str | None:
        agent = runtime.runtime
        settings = runtime.config.value
        if not settings.web_input_prediction or prediction_slot.locked():
            return None
        cfg = settings.with_session_routes(session)
        if not cfg.routes.get("light"):
            return None

        async def current_turn():
            if settings is not runtime.config.value or await branch_busy(session):
                return None
            if str(await workspace_for(runtime.store, runtime.home, session)) != body.workspace:
                return None
            rows = await runtime.store.query(
                "SELECT seq,turn,json_extract(data,'$.role') AS role FROM active_messages "
                "WHERE session=? ORDER BY seq DESC LIMIT 1", (session,),
            )
            if rows and rows[0]["seq"] == body.seq and rows[0]["role"] == "assistant":
                return rows[0]["turn"]
            return None

        try:
            async with prediction_slot, asyncio.timeout(5):
                # Titles already in flight get the route first. Never cancel them on timeout.
                if agent.title_tasks:
                    await asyncio.wait(tuple(agent.title_tasks))
                turn = await current_turn()
                if not turn or (session, turn) not in agent.prediction_turns:
                    return None
                agent.prediction_turns.remove((session, turn))
                boundary = await runtime.store.get("web_prediction_boundary", session) or {}
                upgrade = await runtime.store.get("web_prediction_epoch", "upgrade")
                if not upgrade:
                    return None
                cutoff = max(upgrade["seq"], boundary.get("seq", 0))
                if body.seq <= cutoff:
                    return None
                system = prompt_text("WEB_INPUT_PREDICTION")
                budget = await runtime.llm.history_budget(cfg, "light", system, [], tool_free=True)
                history = await ContextManager(runtime.store, runtime.llm).prepare(
                    session, cfg, {}, owner=True, memory_profile=await stored_memory_profile(session),
                    dialogue_only=True, history_budget=budget, prediction_after=cutoff,
                )
                messages = repair_history(history, None)
                if not messages or messages[-1]["role"] != "assistant":
                    return None
                if await current_turn() != turn or agent.title_tasks:
                    return None
                # Attribute both failed and successful candidates without enabling media resolution.
                with record_usage_for(session):
                    reply = await runtime.llm.complete(
                        "light", system, messages, [], settings=cfg, tool_free=True, quiet=True,
                    )
                text = reply.text.strip()
                if (
                    not reply.calls and 0 < len(text) <= 60 and text.isprintable()
                    and not text.startswith(("```", "{", "[", "<", "/", "用户：", "User:"))  # i18n: ok
                    and text.casefold() not in STOP_MESSAGES
                    and await current_turn() == turn
                ):
                    return text
        except Exception:
            # Optional suggestions have no user-visible failure state or retries.
            return None
        return None

    @api.get("/api/session-context", dependencies=protected)
    async def session_context(session: str):
        return await context_usage(runtime.store, session, runtime.config.value.policy.max_context_tokens)

    @api.get("/api/session-composer", dependencies=protected)
    async def session_composer(session: str):
        settings = runtime.config.value
        if session.startswith("background:"):
            row = await runtime.store.get("session", session) or {}
            ctx = Context(session, "owner", owner=True, background=True, tool_policy=row.get("tool_policy"))
            if session.startswith(PREPARE_SESSION):
                event = await runtime.proactive.get_event(session.removeprefix(PREPARE_SESSION))
                if event:
                    ctx = await runtime.proactive.task_context(event)
            if ctx is None:
                return {"budget": settings.policy.max_context_tokens, "config": None}
            ctx = runtime.permissions.context(ctx)
        else:
            ctx, _ = await main_session_context(session)
        selected = await runtime.store.get("session_model", ctx.session) or {}
        routes = settings.with_session_routes(ctx.session).routes
        keys = ["chat"] if ctx.mode == "chat" else ["agent"]
        if ctx.mode == "agent" and settings.agent_split and not (ctx.background or ctx.routine_event) and routes.get("agent_chat"):
            keys.append("agent_chat")
        policy_obj = runtime.permissions.tool_policy(ctx)
        return {
            "budget": settings.policy.max_context_tokens,
            "config": {
                "mode": ctx.mode,
                "routes": {key: [selected["model"]] if selected.get("model") else routes.get(key, []) for key in keys},
                "risks": policy_obj.risks,
                "preset": settings.policy.execution_preset_name(policy_obj),
            },
        }

    @api.get("/api/help-images/{key}", dependencies=protected)
    async def help_image(key: str):
        row = await runtime.store.get("help_image", key)
        if row is None:
            raise HTTPException(404)
        return Response(base64.b64decode(row["png"]), media_type="image/png")

    @api.get("/api/chat-media/{key}", dependencies=protected)
    async def chat_media(key: str):
        """A plugin's picture or file in a web chat. Files are always downloads, so text
        such as HTML is never rendered under the WebUI origin."""
        row = await runtime.store.get("chat_media", key)
        if row is None or not str(row.get("scope", "")).startswith("web:"):
            raise HTTPException(404)
        headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=86400"}
        if row["kind"] == "image":
            return Response(base64.b64decode(row["data"]), media_type=row["mime"], headers=headers)
        headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(row["name"], safe="")
        return Response(base64.b64decode(row["data"]), media_type="application/octet-stream", headers=headers)

    @api.put("/api/web-chats/{session}", dependencies=protected)
    async def update_web_chat(session: WebChatId, body: WebChatUpdate):
        title = body.title.strip() if body.title is not None else None
        if title == "":
            raise HTTPException(422, t("web.chatNameEmpty"))
        await runtime.store.update_web_chat(session, title, body.pinned)
        return {"ok": True}

    @api.delete("/api/web-chats/{session}", dependencies=protected)
    async def delete_web_chat(session: WebChatId):
        async with runtime.runtime.submit_locks.setdefault(session, asyncio.Lock()):
            if runtime.runtime.busy(session) or await runtime.store.queued_web_receipts(session):
                raise HTTPException(409, t("web.chatBusy"))
            await runtime.store.delete_web_chat(session)
        return {"ok": True}

    @api.get("/api/web-chats/{session}/queue", dependencies=protected)
    async def chat_queue(session: WebChatId):
        items = []
        for row in await runtime.store.queued_web_receipts(session):
            data = row["payload"]
            items.append({
                "id": row["client_id"],
                "text": data["text"],
                "attachments": [{"id": f["id"], "name": f["name"]} for f in data["attachments"]],
            })
        return items

    @api.delete("/api/web-chats/{session}/queue/{client_id}", dependencies=protected)
    async def cancel_queued(session: WebChatId, client_id: str):
        async with runtime.runtime.submit_locks.setdefault(session, asyncio.Lock()):
            if not await runtime.store.cancel_web_queue(session, client_id):
                raise HTTPException(409, t("web.chatAlreadyDispatched"))
        return {"ok": True}

    @api.post("/api/web-chats/{session}/messages/{seq}/branch", dependencies=protected)
    async def switch_branch(session: WebChatId, seq: MessageSeq, body: BranchInput):
        async with runtime.runtime.submit_locks.setdefault(session, asyncio.Lock()):
            if await branch_busy(session):
                raise HTTPException(409, t("web.branchBusy"))
            async with runtime.runtime.history_locks.setdefault(session, asyncio.Lock()):
                if not await branches.select_version(
                    runtime.store, session, await stored_memory_profile(session), seq, body.target
                ):
                    raise HTTPException(409, t("web.branchUnavailable"))
        return {"ok": True}

    @api.post("/api/web-chats/{session}/messages/{seq}/edit", dependencies=protected)
    async def edit_message(session: WebChatId, seq: MessageSeq, body: EditMessageInput):
        text = body.text.strip()
        if not branches.plain_text(text) or text.casefold() in STOP_MESSAGES:
            raise HTTPException(422, t("web.editTextOnly"))
        return await submit_message(MessageInput(session=session, text=text, stream_reply=body.stream_reply), seq)

    @api.post("/api/messages", dependencies=protected)
    async def message(body: MessageInput):
        return await submit_message(body)

    async def submit_message(body: MessageInput, edit_seq: int = 0):
        session, key = body.session, body.client_id or uid()
        receipt_id = f"{session}/{key}"
        async with runtime.runtime.submit_locks.setdefault(session, asyncio.Lock()):
            if receipt := await runtime.store.get("web_receipt", receipt_id):
                status = receipt["status"]
                if status in {"failed", "interrupted"}:
                    raise HTTPException(409, t("web.chatDispatchFailed"))
                return {"status": "queued" if status == "waiting" else status}
            if not body.text.strip() and not body.attachments:
                raise HTTPException(422, t("web.chatEmptyMessage"))
            files = []
            if body.attachments:
                limits = runtime.config.value.limits
                if len(body.attachments) > limits.web_attachments:
                    raise HTTPException(422, t("web.chatAttachmentCount", limit=limits.web_attachments))
                workspace = await workspace_for(runtime.store, runtime.home, session)
                for file_id in dict.fromkeys(body.attachments):
                    row = await runtime.store.get("web_attachment", file_id)
                    if not row or row["scope"] != session or row["workspace"] != str(workspace):
                        raise HTTPException(422, t("web.chatAttachmentUnavailable"))
                    if row["size"] > limits.web_attachment_mb * 1024 * 1024:
                        raise HTTPException(413, t("web.chatUploadTooLarge", limit=limits.web_attachment_mb))
                    files.append({
                        "id": file_id, "name": row["name"],
                        "path": Path(row["path"]).relative_to(workspace).as_posix(),
                    })
            locale, _ = await runtime.runtime.session_locale(session)
            payload = {
                "text": body.text, "attachments": files,
                "stream_reply": desktop or body.stream_reply,
                "locale": locale, "memory_profile": runtime.config.value.session_memory(session),
            }
            if edit_seq:
                if await branch_busy(session):
                    raise HTTPException(409, t("web.branchBusy"))
                async with runtime.store.transaction() as db:
                    if not await branches.can_edit(db, session, payload["memory_profile"], edit_seq):
                        raise HTTPException(409, t("web.branchUnavailable"))
                payload["edit_seq"] = edit_seq
            receipt = await runtime.store.put(
                "web_receipt", receipt_id, {"client_id": key, "status": "waiting", "payload": payload}, session,
            )
            shown = "/link" if re.match(r"(?i)^\s*/link\b", body.text) else logs.brief(body.text, 200)
            web_log.log(shown, "" if session == "web:owner" else session, "web.log.owner")
            if body.enqueue_only:
                runtime.bus.emit({"kind": "chat_queue", "session": session})
                runtime.runtime.web_queue_wake.set()
                return {"status": "queued"}
            try:
                status = await inbox.dispatch(receipt)
            except Exception:
                await inbox.save(receipt, "failed", terminal=True)
                raise
            return {"status": status}

    @api.post("/api/approvals/{key}", dependencies=protected)
    async def approval(key: str, body: ApprovalInput):
        if body.allow and body.grant in {"quick", "always"}:
            message = await runtime.permissions.approve_with_grant(
                key,
                mode="quick" if body.grant == "quick" else "always",
                approver=web_owner_context(),
            )
            return {"ok": True, "message": message}
        await runtime.permissions.resolve(key, body.allow, feedback=body.feedback)
        return {"ok": True}

    def web_owner_context() -> Context:
        """已鉴权的 WebUI 请求按主人私聊身份审阅授权与租约。"""
        return Context("web:owner", "owner", "agent", owner=True)

    @api.get("/api/grants", dependencies=protected)
    async def grants():
        ctx = web_owner_context()
        return {
            "grants": await runtime.permissions.grant_rows(ctx),
            "leases": runtime.permissions.active_leases(ctx),
        }

    @api.post("/api/grants/revoke", dependencies=protected)
    async def grant_revoke(body: GrantRevokeInput):
        message = await runtime.permissions.revoke_grant(web_owner_context(), body.key, body.session)
        return {"ok": True, "message": message}

    # Read-only: the Agent maintains memory through tools (DESIGN.md §1.1).
    @api.get("/api/memory/profiles", dependencies=protected)
    async def memory_profiles():
        rows = [
            {
                "id": profile_id,
                **profile.model_dump(),
                # Built-in stores are not saved in config, so their names follow the language.
                **(
                    {"name": t(f"config.memoryProfiles.{profile_id}")}
                    if profile is BUILTIN_MEMORY_PROFILES.get(profile_id)
                    else {}
                ),
            }
            for profile_id in runtime.memories
            if (profile := runtime.config.value.memory.profile(profile_id)) is not None
        ]
        settings = runtime.config.value
        if settings.team_memory in runtime.memories:
            key = settings.collaboration.unified_memory_profile
            profile = settings.memory.profile(key)
            name = t(f"config.memoryProfiles.{key}") if key in BUILTIN_MEMORY_PROFILES else profile.name if profile else key
            rows.append({"id": settings.team_memory, "name": t("config.memoryProfiles.team", name=name), "audience": "shared"})
        return rows

    def configured_memory(profile: str):
        settings = runtime.config.value
        if profile not in runtime.memories or (settings.memory.profile(profile) is None and profile != settings.team_memory):
            raise HTTPException(404, t("web.memoryProfileMissing"))
        return runtime.memory_for(profile)

    @api.get("/api/memory", dependencies=protected)
    async def memories(
        kind: str = "",
        q: str = "",
        page: int | None = Query(default=None, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
        profile: str = "default",
    ):
        if kind not in {"", "entity", "fact", "event", "conflict"}:
            raise HTTPException(422, t("web.memoryKindInvalid"))
        memory = configured_memory(profile)
        if page is not None:
            return await memory.browse_page(kind, q[:200], page, page_size)
        return await memory.browse(kind[:20], q[:200])

    @api.get("/api/memory/status", dependencies=protected)
    async def memory_status(profile: str = "default"):
        memory = configured_memory(profile)
        return await memory.vectors.status(await memory.documents())

    @api.get("/api/memory/graph", dependencies=protected)
    async def graph(profile: str = "default"):
        return await memory_graph(configured_memory(profile), profile)

    @api.get("/api/memory/{key}", dependencies=protected)
    async def memory_detail(key: str, profile: str = "default"):
        return await configured_memory(profile).get(key)

    @api.get("/api/memes", dependencies=protected)
    async def memes(
        category: str = "",
        q: str = "",
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=24, ge=1, le=100),
    ):
        core = runtime.memes.core
        return {
            **core.listing(category[:32], q[:200].strip(), page, page_size),
            "count": core.count,
            "capacity": runtime.config.value.meme.capacity,
            "counts": core.counts(),
            "index": await core.vectors.status(core.documents()),
        }

    @api.post("/api/memes", dependencies=protected)
    async def meme_upload(
        request: Request,
        category: str = Query(default="", max_length=32),
        description: str = Query(default="", max_length=300),
    ):
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > MAX_MEME_BYTES:
                raise HTTPException(413, t("web.memeTooLarge"))
        # Uploads skip the persona check and capacity: the owner chose them.
        return await runtime.memes.core.ingest(
            bytes(data), source="manual", category=category, description=description
        )

    @api.get("/api/memes/{key}/image", dependencies=protected)
    async def meme_image(key: str):
        core = runtime.memes.core
        row = core.get(key) or core.resolve(key)
        data = await core.image(row["id"]) if row else None
        if row is None or data is None:
            raise HTTPException(404, t("web.memeMissing"))
        return Response(data, media_type=row.get("mime") or "image/png")

    @api.put("/api/memes/{key}", dependencies=protected)
    async def meme_update(key: str, body: MemeInput):
        return await runtime.memes.core.update(key, body.category, body.description)

    @api.post("/api/memes/{key}/describe", dependencies=protected)
    async def meme_describe(key: str):
        core = runtime.memes.core
        data = await core.image(key)
        if data is None:
            raise HTTPException(404, t("web.memeMissing"))
        description = await core.describe(data, runtime.config.value)
        return await core.update(key, None, description)

    @api.delete("/api/memes/{key}", dependencies=protected)
    async def meme_delete(key: str):
        await runtime.memes.core.delete(key)
        return {"ok": True}

    @api.get("/api/knowledge", dependencies=protected)
    async def knowledge(
        q: str = "",
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
        library: str = "default",
    ):
        kb = runtime.knowledge_for(library)
        return {**await kb.listing(q[:200].strip(), page, page_size), **await kb.stats()}

    @api.get("/api/knowledge/libraries", dependencies=protected)
    async def knowledge_libraries():
        rows = [
            {"id": "default", "name": t("web.defaultLibrary")},
            *(
                {"id": library, "name": config.name}
                for library, config in runtime.config.value.knowledge.libraries.items()
            ),
        ]
        settings = runtime.config.value
        if settings.team_library in runtime.knowledge_bases:
            name = next(row["name"] for row in rows if row["id"] == settings.collaboration.unified_knowledge_library)
            rows.append({"id": settings.team_library, "name": t("config.memoryProfiles.team", name=name)})
        return rows

    @api.post("/api/knowledge", dependencies=protected)
    async def knowledge_upload(
        request: Request,
        filename: str = Query(min_length=1, max_length=255),
        title: str = Query(default="", max_length=200),
        library: str = "default",
    ):
        limit = runtime.config.value.knowledge.max_file_mb
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > limit * 1024 * 1024:
                raise HTTPException(413, t("web.fileTooLarge", limit=limit))
        return await runtime.knowledge_for(library).add(
            bytes(data), filename, title=title, source="web"
        )

    @api.get("/api/knowledge/search", dependencies=protected)
    async def knowledge_search(
        q: str = Query(min_length=1, max_length=500),
        limit: int = Query(default=10, ge=1),
        library: str = "default",
    ):
        return await runtime.knowledge_for(library).search(q, min(limit, runtime.config.value.limits.knowledge_search_results))

    @api.get("/api/knowledge/{key}", dependencies=protected)
    async def knowledge_detail(
        key: str,
        start: int = Query(default=0, ge=0),
        count: int = Query(default=20, ge=1, le=100),
        library: str = "default",
    ):
        kb = runtime.knowledge_for(library)
        document = await kb.get(key)
        if document is None:
            raise HTTPException(404, t("web.documentMissing"))
        return {**document, "items": await kb.chunks(key, start, count)}

    @api.get("/api/knowledge/{key}/file", dependencies=protected)
    async def knowledge_file(key: str, library: str = "default"):
        found = await runtime.knowledge_for(library).file(key)
        if found is None:
            raise HTTPException(404, t("web.documentMissing"))
        document, path = found
        if not await asyncio.to_thread(path.is_file):
            raise HTTPException(404, t("web.originalMissing"))
        # Attachment and a neutral type: uploaded content never renders on this origin.
        return FileResponse(
            path, media_type="application/octet-stream", filename=document["filename"]
        )

    @api.delete("/api/knowledge/{key}", dependencies=protected)
    async def knowledge_delete(key: str, library: str = "default"):
        await runtime.knowledge_for(library).delete(key)
        return {"ok": True}

    @api.get("/api/routines", dependencies=protected)
    async def routines():
        return await runtime.store.list("routine", limit=-1)

    @api.post("/api/routines", dependencies=protected)
    async def routine(body: RoutineInput):
        item = RoutineItem.model_validate(body.model_dump(exclude={"session"}))
        return await runtime.routine.create(item, session=body.session)

    @api.post("/api/routines/{key}/{status}", dependencies=protected)
    async def routine_status(key: str, status: str):
        return await runtime.routine.update_status(key, status)

    @api.post("/api/events", dependencies=protected)
    async def event(body: ExternalEvent):
        return {"id": await runtime.proactive.emit(body)}

    @api.post("/api/events/batch", dependencies=protected)
    async def event_batch(body: list[ExternalEvent]):
        return {"ids": await runtime.proactive.emit_many(body)}

    @api.get("/api/events/{key}", dependencies=protected)
    async def event_status(key: str):
        row = await runtime.proactive.get_event(key)
        if row is None:
            raise HTTPException(404, t("web.eventMissing"))
        return row

    @api.get("/api/plugins", dependencies=protected)
    async def plugins():
        return localize(await runtime.plugins.listing())

    @api.post("/api/plugins/reload", dependencies=protected)
    async def reload_plugins():
        async with runtime.configure_lock:
            return await runtime.plugins.reload_all()

    @api.post("/api/plugins/install/github", dependencies=protected)
    async def install_github_plugin(body: PluginRepositoryInput):
        validate_id(body.id)
        archive = await download_github(body.url)
        async with runtime.configure_lock:
            return await runtime.plugins.install(body.id, archive)

    @api.post("/api/plugins/install/zip/{key}", dependencies=protected)
    async def install_zip_plugin(key: str, request: Request):
        validate_id(key)
        archive = bytearray()
        async for chunk in request.stream():
            archive.extend(chunk)
            if len(archive) > MAX_ARCHIVE:
                raise HTTPException(413, t("web.pluginZipTooLarge"))
        async with runtime.configure_lock:
            return await runtime.plugins.install(key, bytes(archive))

    @api.delete("/api/plugins/{key}", dependencies=protected)
    async def remove_plugin(key: str):
        validate_id(key)
        async with runtime.configure_lock:
            return await runtime.plugins.remove(key)

    @api.post("/api/plugins/{key}/reload", dependencies=protected)
    async def reload(key: str):
        async with runtime.configure_lock, runtime.plugins.manage_lock:
            await runtime.plugins.sync_config()
            try:
                await runtime.plugins.reload(key)
            except Exception:
                raise PublicError(runtime.plugins.errors.get(key, t("web.pluginLoadFailed"))) from None
            return localize(await runtime.plugins.listing())

    @api.get("/api/skills", dependencies=protected)
    async def skills():
        return await runtime.skills.listing()

    @api.get("/api/skills/{name}", dependencies=protected)
    async def skill_detail(name: str):
        return await runtime.skills.detail(name)

    @api.post("/api/skills/install", dependencies=protected)
    async def install_skill(request: Request, replace: bool = False):
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > MAX_SKILL_ARCHIVE:
                raise HTTPException(413, t("web.skillTooLarge"))
        await runtime.skills.install_bytes(bytes(data), replace=replace)
        return await runtime.skills.listing()

    @api.delete("/api/skills/{name}", dependencies=protected)
    async def remove_skill(name: str):
        await runtime.skills.remove(name)
        return await runtime.skills.listing()

    @api.get("/api/mcp", dependencies=protected)
    async def mcp_servers():
        return runtime.mcp.listing()

    @api.post("/api/mcp/{key}/reconnect", dependencies=protected)
    async def reconnect_mcp(key: str):
        async with runtime.configure_lock:
            return await runtime.mcp.reconnect(key)

    @api.get("/api/subagents/instances", dependencies=protected)
    async def subagent_instances():
        from shiritaibot.subagent import STREAMED

        return [
            {"id": item["id"], "kind": item["kind"], "permissions": item["permissions"],
             "resumable": item["kind"] != "generic", "streaming": item["kind"] in STREAMED,
             "tool_progress": item["kind"] in STREAMED or item["kind"] == "shiritaibot"}
            for item in runtime.subagents.instances()
        ]

    @api.post("/api/subagents/runs", dependencies=protected)
    async def direct_run(body: DirectRunInput):
        ctx = replace(web_owner_context(), session="web:" + uid())
        ctx = runtime.permissions.context(replace(ctx, memory_profile=runtime.config.value.context_memory(ctx)))
        return await runtime.subagents.start(
            ctx, body.instance, body.prompt, direct=True,
            workspace=Path(body.workspace) if body.workspace else None,
        )

    @api.post("/api/subagents/{key}/send", dependencies=protected)
    async def subagent_reply(key: str, body: SubagentReply):
        return await runtime.subagents.send(runtime.permissions.context(web_owner_context()), key, body.message)

    @api.get("/api/subagents/{key}/messages", dependencies=protected)
    async def subagent_messages(key: str, from_round: int = Query(default=0, ge=0, le=2147483647)):
        return await runtime.subagents.messages(runtime.permissions.context(web_owner_context()), key, from_round)

    @api.post("/api/subagents/{key}/cancel", dependencies=protected)
    async def cancel(key: str):
        await runtime.subagents.cancel(key)
        return {"ok": True}

    @api.post("/api/subagents/{key}/detect", dependencies=protected)
    async def detect(key: str):
        cfg = next((x for x in runtime.config.value.subagents if x.id == key), None)
        if not cfg:
            raise HTTPException(404)
        if cfg.kind == "shiritaibot":
            raise HTTPException(400, t("web.noCliCheck"))
        return await run_process(
            [*cfg.command, "--version"], home, timeout=10, env=runtime.subagents.child_env(cfg)
        )

    async def run_model_test(provider: ProviderConfig, model: ModelConfig):
        if model.provider != provider.id:
            raise PublicError("web.providerMismatch")
        try:
            cfg = Settings(
                providers=[provider.model_copy(update={"enabled": True})],
                models=[model.model_copy(update={"enabled": True})],
                routes={"test": [model.id]},
            )
        except ValueError:
            raise PublicError(
                "web.providerUrl"
            ) from None
        if model.kind == "embedding":
            _, vectors = await runtime.llm.embed(["Connection test"], settings=cfg, route="test")
            return {"text": t("web.dimensions", count=len(vectors[0])), "usage": {}}
        if provider.protocol == "systemone":
            answers = await runtime.llm.decide(
                "test",
                "Connection test",
                {"ok": {"type": "noul", "instructions": "Is this a connection test?"}},
                settings=cfg,
            )
            if answers is None:
                raise PublicError("web.decisionFailed")
            return {"text": canonical(answers)[:1000], "usage": {}}
        reply = await runtime.llm.complete(
            "test",
            "Reply with OK.",
            [{"role": "user", "content": "Connection test"}],
            [],
            settings=cfg,
        )
        return {"text": reply.text[:1000], "usage": reply.usage}

    @api.post("/api/models/test", dependencies=protected)
    async def test_draft_model(body: ModelTestInput):
        return await run_model_test(body.provider, body.model)

    @api.post("/api/models/{key}/test", dependencies=protected)
    async def test_model(key: str):
        cfg = runtime.config.value
        model = next((m for m in cfg.models if m.id == key), None)
        if model is None:
            raise HTTPException(
                404, t("web.modelNotSaved")
            )
        provider = next((p for p in cfg.providers if p.id == model.provider), None)
        if provider is None:
            raise PublicError("web.providerMissing")
        return await run_model_test(provider, model)

    @api.websocket("/api/ws")
    async def websocket(ws: WebSocket):
        await ws.accept()
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)

        async def send_events():
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=20)
                except TimeoutError:
                    event = {"kind": "heartbeat"}
                await ws.send_json(event)

        async def wait_for_disconnect():
            while (await ws.receive())["type"] != "websocket.disconnect":
                continue

        try:
            async with asyncio.timeout(5):
                supplied = await ws.receive_text()
            if not hmac.compare_digest(supplied, api.state.token):
                await ws.close(1008)
                return
            runtime.bus.subscribers.add(queue)
            tasks = (asyncio.create_task(send_events()), asyncio.create_task(wait_for_disconnect()))
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except (WebSocketDisconnect, asyncio.CancelledError, TimeoutError, RuntimeError):
            pass
        finally:
            runtime.bus.subscribers.discard(queue)

    dist = Path(__file__).resolve().parents[3] / "web" / "dist"
    if dist.is_dir():
        # Unauthenticated visits render the sign-in card, so these are the same page.
        @api.get("/token", include_in_schema=False)
        async def login():
            return FileResponse(dist / "index.html")

        @api.get("/login", include_in_schema=False)
        async def sign_in_page():
            return FileResponse(dist / "index.html")

        api.mount("/", StaticFiles(directory=dist, html=True), name="webui")
    return api
