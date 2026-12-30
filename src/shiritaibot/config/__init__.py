from __future__ import annotations

import asyncio
import json
import os
import platform
import re
import tomllib
from pathlib import Path, PureWindowsPath
from typing import Annotated, Any, Literal, cast
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import tomli_w
from pydantic import (
    Field,
    JsonValue,
    ModelWrapValidatorHandler,
    PrivateAttr,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from shiritaibot.access import AccessControl, AccessRules, DmAccessConfig, binding_key
from shiritaibot.core import (
    ChannelApprovalCaps,
    Context,
    Model,
    PublicError,
    ToolRisk,
)
from shiritaibot.i18n import DEFAULT_LOCALE, Locale, join_list, set_instance_locale, t
from shiritaibot.pricing import (
    BUILTIN,
    PriceBook,
    Tariff,
    TokenPrices,
    legacy_preset,
    lookup,
    official_provider,
)
from shiritaibot.pricing.cache import PriceCache
from shiritaibot.prompts import prompt as prompt_text
from shiritaibot.prompts import zh as zh_prompts

# Fields persisted by older releases, whose behavior has since been removed.
OBSOLETE_POLICY_KEYS = {"debounce_fragment_seconds", "debounce_fragment_max_seconds"}


class Instance(Model):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    enabled: bool = True


FEISHU_SESSION = re.compile(
    r"(private|group):([A-Za-z0-9_-]{1,64}):((?:feishu|lark)\.cli_[A-Za-z0-9]+)/"
    r"((?:ou|oc)_[A-Za-z0-9]+)"
)


def _parse_feishu_session(session: str) -> re.Match[str] | None:
    match = FEISHU_SESSION.fullmatch(session)
    if match is None:
        return None
    expected = "ou_" if match[1] == "private" else "oc_"
    return match if match[4].startswith(expected) else None


def is_feishu_session(session: str) -> bool:
    """Identify a Feishu session even if its application was replaced or removed."""
    return _parse_feishu_session(session) is not None


ProfileId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
MAIN_SESSION = re.compile(
    r"(?:web:[^:\s]{1,128}|sess:[0-9A-HJKMNP-TV-Z]{26}|(?:private|group):[A-Za-z0-9_-]{1,64}:[^:\s]{1,256})"
)
QQ_OFFICIAL_SESSION = re.compile(
    r"(private|group):([A-Za-z0-9_-]{1,64}):qqofficial\.([0-9]+)/([A-Za-z0-9_-]{1,128})"
)


def is_qq_official_session(session: str) -> bool:
    return QQ_OFFICIAL_SESSION.fullmatch(session) is not None


# 各渠道默认的审批与模式能力画像（新接入 Adapter 时只需按需扩展此处）。
WEB_APPROVAL_CAPS = ChannelApprovalCaps(
    inline_menu=True,
    cross_session_review=True,
    can_review_isolated=True,
    can_grant_permanent=True,
    force_chat_in_group=False,
    bind_batch_id=False,
    require_verified_approver=False,
)
ONEBOT_APPROVAL_CAPS = ChannelApprovalCaps(
    inline_menu=True,
    cross_session_review=True,
    can_review_isolated=False,
    can_grant_permanent=True,
    force_chat_in_group=False,
    bind_batch_id=False,
    require_verified_approver=False,
)
FEISHU_APPROVAL_CAPS = ChannelApprovalCaps(
    inline_menu=True,
    cross_session_review=False,
    can_review_isolated=False,
    can_grant_permanent=False,
    force_chat_in_group=True,
    bind_batch_id=True,
    require_verified_approver=True,
)
QQ_OFFICIAL_APPROVAL_CAPS = ChannelApprovalCaps(
    inline_menu=True,
    cross_session_review=False,
    can_review_isolated=False,
    can_grant_permanent=True,
    force_chat_in_group=False,
    bind_batch_id=False,
    require_verified_approver=False,
)


def check_proxy(value: str) -> str:
    """Normalize an optional HTTP(S)/SOCKS5 proxy URL; raises ValueError when invalid."""
    value = value.strip()
    if value:
        try:
            url = urlsplit(value)
            _ = url.port
        except ValueError:
            raise ValueError("invalid proxy URL or port") from None
        if (
            url.scheme not in {"http", "https", "socks5", "socks5h"}
            or not url.hostname
            or url.path not in {"", "/"}
            or url.query
            or url.fragment
        ):
            raise ValueError("proxy must be an HTTP(S) or SOCKS5 URL")
    return value


_WINDOWS_TIMEZONE_MAP: dict[str, str] = {
    "China Standard Time": "Asia/Shanghai",
    "Taipei Standard Time": "Asia/Taipei",
    "Singapore Standard Time": "Asia/Singapore",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Korea Standard Time": "Asia/Seoul",
    "India Standard Time": "Asia/Kolkata",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "UTC": "UTC",
    "GMT Standard Time": "Europe/London",
    "W. Europe Standard Time": "Europe/Berlin",
    "Romance Standard Time": "Europe/Paris",
    "Central Europe Standard Time": "Europe/Budapest",
    "Russian Standard Time": "Europe/Moscow",
    "Eastern Standard Time": "America/New_York",
    "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver",
    "Pacific Standard Time": "America/Los_Angeles",
}


def _valid_timezone(name: str) -> str | None:
    name = name.strip()
    if not name:
        return None
    try:
        ZoneInfo(name)
        return name
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _detect_local_timezone() -> str:
    if tz := _valid_timezone(os.environ.get("TZ", "")):
        return tz
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation",
            ) as key:
                win_name, _ = winreg.QueryValueEx(key, "TimeZoneKeyName")
            if isinstance(win_name, str):
                mapped = _WINDOWS_TIMEZONE_MAP.get(win_name.strip(), "")
                if tz := _valid_timezone(mapped):
                    return tz
        except OSError:
            pass
    else:
        try:
            resolved = os.path.realpath("/etc/localtime")
            if "zoneinfo/" in resolved:
                if tz := _valid_timezone(resolved.split("zoneinfo/", 1)[1]):
                    return tz
        except OSError:
            pass
        try:
            if tz := _valid_timezone(Path("/etc/timezone").read_text(encoding="utf-8")):
                return tz
        except OSError:
            pass
    return "Asia/Shanghai"


def shell_command_for(executable: str) -> list[str]:
    name = PureWindowsPath(executable).name.lower().removesuffix(".exe")
    args = {
        "powershell": ("-NoProfile", "-NonInteractive", "-Command"),
        "pwsh": ("-NoProfile", "-NonInteractive", "-Command"),
        "cmd": ("/d", "/s", "/c"),
        "bash": ("--noprofile", "--norc", "-c"),
        "wsl": ("-e", "bash", "-c"),
        "zsh": ("-f", "-c"),
    }
    return [executable, *args.get(name, ("-c",))]


def _default_shell_command() -> list[str]:
    return shell_command_for("powershell.exe" if os.name == "nt" else "bash")


_SUBAGENT_DEFAULT_COMMANDS: dict[str, list[str]] = {
    "shiritaibot": [],
    "codex": ["codex"],
    "claude_code": ["claude"],
    "deepseek_harness": ["dsh"],
    "antigravity": ["agy"],
    "generic": [],
}


def _default_subagent_command(data: dict[str, Any]) -> list[str]:
    kind = data.get("kind", "codex")
    return list(_SUBAGENT_DEFAULT_COMMANDS.get(kind, []))


class ProviderConfig(Instance):
    id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,128}$")
    preset: str = Field(default_factory=legacy_preset, max_length=64)
    # systemone: TypeSafe decision models (e.g. Jev); they classify and never generate text.
    protocol: Literal[
        "chat_completions", "responses", "openai_subscription", "anthropic", "gemini", "systemone"
    ] = "chat_completions"
    base_url: str = "https://api.openai.com/v1"
    api_key: str = "env:OPENAI_API_KEY"
    timeout: int = Field(default=300, ge=5, le=1200)
    max_retries: int = Field(default=2, ge=0, le=10)
    proxy: str = ""

    @model_validator(mode="after")
    def pin_subscription_endpoint(self):
        if self.protocol == "openai_subscription":
            self.base_url = "https://api.openai.com/v1"
            self.api_key = ""
        return self

    @field_validator("proxy")
    @classmethod
    def proxy_valid(cls, value: str) -> str:
        return check_proxy(value)


SttProtocol = Literal[
    "openai_audio", "deepseek_asr", "dashscope_ws", "openai_realtime",
    "deepgram_ws", "volcengine_ws", "sherpa_onnx_ws",
]


class SttProviderConfig(Instance):
    id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,128}$")
    protocol: SttProtocol = "openai_audio"
    base_url: str = "https://api.openai.com/v1"
    api_key: str = Field(default="env:OPENAI_API_KEY", repr=False)
    model: str = "whisper-1"
    language: str = Field(default="", max_length=64)
    prompt: str = Field(default="", max_length=1000)
    extra: dict[str, JsonValue] = Field(default_factory=dict)
    timeout: int = Field(default=60, ge=5, le=300)
    proxy: str = ""
    currency: Literal["USD", "CNY"] = "USD"
    price_per_minute: float = Field(default=0, ge=0, le=100)

    @field_validator("proxy")
    @classmethod
    def proxy_valid(cls, value: str) -> str:
        return check_proxy(value)


class SttRoutesConfig(Model):
    realtime: list[str] = Field(default_factory=list)
    batch: list[str] = Field(default_factory=list)


class SttConfig(Model):
    enabled: bool = False
    providers: list[SttProviderConfig] = Field(default_factory=list)
    routes: SttRoutesConfig = Field(default_factory=SttRoutesConfig)
    language: str = Field(default="", max_length=64)
    auto_send: bool = False
    pet_default_voice: bool = True
    silence_auto_stop_ms: int = Field(default=1800, ge=0, le=10000)
    max_duration_seconds: int = Field(default=120, ge=5, le=600)
    max_audio_mb: int = Field(default=25, ge=1, le=100)
    post_polish: bool = False
    transcribe_im_voice: bool = False

    @field_validator("providers")
    @classmethod
    def unique_providers(cls, providers: list[SttProviderConfig]) -> list[SttProviderConfig]:
        if len({provider.id for provider in providers}) != len(providers):
            raise ValueError(t("stt.duplicateProvider"))
        return providers


class TtsProviderConfig(Instance):
    id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,128}$")
    protocol: Literal["openai_speech", "deepseek_tts"] = "openai_speech"
    base_url: str = "https://api.openai.com/v1"
    api_key: str = Field(default="env:OPENAI_API_KEY", repr=False)
    model: str = "gpt-4o-mini-tts"
    voice: str = Field(default="alloy", min_length=1, max_length=128)
    speed: float = Field(default=1, ge=0.25, le=4)
    timeout: int = Field(default=45, ge=5, le=120)
    proxy: str = ""

    @field_validator("proxy")
    @classmethod
    def proxy_valid(cls, value: str) -> str:
        return check_proxy(value)


class TtsConfig(Model):
    enabled: bool = False
    providers: list[TtsProviderConfig] = Field(default_factory=list)
    route: list[str] = Field(default_factory=list)
    auto_play: Literal["off", "voice", "all"] = "off"

    @field_validator("providers")
    @classmethod
    def unique_providers(cls, providers: list[TtsProviderConfig]) -> list[TtsProviderConfig]:
        if len({provider.id for provider in providers}) != len(providers):
            raise ValueError(t("stt.duplicateProvider"))
        return providers


class ModelConfig(Instance, TokenPrices):
    id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,128}$")
    provider: str
    model: str
    max_output: int = Field(default=16384, ge=64, le=512000)
    reasoning_effort: Annotated[str, StringConstraints(strip_whitespace=True)] = ""
    max_context: int = Field(default=0, ge=0, le=10000000)
    # Anthropic prompt-cache lifetime; empty keeps the provider default (5 minutes).
    cache_ttl: Literal["", "5m", "1h"] = "1h"
    # embedding models only serve the embedding route; dims 0 keeps the model default.
    kind: Literal["text", "embedding"] = "text"
    dims: int = Field(default=0, ge=0, le=16384)
    modalities: list[Literal["text", "image", "audio", "video"]] = Field(
        default_factory=lambda data: (
            ["text"] if data.get("kind") == "embedding" else ["text", "image"]
        ),
        min_length=1,
    )
    extra_body: dict[str, JsonValue] = Field(default_factory=dict)
    # A legacy all-zero price is unset. Explicit manual zeroes remain unpriced.
    currency: Literal["USD", "CNY"] = "USD"
    price_offpeak: TokenPrices | None = None
    price_auto: bool = Field(
        default_factory=lambda data: not any(
            data.get(key) for key in ("price_input", "price_cached", "price_output", "price_offpeak")
        )
    )
    _tariff: Tariff | None = PrivateAttr(default=None)

    def with_pricing(self, provider: ProviderConfig, book: PriceBook = BUILTIN) -> ModelConfig:
        if not self.price_auto:
            # Explicit prices, including custom peak/off-peak pairs, belong to the user.
            return self
        tariff = lookup(provider, self.model, book)
        fields = (
            tariff.fields(self.currency)
            if tariff
            else {**TokenPrices().model_dump(), "price_offpeak": None}
        )
        model = self.model_copy(update=fields)
        model._tariff = tariff
        return model

    @property
    def display_name(self) -> str:
        return f"{self.provider}/{self.model or self.id}"

    @field_validator("extra_body", mode="before")
    @classmethod
    def parse_extra_body(cls, value):
        # The editor and TOML storage may use JSON text (TOML has no null).
        if isinstance(value, str):
            value = json.loads(value)
        if not isinstance(value, dict):
            raise ValueError("custom request parameters must be a JSON object")
        json.dumps(value, allow_nan=False)
        if "stream" in value and not isinstance(value["stream"], bool):
            raise ValueError("stream must be a boolean")
        if value.keys() & {
            "model",
            "messages",
            "input",
            "instructions",
            "system",
            "contents",
            "systemInstruction",
            "tools",
        }:
            raise ValueError(
                "custom parameters cannot replace model, conversation or tool definitions"
            )
        return value

    @model_validator(mode="after")
    def context_valid(self) -> ModelConfig:
        if self.kind == "embedding" and self.extra_body.get("stream"):
            raise ValueError("embedding requests do not support streaming")
        if self.max_context and self.max_context <= self.max_output:
            raise ValueError("max_context must exceed max_output, or be 0 for unspecified")
        return self


class AdapterConfig(Instance):
    type: Literal["onebot11", "feishu", "qq_official"] | Annotated[
        str, Field(pattern=r"^ext_[a-z][a-z0-9_]{0,58}$")
    ] = "onebot11"

    @property
    def extension(self) -> bool:
        return self.type.startswith("ext_")

    url: str = "ws://127.0.0.1:3001"
    token: str = ""
    self_id: str = ""
    owner_id: str = ""
    _legacy_access: AccessRules | None = PrivateAttr(default=None)
    # Relaunch the protocol backend (e.g. NapCat) when it stays unreachable because the
    # process itself disappeared. One argv element per entry; empty disables it.
    auto_start: list[str] = Field(default_factory=list)
    auto_start_after: int = Field(default=60, ge=5, le=3600)
    app_id: str = Field(default="", max_length=64)
    qq_sandbox: bool = False
    qq_transport: Literal["websocket", "webhook"] = "websocket"
    qq_group_management: bool = False
    qq_group_reply_limit: Literal[5, 50] = 5
    qq_markdown: bool = False
    qq_input_notify: bool = False
    qq_stream: bool = False
    app_secret: str = Field(default="", max_length=10000, repr=False)
    domain: Literal["feishu", "lark"] = "feishu"
    wake_keywords: list[str] = Field(default_factory=lambda: ["ShiritaiBot"])  # i18n: ok
    feishu_group_context: bool = False
    memory_profile: ProfileId = "feishu"

    @model_validator(mode="wrap")
    @classmethod
    def read_legacy_adapter(cls, value, handler: ModelWrapValidatorHandler[AdapterConfig]) -> AdapterConfig:
        if not isinstance(value, dict):
            return handler(value)
        data = dict(value)
        data.pop("app_secret_configured", None)
        legacy = {key: data.pop(key) for key in AccessRules.model_fields if key in data}
        adapter = handler(data)
        if legacy:
            adapter._legacy_access = AccessRules.model_validate(legacy).for_binding(adapter)
        return adapter

    @property
    def legacy_access(self) -> AccessRules | None:
        return self._legacy_access

    @field_validator("wake_keywords")
    @classmethod
    def adapter_keywords(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(word.strip() for word in value if word.strip()))

    @model_validator(mode="after")
    def platform_ids(self) -> AdapterConfig:
        if self.type == "feishu":
            if self.app_id and not re.fullmatch(r"cli_[A-Za-z0-9]+", self.app_id):
                raise ValueError(t("config.feishuAppId"))
            if self.owner_id and not re.fullmatch(r"ou_[A-Za-z0-9]+", self.owner_id):
                raise ValueError(t("config.feishuOwner"))
        if self.type == "qq_official":
            if self.app_id and not re.fullmatch(r"[0-9]+", self.app_id):
                raise ValueError(t("config.qqAppIdDigits"))
            if self.enabled and not self.app_id:
                raise ValueError(t("config.qqAppIdRequired"))
            # 新版 QQ 开放平台已废弃「沙箱群」配置，沙箱域名只会让群事件永远收不到。
            # 该开关留着只会误导用户，因此在官方通道上强制关闭（正式域名的接口用法一致）。
            if self.qq_sandbox:
                self.qq_sandbox = False
            if self.owner_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.owner_id):
                raise ValueError(t("config.qqOpenId"))
        return self

    @property
    def feishu_binding(self) -> str:
        return f"{self.domain}.{self.app_id}"

    def session(self, user_or_group: str, *, group: bool = False) -> str:
        target = user_or_group
        if self.type == "feishu":
            target = f"{self.feishu_binding}/{target}"
        elif self.type == "qq_official":
            target = f"qqofficial.{self.app_id}/{target}"
        elif self.extension:
            target = f"{self.type}/{target}"
        kind = "group" if group else "private"
        return f"{kind}:{self.id}:{target}"

    def owner_session(self) -> str:
        return self.session(self.owner_id)

    @field_validator("auto_start")
    @classmethod
    def auto_start_valid(cls, value: list[str]) -> list[str]:
        value = [item.strip() for item in value if item.strip()]
        if any(len(item) > 1000 for item in value):
            raise ValueError(t("config.autoStartArg"))
        return value


CLAUDE_TOOL = re.compile(r"^[A-Za-z][\w.-]*(\(.*\))?$")
DSH_PRESET = re.compile(r"^[A-Za-z][\w.-]*$")


class SubagentConfig(Instance):
    kind: Literal[
        "shiritaibot", "codex", "claude_code", "deepseek_harness", "antigravity", "generic"
    ] = "codex"
    native_tools: list[str] = Field(default_factory=list)
    native_skills: list[str] = Field(default_factory=list)
    native_manual_approval: bool = False
    instructions: str = Field(default="", max_length=16000)
    command: list[str] = Field(default_factory=_default_subagent_command)
    model: str = ""
    proxy: str = ""
    antigravity_mode: Literal["", "accept-edits", "auto", "plan"] = ""
    # Codex (codex exec) mirrors config.toml: sandbox_mode and
    # sandbox_workspace_write.network_access. Exec mode never asks for approval.
    sandbox: Literal["read-only", "workspace-write", "danger-full-access"] = "workspace-write"
    network_access: bool = False
    # Claude Code (claude -p) mirrors settings.json permissions: defaultMode, allow, deny.
    # Print mode has nobody to answer prompts, so anything not allowed here is denied.
    permission_mode: Literal[
        "default", "acceptEdits", "auto", "dontAsk", "plan", "bypassPermissions"
    ] = "acceptEdits"
    # Built-in tool set (--tools); empty keeps the CLI default set.
    tools: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=lambda: ["Bash", "WebFetch", "WebSearch"])
    disallowed_tools: list[str] = Field(default_factory=list)
    # DeepSeek Harness (dsh --profile headless): a configured permission preset bundling
    # sandbox mode and approval policy. Headless has no approval answerer, so "ask" fails
    # closed as unavailable; "never" rejects up front and tells the model not to escalate.
    permission_preset: str = "workspace-write"
    approval_policy: Literal["ask", "never"] = "never"
    # All: extra directories the agent may use (writable for Codex / dsh workspace-write).
    add_dirs: list[str] = Field(default_factory=list)

    @field_validator("proxy")
    @classmethod
    def proxy_valid(cls, value: str) -> str:
        return check_proxy(value)

    @model_validator(mode="before")
    @classmethod
    def legacy_fields(cls, data):
        if isinstance(data, dict) and "timeout" in data:
            data = {key: value for key, value in data.items() if key != "timeout"}
        # Old files used permission = read_only | edit; edit maps onto the new defaults.
        if isinstance(data, dict) and "permission" in data:
            data = dict(data)
            if data.pop("permission") == "read_only":
                data.setdefault("sandbox", "read-only")
                data.setdefault("permission_mode", "dontAsk")
                data.setdefault("tools", ["Read", "Glob", "Grep"])
                data.setdefault("allowed_tools", [])
        return data

    @field_validator("tools", "allowed_tools", "disallowed_tools")
    @classmethod
    def tool_names(cls, value: list[str]) -> list[str]:
        value = list(dict.fromkeys(item.strip() for item in value if item.strip()))
        if any(not CLAUDE_TOOL.fullmatch(item) for item in value):
            raise ValueError("tool rules look like Bash, Edit or Bash(git *)")
        return value

    @field_validator("permission_preset")
    @classmethod
    def preset_name(cls, value: str) -> str:
        value = value.strip()
        if not DSH_PRESET.fullmatch(value) or value == "custom":
            raise ValueError("permission_preset must name a configured dsh preset")
        return value

    @field_validator("add_dirs")
    @classmethod
    def absolute_dirs(cls, value: list[str]) -> list[str]:
        value = list(dict.fromkeys(item.strip() for item in value if item.strip()))
        if any(not os.path.isabs(os.path.expanduser(item)) for item in value):
            raise ValueError("add_dirs must be absolute paths")
        return [os.path.expanduser(item) for item in value]


class PluginConfig(Instance):
    enabled: bool = False
    settings: dict = Field(default_factory=dict)


SKILL_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")


class SkillsConfig(Model):
    enabled: bool = True
    # List installed skills (name + description) in the Agent system prompt.
    inject: bool = True
    disabled: list[str] = Field(default_factory=list)

    @field_validator("disabled")
    @classmethod
    def names_valid(cls, value: list[str]) -> list[str]:
        value = list(dict.fromkeys(item.strip() for item in value if item.strip()))
        if any(not SKILL_NAME.fullmatch(item) for item in value):
            raise ValueError("skill names use lowercase letters, digits and hyphens")
        return value


class McpServerConfig(Instance):
    enabled: bool = False
    transport: Literal["stdio", "http"] = "stdio"
    # stdio: argv of the server process; env values may be env:/secret: references.
    command: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    cwd: str = ""
    # http: Streamable HTTP endpoint; header values may be env:/secret: references.
    url: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    timeout: int = Field(default=60, ge=5, le=600)
    # Security level of every tool from this server, unless overridden per tool.
    risk: ToolRisk = "sensitive"
    tool_risks: dict[str, ToolRisk] = Field(default_factory=dict)
    # Tools hidden from the model, by their original MCP name.
    disabled_tools: list[str] = Field(default_factory=list)
    audience: Literal["owner_only", "all_agent"] = "owner_only"
    stateless: bool = False

    @property
    def public_tools(self) -> bool:
        return (
            self.audience == "all_agent"
            and self.stateless
            and self.transport == "http"
            and not self.headers
            and not (urlsplit(self.url).query or urlsplit(self.url).fragment)
        )

    @field_validator("env", "headers", "tool_risks", mode="before")
    @classmethod
    def parse_mapping(cls, value):
        # The JSON editor sends text; TOML stores the table directly.
        if isinstance(value, str):
            value = json.loads(value) if value.strip() else {}
        if not isinstance(value, dict) or any(
            not isinstance(k, str) or not isinstance(v, str) for k, v in value.items()
        ):
            raise ValueError("env, headers and tool_risks must map strings to strings")
        return value

    @field_validator("cwd")
    @classmethod
    def cwd_absolute(cls, value: str) -> str:
        value = os.path.expanduser(value.strip())
        if value and not os.path.isabs(value):
            raise ValueError("cwd must be an absolute path")
        return value

    @model_validator(mode="after")
    def transport_valid(self) -> McpServerConfig:
        if self.transport == "http" and self.enabled:
            url = urlsplit(self.url)
            if url.scheme not in {"http", "https"} or not url.hostname or "@" in self.url:
                raise ValueError(
                    t("config.mcpUrl", id=self.id)
                )
        if self.transport == "stdio" and self.enabled and not self.command:
            raise ValueError(t("config.mcpCommand", id=self.id))
        return self


class PersonaConfig(Instance):
    name: str = Field(min_length=1, max_length=100)
    prompt: str = Field(min_length=1)

    @field_validator("id")
    @classmethod
    def reserved_id(cls, value: str) -> str:
        if value == "default":
            raise ValueError("default is reserved for the default persona")
        return value


class ContextConfig(Model):
    deferred_tools: bool = True
    deferred_tools_threshold: int = Field(default=16, ge=0)
    strategy: Literal["compress", "discard"] = "compress"
    max_turns: int = Field(default=0, ge=0, le=10000)
    compression_model: str = ""
    compression_tool_chars: int = Field(default=4000, ge=0, le=1000000)
    # Tool results longer than this are saved as artifacts; the model sees head and tail.
    tool_inline_chars: int = Field(default=8000, ge=2000, le=100000)
    compression_failure: Literal["discard", "error"] = "discard"
    keep_recent_turns: int = Field(default=10, ge=0, le=9999)
    # Owner chats: quote older messages a turn seems to refer to (memory/history.py).
    history_hint: bool = True

    @model_validator(mode="after")
    def retention(self) -> ContextConfig:
        if self.max_turns > 0 and self.keep_recent_turns >= self.max_turns:
            raise ValueError("keep_recent_turns must be less than max_turns")
        return self


class MemoryProfile(Model):
    name: str = Field(min_length=1, max_length=80)
    audience: Literal["personal", "shared"] = "personal"


BUILTIN_MEMORY_PROFILES = {
    "default": MemoryProfile(name="默认记忆库"),  # i18n: ok
    "feishu": MemoryProfile(name="飞书记忆库"),  # i18n: ok
}


class MemoryConfig(Model):
    auto_provision_user_bank: bool = False
    profiles: dict[ProfileId, MemoryProfile] = Field(default_factory=dict)
    sessions: dict[str, ProfileId] = Field(default_factory=dict)

    def profile(self, profile_id: str) -> MemoryProfile | None:
        return self.profiles.get(profile_id) or BUILTIN_MEMORY_PROFILES.get(profile_id)

    # Long-term memory recall for owner Agent sessions and Proactive loops.
    inject: bool = True
    inject_chars: int = Field(default=1500, ge=200, le=20000)
    chat_inject_chars: int = Field(default=500, ge=0, le=20000)
    # Automatic extraction from owner private chats and handled Proactive events.
    extract: bool = True
    extract_messages: int = Field(default=20, ge=2, le=200)
    extract_idle_minutes: int = Field(default=10, ge=1, le=1440)


class VisionConfig(Model):
    # Models without image input read captions from the vision route; off means placeholders.
    caption: bool = True
    # Image-capable models receive only the most recent images; older ones fall back to text.
    max_images: int = Field(default=8, ge=0, le=20)


MEME_CATEGORY = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


class MemeCategory(Model):
    name: str = Field(pattern=MEME_CATEGORY.pattern)
    description: str = Field(default="", max_length=200)


def meme_description(category: MemeCategory) -> str:
    """A category's description for the model and WebUI; shipped defaults that were never
    edited follow the bot language."""
    defaults = {item.name: item.description for item in default_meme_categories()}
    if category.description and category.description == defaults.get(category.name):
        return t(f"memes.defaultCategories.{category.name}")
    return category.description


def default_meme_categories() -> list[MemeCategory]:
    return [
        MemeCategory(name=name, description=description)
        for name, description in (
            ("happy", "开心、得意、庆祝、哈哈大笑"),  # i18n: ok
            ("sad", "难过、委屈、哭泣、心碎"),  # i18n: ok
            ("angry", "生气、不满、抓狂、怒了"),  # i18n: ok
            ("think", "思考、疑惑、琢磨、让我想想"),  # i18n: ok
            ("surprised", "震惊、意外、目瞪口呆"),  # i18n: ok
            ("shy", "害羞、不好意思、脸红、捂脸"),  # i18n: ok
            ("love", "喜欢、比心、贴贴、抱抱"),  # i18n: ok
            ("tired", "累了、困、摆烂、无语、躺平"),  # i18n: ok
            ("smug", "调皮、坏笑、嘲讽、阴阳怪气"),  # i18n: ok
            ("greet", "打招呼、谢谢、好的、晚安等日常回应"),  # i18n: ok
        )
    ]


class MemeConfig(Model):
    enabled: bool = False
    # Data core: the stored library; automatic collection stops at this size.
    capacity: int = Field(default=300, ge=1, le=10000)
    categories: list[MemeCategory] = Field(
        default_factory=default_meme_categories, min_length=1, max_length=30
    )
    # Hooker: stickers other group members send, at a rate falling as the library fills.
    collect: bool = True
    collect_rate: float = Field(default=0.3, ge=0, le=1)
    stickers_only: bool = True
    # Collected stickers must suit the default persona (decision model, else text model).
    persona_check: bool = True
    fit_threshold: float = Field(default=0.6, ge=0, le=1)
    # Injector: usage instructions in the system prompt; markers beyond this are dropped.
    inject: bool = True
    max_per_reply: int = Field(default=2, ge=1, le=10)

    @field_validator("categories")
    @classmethod
    def unique_categories(cls, value: list[MemeCategory]) -> list[MemeCategory]:
        if len({c.name for c in value}) != len(value):
            raise ValueError("duplicate meme category")
        return value


class KnowledgeLibrary(Model):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class KnowledgeConfig(Model):
    libraries: dict[ProfileId, KnowledgeLibrary] = Field(default_factory=dict)
    sessions: dict[str, ProfileId] = Field(default_factory=dict)
    # Tools for the owner's Agent sessions; nothing happens until documents are added.
    enabled: bool = True
    # Also offer read-only search in Chat sessions, including other people and groups.
    chat: bool = False
    # Applied when a document is imported; existing documents keep their chunks.
    chunk_chars: int = Field(default=600, ge=200, le=2000)
    chunk_overlap: int = Field(default=80, ge=0, le=500)
    max_file_mb: int = Field(default=20, ge=1, le=100)

    @model_validator(mode="after")
    def valid_configuration(self):
        if self.chunk_overlap * 2 > self.chunk_chars:
            raise ValueError("chunk_overlap must be at most half of chunk_chars")
        if self.libraries.keys() & {"default", "disabled"}:
            raise ValueError(t("config.libraryReserved"))
        for session, library in self.sessions.items():
            if not MAIN_SESSION.fullmatch(session):
                raise ValueError(t("config.libraryBindingInvalid", session=session))
            if library not in {"default", "disabled"} and library not in self.libraries:
                raise ValueError(t("config.libraryUnknown", session=session, library=library))
        return self

    def library_for(self, session: str, *, owner: bool = False) -> str | None:
        library = self.sessions.get(session, "default" if owner else None)
        return library if self.enabled and library != "disabled" else None


class HeartflowConfig(Model):
    activity: float = Field(default=0.5, ge=0, le=1)
    focus_seconds: int = Field(default=150, ge=0, le=3600)
    max_streak: int = Field(default=3, ge=1, le=20)
    rest_seconds: int = Field(default=600, ge=1, le=86400)
    energy_curve: Literal["flat", "linear", "exponential"] = "exponential"
    energy_recovery_minutes: int = Field(default=45, ge=1, le=1440)
    debounce_seconds: float = Field(default=4, ge=0.1, le=12)
    min_judge_interval: int = Field(default=20, ge=1, le=3600)
    developer: bool = False


class GroupContextConfig(Model):
    enabled: bool = True
    # 0 disables verbatim messages; gap summaries and queries are independent.
    inject_messages: int = Field(default=20, ge=0, le=200)
    inject_chars: int = Field(default=4000, ge=200, le=100000)
    summarize_gap: bool = True
    summary_max_tokens: int = Field(default=400, ge=100, le=2000)
    query_tool: bool = True
    # Prepend the speaker's identity to the triggering group message even when history
    # injection is off; without it the model cannot tell which member is talking now.
    identify_sender: bool = True
    # Passive participation: sometimes chime in on chatter that never addressed the Bot.
    interject_mode: Literal["off", "simple", "heartflow"] = "off"
    heartflow: HeartflowConfig = Field(default_factory=HeartflowConfig)
    interject_probability: float = Field(default=0.02, ge=0, le=1)
    interject_cooldown: int = Field(default=900, ge=60, le=86400)
    interject_max_per_hour: int = Field(default=4, ge=1, le=60)

    @model_validator(mode="before")
    @classmethod
    def migrate_interject(cls, data):
        if isinstance(data, dict) and "interject" in data:
            data = data.copy()
            old = data.pop("interject")
            if "interject_mode" not in data:
                data["interject_mode"] = (
                    "simple" if TypeAdapter(bool).validate_python(old) else "off"
                )
        return data


ToolPermission = Literal["deny", "manual", "auto", "allow"]
PermissionPreset = Literal["strict", "balanced", "autonomous", "full_access"]

PERMISSION_PRESETS: dict[PermissionPreset, dict[ToolRisk, ToolPermission]] = {
    "strict": {
        "safe": "allow",
        "normal": "manual",
        "sensitive": "manual",
        "dangerous": "manual",
    },
    "balanced": {
        "safe": "allow",
        "normal": "allow",
        "sensitive": "auto",
        "dangerous": "manual",
    },
    "autonomous": {
        "safe": "allow",
        "normal": "allow",
        "sensitive": "auto",
        "dangerous": "auto",
    },
    "full_access": {
        "safe": "allow",
        "normal": "allow",
        "sensitive": "allow",
        "dangerous": "allow",
    },
}

# Accepted for legacy config files and /tools preset aliases.
LEGACY_PERMISSION_PRESETS: dict[str, dict[ToolRisk, ToolPermission]] = {
    "all_manual": {
        "safe": "manual",
        "normal": "manual",
        "sensitive": "manual",
        "dangerous": "manual",
    },
    "safe_manual": PERMISSION_PRESETS["strict"],
    "safe_auto": {
        "safe": "allow",
        "normal": "auto",
        "sensitive": "auto",
        "dangerous": "auto",
    },
}


def preset_risks(name: str) -> dict[ToolRisk, ToolPermission] | None:
    matrix = PERMISSION_PRESETS.get(cast(PermissionPreset, name)) or LEGACY_PERMISSION_PRESETS.get(name)
    return dict(matrix) if matrix is not None else None


class RiskPolicy(Model):
    safe: ToolPermission = "allow"
    normal: ToolPermission = "allow"
    sensitive: ToolPermission = "auto"
    dangerous: ToolPermission = "manual"

    def for_risk(self, risk: str) -> ToolPermission:
        if risk in {"safe", "normal", "sensitive", "dangerous"}:
            return getattr(self, risk)
        return self.dangerous


class PolicyRule(Model):
    """声明式细粒度权限规则（支持按工具、分组、动作前缀或只读属性匹配）。"""

    id: str = Field(min_length=1, max_length=64)
    effect: ToolPermission
    tool: str = Field(default="", max_length=100)
    category: str = Field(default="", max_length=100)
    action_prefix: str = Field(default="", max_length=120)
    read_only: bool | None = None
    note: str = Field(default="", max_length=200)

    @model_validator(mode="after")
    def has_matcher(self) -> PolicyRule:
        if not (self.tool or self.category or self.action_prefix or self.read_only is not None):
            raise ValueError("policy rule requires at least one matcher")
        return self


class ToolPolicy(Model):
    # 旧版四档 allow 只免风险审批。新版保存的授权带版本号，重启后可继续使用。
    access_version: Literal[2] = 2
    risks: RiskPolicy = Field(default_factory=RiskPolicy)
    # 按工具分组（如 qq、watch、plugin:github、mcp:notion 或 mcp）覆写策略。
    categories: dict[str, ToolPermission] = Field(default_factory=dict)
    tools: dict[str, ToolPermission] = Field(default_factory=dict)
    # 细粒度规则（优先级高于 tools/categories/risks，且 deny 规则恒优先）。
    rules: list[PolicyRule] = Field(default_factory=list, max_length=100)

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_policy(cls, data):
        if not isinstance(data, dict):
            return data
        data = dict(data)
        data.pop("guard_destructive", None)
        preset = data.pop("preset", None)
        if "risks" not in data and isinstance(preset, str):
            mapped = preset_risks(preset)
            if mapped is None:
                raise ValueError(f"unknown permission preset: {preset}")
            data["risks"] = mapped
        return data

    def matched_preset(self) -> PermissionPreset | None:
        current = self.risks.model_dump()
        for name, matrix in PERMISSION_PRESETS.items():
            if current == matrix:
                return name
        return None

    @property
    def full_access(self) -> bool:
        """沿用预设的四档风险矩阵，兼容旧配置、会话覆盖及后台快照。"""
        return not (self.tools or self.categories or self.rules) and all(
            self.risks.for_risk(level) == permission
            for level, permission in PERMISSION_PRESETS["full_access"].items()
        )

    def upgrade_legacy_access(self) -> bool:
        """仅在读取旧存档时调用，绝不把旧的四档免审解释为新版完全放行。"""
        if "access_version" in self.model_fields_set or self.matched_preset() != "full_access":
            return False
        self.risks = RiskPolicy.model_validate(PERMISSION_PRESETS["autonomous"])
        # 清除可跳过自动审批的授权，保留明确拒绝、审批要求、会话模式和工作区隔离。
        self.tools = {name: value for name, value in self.tools.items() if value != "allow"}
        self.categories = {name: value for name, value in self.categories.items() if value != "allow"}
        self.rules = [rule for rule in self.rules if rule.effect != "allow"]
        self.access_version = 2
        return True


CollaborationParadigm = Literal["pragmatism", "resurrection"]
UserRole = Literal["owner", "admin", "maintainer", "member", "guest"]
EditableRole = Literal["admin", "maintainer", "member", "guest"]
TierId = UserRole | Literal["trusted", "standard"]
ROLE_ALIASES = {"trusted": "maintainer", "standard": "member"}

# Each tuple is a set of alternative audiences. Explicit grants take precedence.
MANAGERS = ("owner", "admin", "maintainer")
DEFAULT_TOOL_AUDIENCES = {
    "job": ("private", "team_manager"),
    "subagent": ("private", "team_manager"),
    "subagent_cli": ("private",),
    "shell": MANAGERS,
    "memory_resolve": MANAGERS,
    "memory_forget": (*MANAGERS, "personal_memory"),
    "team_send": ("owner", "collaborative"),
}
DEFAULT_CATEGORY_AUDIENCES = {"subagent": MANAGERS}


class CollaborationConfig(Model):
    boundaries: dict[str, Literal["isolated", "collaborative"]] = Field(default_factory=dict)
    paradigm: CollaborationParadigm = "pragmatism"
    member_roles: list[Literal["admin", "maintainer", "member"]] = Field(
        default_factory=lambda: ["admin", "maintainer", "member"]
    )
    include_enabled_groups: bool = False
    unified_memory_profile: ProfileId = "default"
    unified_knowledge_library: ProfileId = "default"


class SessionPolicy(ToolPolicy):
    collaboration: Literal["inherit", "collaborative", "isolated"] = "inherit"
    mode: Literal["agent", "chat"] = "agent"
    shell_workspace_isolation: bool = False


class Policy(Model):
    execution_presets: dict[Literal["strict", "balanced", "autonomous"], ToolPolicy] = Field(default_factory=dict)
    owner_default: SessionPolicy = Field(default_factory=SessionPolicy)
    private_default: SessionPolicy = Field(default_factory=lambda: SessionPolicy(mode="chat"))
    group_default: SessionPolicy = Field(default_factory=lambda: SessionPolicy(mode="chat"))
    sessions: dict[str, SessionPolicy] = Field(default_factory=dict)
    proactive_default: ToolPolicy = Field(default_factory=ToolPolicy)
    # Accepted for old configuration files; migrated into routes["approval"] on load.
    approval_model: str = Field(default="", exclude=True)
    denied_tools: list[str] = Field(default_factory=list)
    # All matching scope restrictions intersect; there is no scope grant override.
    scope_tools: dict[str, list[str]] = Field(default_factory=dict)
    approval_timeout: int = Field(default=600, ge=1, le=3600)
    # Jev in the approval route: a verdict counts only at these probabilities. A denial or
    # an unsure verdict either stops the call or hands over to the route's text models.
    approval_allow_threshold: float = Field(default=0.8, ge=0.5, le=1)
    approval_deny_threshold: float = Field(default=0.9, ge=0.5, le=1)
    approval_on_deny: Literal["deny", "fallback"] = "fallback"
    approval_on_unsure: Literal["deny", "fallback"] = "fallback"
    # Accepted for old configuration files; Shell now follows per-tool permissions.
    shell_enabled: bool = Field(default=False, exclude=True)
    shell_command: list[str] = Field(default_factory=_default_shell_command)
    max_steps: int = Field(default=0, ge=0, le=200)
    max_turn_seconds: int = Field(default=1200, ge=10, le=7200)
    max_context_tokens: int = Field(default=128000, ge=2000, le=2000000)
    # Accepted for old configuration files; migrated into max_context_tokens on load.
    max_context_chars: int | None = Field(default=None, exclude=True)
    dynamic_subagent: bool = True
    dynamic_subagent_model_override: bool = True
    # Merge a sender's consecutive messages before starting a turn.
    debounce_enabled: bool = True
    debounce_seconds: float = Field(default=1.5, ge=0, le=30)
    debounce_max_seconds: float = Field(default=6.0, ge=0, le=60)
    # A message ending with any of these flushes the window immediately.
    debounce_suffixes: list[str] = Field(
        default_factory=lambda: ["?", "？", "。", "!", "！"], max_length=50  # i18n: ok
    )

    @field_validator("shell_command")
    @classmethod
    def use_default_shell_arguments(cls, value: list[str]) -> list[str]:
        if not value or not value[0].strip():
            return _default_shell_command()
        return shell_command_for(value[0])

    @model_validator(mode="before")
    @classmethod
    def migrate_context_budget(cls, value):
        if isinstance(value, dict) and "max_context_tokens" not in value and "max_context_chars" in value:
            raw = value.get("max_context_chars")
            if isinstance(raw, (int, float)) and raw > 0:
                value = {
                    **value,
                    "max_context_tokens": max(2000, min(2000000, round(raw / 3))),
                }
        return value

    @model_validator(mode="after")
    def debounce_valid(self) -> Policy:
        if self.debounce_max_seconds < self.debounce_seconds:
            raise ValueError("debounce_max_seconds must be at least debounce_seconds")
        return self

    @field_validator("execution_presets")
    @classmethod
    def check_execution_presets(cls, presets):
        if any(profile.full_access for profile in presets.values()):
            raise ValueError("Full access must be selected explicitly")
        return presets

    def execution_preset(self, name: str) -> ToolPolicy | None:
        for key, profile in self.execution_presets.items():
            if name == key:
                return profile.model_copy(deep=True)
        if risks := preset_risks(name):
            return ToolPolicy(risks=RiskPolicy.model_validate(risks))
        return None

    def execution_preset_name(self, profile: ToolPolicy) -> str:
        if profile.full_access:
            return "full_access"
        for name in ("strict", "balanced", "autonomous"):
            candidate = self.execution_preset(name)
            if candidate and all(
                getattr(profile, field) == getattr(candidate, field)
                for field in ("risks", "categories", "tools", "rules")
            ):
                return name
        return "custom"

    @field_validator("debounce_suffixes")
    @classmethod
    def debounce_suffixes_valid(cls, value: list[str]) -> list[str]:
        value = list(dict.fromkeys(item.strip() for item in value if item.strip()))
        if any(len(item) > 20 for item in value):
            raise ValueError("debounce suffixes must be at most 20 characters")
        return value

    @field_validator("sessions")
    @classmethod
    def main_sessions_only(cls, value):
        if any(not MAIN_SESSION.fullmatch(key) and not re.fullmatch(r"(?:web|private|group):[^\s]{1,200}", key) for key in value):
            raise ValueError("session policies require a Main session ID")
        return value


class WatchConfig(Model):
    enabled: bool = True
    max_active_per_session: int = Field(default=20, ge=1)
    max_active_total: int = Field(default=100, ge=1)
    concurrency: int = Field(default=8, ge=1, le=100)
    max_errors: int = Field(default=5, ge=1)
    max_l2_calls_per_day: int = Field(default=24, ge=0)
    script_timeout_ms: int = Field(default=1000, ge=1, le=5000)
    script_max_steps: int = Field(default=10000, ge=1, le=100000)
    max_state_bytes: int = Field(default=32768, ge=2, le=131072)
    tool_min_intervals: dict[str, int] = Field(default_factory=lambda: {"web_search": 900})
    allow_private_http: bool = False

    @model_validator(mode="before")
    @classmethod
    def drop_obsolete_ttl(cls, data):
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if k not in {"default_ttl_days", "max_ttl_days"}}
        return data


class ProactiveConfig(Model):
    enabled: bool = False
    timezone: str = Field(default_factory=_detect_local_timezone)
    quiet_enabled: bool = False
    quiet_start: str = "23:30"
    quiet_end: str = "08:00"
    throttle_seconds: int = Field(default=600, ge=0, le=86400)

    @model_validator(mode="before")
    @classmethod
    def migrate_quiet_hours(cls, data):
        if (
            isinstance(data, dict)
            and "quiet_enabled" not in data
            and ("quiet_start" in data or "quiet_end" in data)
        ):
            start = data.get("quiet_start", cls.model_fields["quiet_start"].default)
            end = data.get("quiet_end", cls.model_fields["quiet_end"].default)
            return {**data, "quiet_enabled": start != end}
        return data

    @field_validator("timezone")
    @classmethod
    def timezone_valid(cls, value: str) -> str:
        ZoneInfo(value)
        return value

    @field_validator("quiet_start", "quiet_end")
    @classmethod
    def clock_valid(cls, value: str) -> str:
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
            raise ValueError("expected HH:MM")
        return value

    @model_validator(mode="after")
    def quiet_hours_valid(self) -> ProactiveConfig:
        if self.quiet_enabled and self.quiet_start == self.quiet_end:
            raise ValueError(t("config.quietHoursEqual"))
        return self


class EmotionConfig(Model):
    enabled: bool = False
    sensitivity: float = Field(default=0.5, ge=0, le=1)
    tone: float = Field(default=0.5, ge=0, le=1)
    initiative: float = Field(default=0.3, ge=0, le=1)
    persistence: float = Field(default=0.5, ge=0, le=1)
    developer: bool = False
    # Relative weights of the three checks; they are renormalized over whichever
    # checks actually ran, so they need not sum to 1.
    judge_weight: float = Field(default=0.6, ge=0, le=1)
    rules_weight: float = Field(default=0.25, ge=0, le=1)
    sentiment_weight: float = Field(default=0.15, ge=0, le=1)


ROUTE_KEYS = (
    "chat",
    "agent",
    "agent_chat",
    "router",
    "light",
    "memory",
    "approval",
    "embedding",
    "vision",
    "meme",
)
SESSION_ROUTE_KEYS = frozenset(ROUTE_KEYS) - {"embedding", "meme"}
# Routes whose callers can use a decision model; other candidates still serve text calls.
DECISION_ROUTES = ("router", "light", "memory", "approval", "meme")
# Protocols with an embeddings endpoint (OpenAI-compatible /embeddings or Gemini).
EMBEDDING_PROTOCOLS = ("chat_completions", "responses", "gemini")


class TavilyConfig(Model):
    api_key: str = "env:TAVILY_API_KEY"
    search_depth: Literal["basic", "advanced", "fast", "ultra-fast"] = "basic"
    topic: Literal["general", "news", "finance"] = "general"


class SerpAPIConfig(Model):
    api_key: str = "env:SERPAPI_API_KEY"
    hl: str = Field(default="", max_length=20)
    gl: str = Field(default="", max_length=10)


class DeepSeekSearchConfig(Model):
    api_key: str = "env:DEEPSEEK_API_KEY"
    need_content: bool = False
    localization: str = Field(default="", max_length=45)


class WebSearchConfig(Model):
    enabled: bool = True
    provider: Literal["tavily", "serpapi", "deepseek"] = "tavily"
    max_results: int = Field(default=5, ge=1, le=10)
    timeout: int = Field(default=30, ge=5, le=120)
    tavily: TavilyConfig = Field(default_factory=TavilyConfig)
    serpapi: SerpAPIConfig = Field(default_factory=SerpAPIConfig)
    deepseek: DeepSeekSearchConfig = Field(default_factory=DeepSeekSearchConfig)


class HelpMenuSection(Model):
    id: str = Field(pattern=r"^(builtin|plugin):[A-Za-z0-9_-]{1,64}$")
    visible: bool = True


class DmQuota(Model):
    # New quota editor fields. ``max_*`` remain for backwards-compatible configs.
    limit_kind: Literal["unlimited", "tokens", "turns", "cost"] = "tokens"
    limit_period: Literal["day", "week", "month"] = "day"
    limit_value: float = Field(default=0, ge=0)
    max_sessions: int = Field(default=5, ge=0, le=1000)
    max_requests_per_minute: int = Field(default=10, ge=0)
    max_requests_per_day: int = Field(default=200, ge=0)
    max_tokens_per_day: int = Field(default=500_000, ge=0)
    max_concurrent_turns: int = Field(default=1, ge=0, le=32)
    max_routines: int = Field(default=10, ge=0, le=1000)


class UserTierConfig(Model):
    policy: SessionPolicy | None = None
    allowed_models: list[str] = Field(default_factory=list)
    allow_goal: bool = False
    personal_memory: bool = True
    quota: DmQuota = Field(default_factory=DmQuota)


class RuntimeLimits(Model):
    subagent_concurrency: int = Field(default=3, ge=1)
    subagent_capacity: int = Field(default=20, ge=1)
    session_queue: int = Field(default=20, ge=1)
    tool_repeats: int = Field(default=5, ge=1)
    goal_continuations: int = Field(default=8, ge=1)
    tool_timeout_seconds: int = Field(default=60, ge=1)
    routine_retention_days: int = Field(default=30, ge=1)
    routine_batch_size: int = Field(default=10000, ge=1)
    web_history: int = Field(default=200, ge=1)
    web_attachments: int = Field(default=20, ge=1)
    web_attachment_mb: int = Field(default=250, ge=1)
    group_messages: int = Field(default=2000, ge=1)
    short_term_days: int = Field(default=7, ge=1)
    short_term_candidates: int = Field(default=200, ge=1)
    memory_search_results: int = Field(default=50, ge=1)
    knowledge_search_results: int = Field(default=20, ge=1)
    directory_entries: int = Field(default=100, ge=1)


class Settings(Model):
    collaboration: CollaborationConfig = Field(default_factory=CollaborationConfig)
    role_grants: dict[EditableRole, dict[str, bool]] = Field(default_factory=dict)
    limits: RuntimeLimits = Field(default_factory=RuntimeLimits)
    providers: list[ProviderConfig] = Field(default_factory=list)
    models: list[ModelConfig] = Field(default_factory=list)
    pricing_updates: bool = False
    # chat: Chat 默认；agent: Agent Work（长程任务，含 Main/Proactive Loop）；
    # agent_chat: Agent 模式日常对话；router: Work/Chat 分流；light: 主动事件分诊；
    # memory: 记忆抽取与判断（空则用 light）；approval: 工具自动审批（空则用 light）；
    # embedding: 记忆、表情与知识库向量；vision: 为不支持图像输入的模型转述图片；
    # meme: 表情转述（多模态文本模型）与表情分类判断（决策模型）。
    routes: dict[str, list[str]] = Field(default_factory=lambda: {k: [] for k in ROUTE_KEYS})
    session_routes: dict[str, dict[str, list[str]]] = Field(default_factory=dict)
    web_input_prediction: bool = False
    # When off, every Agent-mode turn uses the Agent Work route.
    agent_split: bool = False
    agent_chat_handoff: bool = False
    adapters: list[AdapterConfig] = Field(default_factory=list)
    access: AccessControl = Field(default_factory=AccessControl)
    dm_access: DmAccessConfig = Field(default_factory=DmAccessConfig)
    tiers: dict[TierId, UserTierConfig] = Field(default_factory=dict)
    public_personas: list[str] = Field(default_factory=list)
    subagents: list[SubagentConfig] = Field(default_factory=list)
    plugins: list[PluginConfig] = Field(default_factory=list)
    skills: SkillsConfig = Field(default_factory=SkillsConfig)
    mcp_servers: list[McpServerConfig] = Field(default_factory=list)
    policy: Policy = Field(default_factory=Policy)
    watch: WatchConfig = Field(default_factory=WatchConfig)
    proactive: ProactiveConfig = Field(default_factory=ProactiveConfig)
    stt: SttConfig = Field(default_factory=SttConfig)
    tts: TtsConfig = Field(default_factory=TtsConfig)
    web_search: WebSearchConfig = Field(default_factory=WebSearchConfig)
    concurrency: int = Field(default=4, ge=1, le=32)
    # Bot language for sessions without a /lang override (docs/I18N.md).
    locale: Locale = DEFAULT_LOCALE
    persona: str = zh_prompts.DEFAULT_PERSONA
    work_prompt: str = Field(default="", max_length=16000)
    personas: list[PersonaConfig] = Field(default_factory=list)
    default_persona: str = ""
    assistant_name: str = Field(default="ShiritaiBot", min_length=1, max_length=100)
    owner_name: str = Field(default=zh_prompts.DEFAULT_OWNER_NAME, min_length=1, max_length=100)
    wake_keywords: list[str] = Field(default_factory=list)
    # contains: 消息中任意位置出现关键词即唤起；prefix: 仅句首出现时唤起。
    wake_keyword_mode: Literal["contains", "prefix"] = "contains"
    group_command_require_wake: bool = False
    private_require_keyword: bool = False
    onebot_forward_long_messages: bool = False
    onebot_forward_threshold: int = Field(default=1000, ge=1)
    segmented_replies: bool = False
    reply_segment_threshold: int = Field(default=5, ge=3)
    reply_separators: str = Field(default=r"，,。.\n", min_length=1)
    reply_delay_mode: Literal["fixed", "standard_delay"] = "fixed"
    reply_delay_seconds: float = Field(default=1, ge=0, allow_inf_nan=False)
    help_menu_style: Literal["text", "light", "dark"] = "text"
    help_menu_sections: list[HelpMenuSection] = Field(default_factory=list)
    context: ContextConfig = Field(default_factory=ContextConfig)
    group_context: GroupContextConfig = Field(default_factory=GroupContextConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    vision: VisionConfig = Field(default_factory=VisionConfig)
    meme: MemeConfig = Field(default_factory=MemeConfig)
    knowledge: KnowledgeConfig = Field(default_factory=KnowledgeConfig)
    emotion: EmotionConfig = Field(default_factory=EmotionConfig)

    def upgrade_legacy_permissions(self) -> int:
        policy = self.policy
        profiles = [
            policy.owner_default, policy.private_default, policy.group_default,
            policy.proactive_default, *policy.sessions.values(),
            *(tier.policy for tier in self.tiers.values() if tier.policy is not None),
        ]
        return sum(profile.upgrade_legacy_access() for profile in profiles)

    @model_validator(mode="before")
    @classmethod
    def drop_obsolete_policy_keys(cls, data):
        if isinstance(data, dict) and isinstance(data.get("policy"), dict):
            data = {
                **data,
                "policy": {
                    k: v for k, v in data["policy"].items() if k not in OBSOLETE_POLICY_KEYS
                },
            }
        return data

    @model_validator(mode="before")
    @classmethod
    def migrate_default_persona(cls, data):
        # Saved configs hold every default; only the untouched shipped persona is replaced.
        if isinstance(data, dict) and data.get("persona") in (
            zh_prompts.LEGACY_DEFAULT_PERSONA, zh_prompts.PRE_WORK_DEFAULT_PERSONA,
        ):
            data = {**data, "persona": zh_prompts.DEFAULT_PERSONA}
        return data

    @model_validator(mode="before")
    @classmethod
    def migrate_web_search(cls, data):
        if isinstance(data, dict) and "tavily_key" in data:
            data = dict(data)
            legacy_key = data.pop("tavily_key")
            if "web_search" not in data:
                data["web_search"] = {"tavily": {"api_key": legacy_key}}
        return data

    @model_validator(mode="before")
    @classmethod
    def migrate_approval_model(cls, data):
        # Old configs named one approval model; it becomes the approval route's primary.
        if isinstance(data, dict):
            policy = data.get("policy")
            model = policy.get("approval_model") if isinstance(policy, dict) else None
            routes = data.get("routes")
            routes = routes if isinstance(routes, dict) else {}
            if model and not routes.get("approval"):
                data = {**data, "routes": {**routes, "approval": [model]}}
        return data

    @field_validator("routes")
    @classmethod
    def routes_complete(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        return {**{k: [] for k in ROUTE_KEYS}, **value}

    @field_validator("session_routes")
    @classmethod
    def session_routes_valid(
        cls, value: dict[str, dict[str, list[str]]]
    ) -> dict[str, dict[str, list[str]]]:
        overrides = {}
        for session, routes in value.items():
            if not MAIN_SESSION.fullmatch(session):
                raise ValueError(t("config.sessionRouteId"))
            if invalid := routes.keys() - SESSION_ROUTE_KEYS:
                raise ValueError(t("config.routesNotPerSession", routes=join_list(sorted(invalid))))
            if active := {key: models for key, models in routes.items() if models}:
                overrides[session] = active
        return overrides

    def with_session_routes(self, session: str, *, deep: bool = False) -> Settings:
        """Copy settings with the session's route overrides applied."""
        settings = self.model_copy(deep=deep)
        settings.routes = {
            **settings.routes,
            **{
                key: models.copy()
                for key, models in settings.session_routes.get(session, {}).items()
            },
        }
        return settings

    @field_validator("help_menu_sections")
    @classmethod
    def help_menu_sections_unique(cls, value: list[HelpMenuSection]) -> list[HelpMenuSection]:
        if len({section.id for section in value}) != len(value):
            raise ValueError(t("config.helpSectionsDuplicate"))
        return value

    @field_validator("wake_keywords")
    @classmethod
    def keywords_valid(cls, values: list[str]) -> list[str]:
        if any(not value.strip() for value in values):
            raise ValueError("wake keywords must not be blank")
        return list(dict.fromkeys(value.strip() for value in values))

    @field_validator("assistant_name", "owner_name")
    @classmethod
    def names_valid(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("name must not be blank")
        return value.strip()

    def matches_wake_keyword(self, text: str) -> bool:
        if self.wake_keyword_mode == "prefix":
            return any(text.startswith(word) for word in self.wake_keywords)
        return any(word in text for word in self.wake_keywords)

    def strip_wake_prefix(self, text: str, *, keywords: list[str] | None = None) -> str:
        for word in sorted(self.wake_keywords if keywords is None else keywords, key=len, reverse=True):
            if text.startswith(word):
                return re.sub(r"^[\s，,：:！!、]+", "", text[len(word) :])  # i18n: ok (separators in either language)
        return text

    def selected_persona(self, selected: str = "") -> PersonaConfig | None:
        return next(
            (p for p in self.personas if p.id == (selected or self.default_persona) and p.enabled),
            None,
        )

    def resolved_work_prompt(self, *, locale: Locale | None = None) -> str:
        return self.work_prompt.strip() or prompt_text("DEFAULT_WORK_PROMPT", locale or self.locale)

    def work_prompt_block(self, *, locale: Locale | None = None, os_name: str | None = None) -> str:
        body = self.resolved_work_prompt(locale=locale)
        os_name = platform.system() if os_name is None else os_name
        env = prompt_text("WORK_ENV_LINE", locale or self.locale, os_name=os_name) if os_name else ""
        return f"\n\n<work_prompt>\n{body}\n</work_prompt>{env}\n"

    def system_prompt(
        self,
        selected: str = "",
        *,
        owner: bool = False,
        guest: bool = False,
        guest_name: str = "",
        teammate: str = "",
        locale: Locale | None = None,
        forced: bool = False,
    ) -> str:
        """The persona plus fixed instructions in ``locale`` (default: the global locale).

        Replies use ``locale`` even when the user writes in another language. A persona may
        ask for another language, unless ``forced``: the session chose its language with /lang,
        which wins over the persona too.

        ``guest`` marks a private chat with someone other than the owner: they are addressed
        by ``guest_name`` (their nickname) when known, never by ``owner_name``.
        """
        lang = locale or self.locale
        persona = self.selected_persona(selected) or self.selected_persona()
        if persona:
            prompt = persona.prompt
        elif self.persona == zh_prompts.DEFAULT_PERSONA:
            prompt = prompt_text("DEFAULT_PERSONA", lang)
        else:
            prompt = self.persona
        prompt += prompt_text("ASSISTANT_NAME", lang, name=self.assistant_name)
        if owner:
            if self.owner_name == zh_prompts.DEFAULT_OWNER_NAME and lang != DEFAULT_LOCALE:
                prompt += prompt_text("OWNER_IS_USER", lang)
            else:
                prompt += prompt_text("OWNER_NAME", lang, name=self.owner_name)
        elif teammate:
            prompt += prompt_text(
                "TEAMMATE_PROMPT", lang, user_id=teammate,
                name=" ".join(guest_name.split())[:32] or teammate, owner_name=self.owner_name,
            )
        elif guest:
            # The nickname is user-controlled: keep it to one short line.
            name = " ".join(guest_name.split())[:32]
            prompt += (
                prompt_text("GUEST_NAME", lang, name=name)
                if name
                else prompt_text("GUEST_IS_USER", lang)
            )
            if self.owner_name == zh_prompts.DEFAULT_OWNER_NAME and lang != DEFAULT_LOCALE:
                prompt += prompt_text("GUEST_NOT_OWNER", lang)
            else:
                prompt += prompt_text("GUEST_NOT_OWNER_NAME", lang, owner_name=self.owner_name)
        prompt += prompt_text("REPLY_FORCED" if forced else "REPLY_DEFAULT", lang)
        return prompt

    def owner_notification_session(self) -> str:
        """Prefer the existing OneBot owner destination, then QQ Official."""
        target = next(
            (
                a
                for platform in ("onebot11", "qq_official")
                for a in self.adapters
                if a.type == platform and a.enabled and a.owner_id
            ),
            None,
        )
        return target.owner_session() if target else "web:owner"

    def tier_for(self, tier: str) -> UserTierConfig:
        canonical = cast(TierId, ROLE_ALIASES.get(tier, tier))
        legacy: dict[TierId, TierId] = {"maintainer": "trusted", "member": "standard"}
        return self.tiers.get(canonical) or self.tiers.get(legacy.get(canonical, canonical)) or UserTierConfig()

    def grants_for_role(self, tier: str) -> dict[str, bool]:
        role = ROLE_ALIASES.get(tier, tier)
        if role not in self.role_grants:
            return {}
        return self.role_grants[cast(EditableRole, role)].copy()

    def collaborative(self, ctx: Context) -> bool:
        config = self.collaboration
        # Explicit boundaries take precedence over saved DM and legacy policies.
        fallback = "inherit" if ctx.session in self.policy.sessions else ctx.collaboration_override
        choice = config.boundaries.get(ctx.session, config.boundaries.get(ctx.channel, fallback))
        if choice == "inherit":
            for key in (ctx.session, ctx.channel):
                policy = self.policy.sessions.get(key)
                if policy and policy.collaboration != "inherit":
                    choice = policy.collaboration
                    break
        if choice == "isolated" or ctx.user_tier == "blocked":
            return False
        if choice == "inherit" and config.paradigm != "resurrection":
            return False
        group = ctx.group or ctx.channel.startswith("group:")
        if group and choice != "collaborative" and not config.include_enabled_groups:
            return False
        # Owner and system jobs skip member-role checks only after the session
        # boundary. A job acting for a user still needs that user's membership.
        if ctx.owner or (ctx.background and not ctx.user_id and not ctx.user_tier):
            return True
        if group and not ctx.user_id:
            # Routing probes inspect a group without a speaker. Never treat an
            # unresolved sender as a probe just because its tier is missing.
            return not ctx.actor and not ctx.user_tier
        role = ROLE_ALIASES.get(ctx.user_tier, ctx.user_tier)
        return bool(ctx.user_id and role in config.member_roles)

    def dm_allowed(self, adapter: AdapterConfig, actor: str, *, friend: bool = False) -> bool:
        return self.access.dm_admission(adapter, actor, self.dm_access, friend=friend)[0]

    @property
    def team_memory(self) -> str:
        # Never expose pre-existing private data when the two profile names coincide.
        return f"team:{self.collaboration.unified_memory_profile}"

    @property
    def team_library(self) -> str:
        return f"team:{self.collaboration.unified_knowledge_library}"

    @property
    def has_team(self) -> bool:
        return (
            self.collaboration.paradigm == "resurrection"
            or "collaborative" in self.collaboration.boundaries.values()
            or any(
                p.collaboration == "collaborative" and key not in self.collaboration.boundaries
                for key, p in self.policy.sessions.items()
            )
        )

    def context_memory(self, ctx: Context) -> str:
        if self.collaborative(ctx):
            return self.team_memory
        profile = self.isolated_memory(ctx.session, ctx.channel)
        return self.user_memory(profile, ctx.user_id, ctx.user_tier) if not ctx.owner and not ctx.group else profile

    def user_memory(self, profile: str, user_id: str, tier: str) -> str:
        if (
            profile == "default" and self.memory.auto_provision_user_bank
            and tier != "blocked" and self.tier_for(tier).personal_memory
            and re.fullmatch(r"u_[0-9A-HJKMNP-TV-Z]{26}", user_id)
        ):
            return f"user:{user_id}"
        return profile

    def session_memory(self, session: str, channel_ref: str = "") -> str:
        channel = channel_ref or session
        ctx = Context(
            session, "", owner=self.is_owner_session(channel), group=channel.startswith("group:"),
            channel_ref=channel_ref,
        )
        return self.context_memory(ctx)

    def isolated_memory(self, session: str, channel_ref: str = "") -> str:
        assigned = self.memory.sessions.get(session) or self.memory.sessions.get(channel_ref)
        if assigned:
            profile = self.memory.profile(assigned)
            if profile and (profile.audience == "personal") == self.personal_memory_session(
                channel_ref or session
            ):
                return assigned
        channel = channel_ref or session
        adapter = self.feishu_session(channel)
        if adapter and channel == adapter.owner_session():
            return adapter.memory_profile
        return "default"

    def personal_memory_session(self, session: str) -> bool:
        return self.is_owner_session(session)

    def is_owner_session(self, session: str) -> bool:
        return session.startswith("web:") or any(
            adapter.owner_id and session == adapter.owner_session() for adapter in self.adapters
        )

    def shared_memory(self, profile_id: str) -> bool:
        profile = self.memory.profile(profile_id)
        return profile is not None and profile.audience == "shared"

    def active_qq_official_session(self, session: str, *, friend: bool = False) -> AdapterConfig | None:
        match = QQ_OFFICIAL_SESSION.fullmatch(session)
        if match is None:
            return None
        kind, adapter_id, app_id, recipient = match.groups()
        return next(
            (
                a
                for a in self.adapters
                if a.enabled
                and a.type == "qq_official"
                and a.id == adapter_id
                and a.app_id == app_id
                and (
                    self.access.group_allowed(a, recipient)
                    if kind == "group"
                    else self.dm_allowed(a, recipient, friend=friend)
                )
            ),
            None,
        )

    def adapter_context_valid(self, ctx: Context) -> bool:
        channel = ctx.channel
        verified = ctx.verified_owner and ctx.user_id == "owner"
        if ctx.user_tier == "blocked":
            return False
        if ctx.channel_ref and channel.startswith(("private:", "group:")):
            _, instance, target = channel.split(":", 2)
            if target.startswith("ext_") and "/" in target:
                name, _, peer = target.partition("/")
                cfg = next((a for a in self.adapters if a.id == instance and a.type == name), None)
                return bool(
                    cfg and cfg.enabled and not ctx.background
                    and channel == cfg.session(peer, group=ctx.group)
                    and ctx.owner == (verified or ctx.actor == cfg.owner_id)
                    and not self.access.ignored(cfg, ctx.actor)
                    and (self.access.group_allowed(cfg, peer) if ctx.group
                         else peer == ctx.actor and self.dm_allowed(cfg, peer))
                )
        if is_qq_official_session(channel):
            adapter = self.active_qq_official_session(channel, friend=ctx.dm_friend)
            return (
                adapter is not None
                and not ctx.background
                and ctx.group == channel.startswith("group:")
                and (not ctx.group or not self.access.ignored(adapter, ctx.actor))
                and (ctx.group or ctx.actor == channel.rpartition("/")[2])
                and ctx.owner == (verified or (not ctx.group and ctx.actor == adapter.owner_id))
            )
        if ctx.channel_ref and ctx.group and channel.startswith("group:") and not is_feishu_session(channel):
            _, adapter_id, target = channel.split(":", 2)
            return any(
                a.enabled and a.type == "onebot11" and a.id == adapter_id
                and self.access.group_allowed(a, target) and not self.access.ignored(a, ctx.actor)
                and ctx.owner == (verified or ctx.actor == a.owner_id)
                for a in self.adapters
            )
        if ctx.channel_ref and channel.startswith("private:") and not is_feishu_session(channel):
            _, adapter_id, actor = channel.split(":", 2)
            return any(
                a.enabled and a.type == "onebot11" and a.id == adapter_id
                and not ctx.group and ctx.actor == actor and ctx.owner == (verified or actor == a.owner_id)
                and self.dm_allowed(a, actor, friend=ctx.dm_friend)
                for a in self.adapters
            )
        return self.feishu_context_valid(ctx)

    def feishu_session(self, session: str) -> AdapterConfig | None:
        match = _parse_feishu_session(session)
        if match is None:
            return None
        _, adapter_id, binding, _ = match.groups()
        return next(
            (
                a
                for a in self.adapters
                if a.type == "feishu" and a.id == adapter_id and a.feishu_binding == binding
            ),
            None,
        )

    def active_feishu_session(self, session: str) -> AdapterConfig | None:
        """Return the enabled binding for an admitted private chat or group."""
        adapter = self.feishu_session(session)
        if adapter is None or not adapter.enabled:
            return None
        recipient = session.rpartition("/")[2]
        if session.startswith("private:"):
            return adapter if self.dm_allowed(adapter, recipient) else None
        return adapter if self.access.group_allowed(adapter, recipient) else None

    def feishu_context_valid(self, ctx: Context) -> bool:
        if not is_feishu_session(ctx.channel):
            return True
        adapter = self.active_feishu_session(ctx.channel)
        if adapter is None or ctx.background:
            return False
        if ctx.session.startswith("group:"):
            return (
                ctx.group
                and ctx.owner == (ctx.verified_owner and ctx.user_id == "owner" or ctx.actor == adapter.owner_id)
                and re.fullmatch(r"ou_[A-Za-z0-9]+", ctx.actor) is not None
            )
        recipient = ctx.channel.rpartition("/")[2]
        return not ctx.group and ctx.actor == recipient and ctx.owner == (ctx.verified_owner and ctx.user_id == "owner" or recipient == adapter.owner_id)

    def group_context_enabled(self, session: str) -> bool:
        if not is_feishu_session(session):
            return self.group_context.enabled
        adapter = self.active_feishu_session(session)
        return adapter is not None and adapter.feishu_group_context

    def approval_caps(self, session: str) -> ChannelApprovalCaps:
        """按会话前缀解析渠道审批与模式能力，集中隔离平台差异。"""
        if session.startswith("web:"):
            return WEB_APPROVAL_CAPS
        if is_feishu_session(session):
            return FEISHU_APPROVAL_CAPS
        if is_qq_official_session(session):
            return QQ_OFFICIAL_APPROVAL_CAPS
        return ONEBOT_APPROVAL_CAPS

    def approval_target_owner(self, target: str) -> str:
        """返回审批菜单目标会话对应的 Owner 身份标识。"""
        adapter = self.active_feishu_session(target) or self.active_qq_official_session(target)
        return adapter.owner_id if adapter else "owner"

    def isolated_approval_target_valid(self, target: str) -> bool:
        """校验隔离渠道（飞书、QQ 官方）的审批菜单目标是否仍是当前有效的主人私聊。"""
        if is_feishu_session(target):
            return (
                target.startswith("private:")
                and self.is_owner_session(target)
                and self.active_feishu_session(target) is not None
            )
        if is_qq_official_session(target):
            adapter = self.active_qq_official_session(target)
            return adapter is not None and target == adapter.owner_session()
        return False

    def isolated_approval_target(self, ctx: Context) -> str:
        adapter = self.active_qq_official_session(ctx.channel) or self.active_feishu_session(ctx.channel)
        if adapter and adapter.owner_id and not ctx.background:
            return adapter.owner_session()
        return ""

    def can_isolated_approver_review(self, scope: str, approver: Context) -> bool:
        """判断隔离渠道（飞书、QQ 官方）的主人是否有权审批目标 scope 的请求。"""
        if is_qq_official_session(approver.channel):
            if not self.adapter_context_valid(approver):
                return False
            if is_qq_official_session(scope):
                adapter = self.active_qq_official_session(scope)
                return bool(adapter and adapter.owner_session() == approver.channel)
            return (
                not is_feishu_session(scope)
                and approver.session == self.owner_notification_session()
            )
        if is_feishu_session(approver.channel):
            adapter = self.active_feishu_session(scope)
            return bool(
                adapter and self.adapter_context_valid(approver)
                and adapter.owner_session() == approver.channel
            )
        return False

    def text_generation_models(self) -> list[str]:
        decision = {
            m.id
            for m in self.models
            for p in self.providers
            if p.id == m.provider and p.protocol == "systemone"
        }
        enabled_providers = {p.id for p in self.providers if p.enabled}
        return [
            m.id
            for m in self.models
            if m.enabled
            and m.kind != "embedding"
            and m.id not in decision
            and m.provider in enabled_providers
        ]

    @model_validator(mode="after")
    def references(self) -> Settings:
        for items in [
            self.providers,
            self.models,
            self.adapters,
            self.subagents,
            self.plugins,
            self.personas,
            self.mcp_servers,
        ]:
            if len({x.id for x in items}) != len(items):
                raise ValueError(t("config.duplicateIds"))
        providers = {p.id: p for p in self.providers}
        models = {m.id for m in self.models}
        missing = [m.id for m in self.models if m.provider not in providers]
        if missing:
            raise ValueError(t("config.modelProviderMissing", models=join_list(missing)))
        self.models = [m.with_pricing(providers[m.provider]) for m in self.models]
        routes = [*self.routes.items()]
        for overrides in self.session_routes.values():
            routes.extend(overrides.items())
        lost = sorted({m for _, route in routes for m in route if m not in models})
        if lost:
            raise ValueError(t("config.routeModelMissing", models=join_list(lost)))
        decision = {
            m.id
            for m in self.models
            for p in self.providers
            if p.id == m.provider and p.protocol == "systemone"
        }
        if any(
            m in decision
            for key, route in routes
            if key not in (*DECISION_ROUTES, "test")
            for m in route
        ):
            raise ValueError(
                t("config.decisionRoutes")
            )
        embedding = {m.id for m in self.models if m.kind == "embedding"}
        for instance in self.subagents:
            if instance.kind != "shiritaibot" or not instance.model:
                continue
            if instance.model not in models - decision - embedding:
                raise ValueError(t("config.subagentModel", id=instance.id))
            if instance.enabled and not any(
                m.id == instance.model and m.enabled and p.enabled and p.id == m.provider
                for m in self.models
                for p in self.providers
            ):
                raise ValueError(t("config.subagentModelDisabled", id=instance.id))
        if any(
            (m in embedding) != (key == "embedding")
            for key, route in routes
            if key != "test"
            for m in route
        ):
            raise ValueError(t("config.embeddingOnly"))
        if any(
            p.id == m.provider and p.protocol not in EMBEDDING_PROTOCOLS
            for m in self.models
            if m.kind == "embedding"
            for p in self.providers
        ):
            raise ValueError(t("config.embeddingProtocol"))
        if any(
            m.id in route and "image" not in m.modalities
            for key, route in routes
            if key == "vision"
            for m in self.models
        ):
            raise ValueError(t("config.visionImage"))
        if any(
            m.id in self.routes["meme"] and m.id not in decision and "image" not in m.modalities
            for m in self.models
        ):
            raise ValueError(t("config.memeImage"))
        if self.context.compression_model in decision | embedding:
            raise ValueError(t("config.compressionText"))
        if self.default_persona and not any(
            p.id == self.default_persona and p.enabled for p in self.personas
        ):
            raise ValueError(t("config.personaMissing"))
        if self.context.compression_model and not any(
            m.id == self.context.compression_model
            and m.enabled
            and any(p.id == m.provider and p.enabled for p in self.providers)
            for m in self.models
        ):
            raise ValueError(t("config.compressionMissing"))
        if self.private_require_keyword and not self.wake_keywords:
            raise ValueError("private keyword activation requires at least one wake keyword")
        if sum(a.enabled and a.type == "feishu" for a in self.adapters) > 1:
            raise ValueError(t("config.feishuOneLink"))
        if self.memory.profiles.keys() & BUILTIN_MEMORY_PROFILES.keys():
            raise ValueError(t("config.memoryReserved"))
        team_profile = self.collaboration.unified_memory_profile
        if self.memory.profile(team_profile) is None:
            raise ValueError(t("config.memoryUnknown", session="team", profile_id=team_profile))
        team_library = self.collaboration.unified_knowledge_library
        if team_library != "default" and team_library not in self.knowledge.libraries:
            raise ValueError(t("config.libraryUnknown", session="team", library=team_library))
        for session, profile_id in self.memory.sessions.items():
            if not MAIN_SESSION.fullmatch(session):
                raise ValueError(t("config.memoryBindingInvalid", session=session))
            profile = self.memory.profile(profile_id)
            if profile is None:
                raise ValueError(t("config.memoryUnknown", session=session, profile_id=profile_id))
            # Existing bindings may be retained after an adapter is removed. A personal
            # assignment is only effective while the session is still the current owner.
            if session.startswith("group:") and self.collaborative(Context(session, "", group=True)):
                continue
            if (session.startswith("group:") or session.startswith("web:")) and (
                (profile.audience == "personal") != session.startswith("web:")
            ):
                raise ValueError(t("config.memoryAudience"))
        official_ids = [a.app_id for a in self.adapters if a.type == "qq_official" and a.enabled]
        if len(set(official_ids)) != len(official_ids):
            raise ValueError(t("config.qqAppIdOnce"))
        # Materialize only current bindings. A new-format entry takes precedence over
        # legacy fields, including when it deliberately clears a list.
        self.access = AccessControl(instances={
            binding_key(a): self.access.rules(a).for_binding(a) for a in self.adapters
        })
        for i, adapter in enumerate(self.adapters):
            if adapter.legacy_access is not None:
                self.adapters[i] = adapter.model_copy()
                self.adapters[i]._legacy_access = None
        for adapter in self.adapters:
            if adapter.type == "feishu":
                profile = self.memory.profile(adapter.memory_profile)
                if profile is None or profile.audience != "personal":
                    raise ValueError(t("config.feishuMemory"))
        for a in self.adapters:
            if a.type == "onebot11" and (
                not a.url.startswith(("ws://", "wss://")) or "@" in a.url or "?" in a.url
            ):
                raise ValueError(
                    t("config.adapterUrl", id=a.id)
                )
        for p in self.providers:
            if (
                not p.base_url.startswith(("http://", "https://"))
                or "@" in p.base_url
                or "?" in p.base_url
            ):
                raise ValueError(
                    t("config.providerUrl", id=p.id)
                )
        for plugin in self.plugins:
            for key in ("password", "api_key", "token", "access_token"):
                ref = plugin.settings.get(key, "")
                if not isinstance(ref, str):
                    raise ValueError("plugin credentials must be strings")
        return self


def _toml_safe(value: Any) -> Any:
    """递归去掉 None：TOML 无法表示 None（如未设置的 PolicyRule.read_only）。"""
    if isinstance(value, dict):
        return {key: _toml_safe(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_toml_safe(item) for item in value if item is not None]
    return value


def settings_from_toml(data: dict) -> Settings:
    # Before the toggle, even an omitted [proactive] used these hours. Pass the
    # historical defaults to ProactiveConfig's migration only for existing files.
    proactive = data.get("proactive", {})
    if isinstance(proactive, dict) and "quiet_enabled" not in proactive:
        proactive = {"quiet_start": "23:30", "quiet_end": "08:00", **proactive}
        data = {**data, "proactive": proactive}
    return Settings.model_validate(data)


def settings_toml_data(value: Settings) -> dict:
    data = value.model_dump()
    for model in data["models"]:
        model["extra_body"] = json.dumps(model["extra_body"], ensure_ascii=False)
        # Resolve automatic prices afresh on load. Keep the selected currency, not a stale quote.
        if model["price_auto"]:
            for key in ("price_input", "price_cached", "price_output", "price_offpeak", "price_auto"):
                del model[key]
    return _toml_safe(data)


class ConfigRevisionConflict(Exception):
    """The saved configuration changed since the caller read it."""


class ConfigService:
    def __init__(self, home: Path):
        self.home = home
        self.path = home / "config.toml"
        self.value = Settings()
        self.version = 0
        self.upgraded_permissions = 0
        self.upgraded_access = False
        self.lock = asyncio.Lock()
        self.pricing = PriceCache(home)

    def apply_prices(self) -> None:
        providers = {p.id: p for p in self.value.providers}
        # An unlisted model may gain a price on a later refresh.
        if self.value.pricing_updates and any(
            m.enabled and m.price_auto and m.model.strip()
            and providers[m.provider].enabled and official_provider(providers[m.provider])
            for m in self.value.models
        ):
            self.pricing.enabled.set()
        else:
            self.pricing.enabled.clear()
        # Reprice the currently active models, including after a concurrent settings save.
        # Derived rates never change the settings revision or overwrite a user's draft.
        self.value.models = [
            m.with_pricing(providers[m.provider], self.pricing.book) for m in self.value.models
        ]

    async def load(self) -> None:
        await asyncio.to_thread(self.pricing.load)
        if await asyncio.to_thread(self.path.exists):
            try:
                data = tomllib.loads(await asyncio.to_thread(self.path.read_text, encoding="utf-8"))
                # Previously saved QQ configurations used the webhook endpoint.
                adapters = data.get("adapters")
                if isinstance(adapters, list):
                    for adapter in adapters:
                        if isinstance(adapter, dict) and adapter.get("type") == "qq_official":
                            adapter.setdefault("qq_transport", "webhook")
                self.value = settings_from_toml(data)
                self.apply_prices()
                self.upgraded_access = any(
                    AccessRules.model_fields.keys() & adapter.keys() for adapter in data.get("adapters", [])
                )
                # 更新器也用 load 做只读预检。由正式启动流程在保护明文密钥后写回。
                self.upgraded_permissions = self.value.upgrade_legacy_permissions()
                set_instance_locale(self.value.locale)
            except ValidationError as error:
                fields = join_list(
                    t(
                        "common.withDetail",
                        label=".".join(map(str, row["loc"])),
                        detail=row["type"],
                    )
                    for row in error.errors(include_input=False, include_url=False)
                )
                raise PublicError(
                    "config.fileInvalid", path=self.path, fields=fields
                ) from None
            except tomllib.TOMLDecodeError:
                raise PublicError(
                    "config.fileToml", path=self.path
                ) from None
        else:
            await self.save(self.value)

    async def save(self, value: Settings, *, expected_version: int | None = None) -> None:
        async with self.lock:
            if expected_version is not None and self.version != expected_version:
                raise ConfigRevisionConflict

            def write() -> None:
                self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
                temp = self.path.with_suffix(".tmp")
                temp.write_text(tomli_w.dumps(settings_toml_data(value)), encoding="utf-8")
                os.chmod(temp, 0o600)
                temp.replace(self.path)

            await asyncio.to_thread(write)
            self.value = value
            self.apply_prices()
            set_instance_locale(value.locale)
            self.version += 1
