from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import InitVar, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Literal, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from shiritaibot.i18n import Locale, Text, localize, t

if TYPE_CHECKING:
    from shiritaibot.auth.access import Service, SessionAccess
    from shiritaibot.auth.guards import SessionFiles
    from shiritaibot.auth.menu import ApprovalMenu


def now() -> datetime:
    return datetime.now(UTC)


def uid() -> str:
    return uuid.uuid4().hex


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


delegated_workspace: ContextVar[tuple[str, Path] | None] = ContextVar(
    "delegated_workspace", default=None
)


def session_dir(home: Path, kind: str, session: str) -> Path:
    delegated = delegated_workspace.get()
    if delegated and kind == "workspaces" and delegated[0] == session:
        return delegated[1]
    return home / kind / hashlib.sha256(session.encode()).hexdigest()[:24]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Actor(Model):
    """Someone an event involves, as raw identity data; the core decides what to remember."""

    # Platform identity such as email:someone@example.edu or qq:12345.
    identity: str = Field(pattern=r"^[a-z][a-z0-9_]*:\S+$", max_length=320)
    name: str = Field(default="", max_length=200)
    role: str = Field(default="", max_length=50)  # sender | recipient | author | ...


EVENT_TITLE_LIMIT = 1000


class ExternalEvent(Model):
    id: str = Field(default_factory=uid, min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=200)
    kind: str = Field(min_length=1, max_length=200)
    dedup_key: str = Field(min_length=1, max_length=500)
    title: str = Field(min_length=1, max_length=EVENT_TITLE_LIMIT)
    payload: dict[str, Any] = Field(default_factory=dict)
    urgency: Literal["low", "normal", "high", "critical"] = "normal"
    occurred_at: AwareDatetime = Field(default_factory=now)
    actors: list[Actor] = Field(default_factory=list, max_length=50)

    @field_validator("id", "source", "kind", "dedup_key", "title", mode="before")
    @classmethod
    def strip_text(cls, value):
        return value.strip() if isinstance(value, str) else value


@dataclass(frozen=True)
class ReplyAnchor:
    session: str
    message_id: str
    expires: float


@dataclass(frozen=True, slots=True)
class ReplyTiming:
    input_chars: int = 0
    streaming: bool = False

    @contextmanager
    def activate(self):
        token = current_reply_timing.set(self)
        try:
            yield
        finally:
            current_reply_timing.reset(token)


current_reply_timing: ContextVar[ReplyTiming] = ContextVar("current_reply_timing", default=ReplyTiming())
current_reply: ContextVar[ReplyAnchor | None] = ContextVar("current_reply", default=None)
model_usage_session: ContextVar[str] = ContextVar("model_usage_session", default="")
model_usage_user: ContextVar[str] = ContextVar("model_usage_user", default="")
turn_context_usage: ContextVar[tuple[str, str]] = ContextVar("turn_context_usage", default=("", ""))


@contextmanager
def record_usage_for(session: str, user_id: str = ""):
    token = model_usage_session.set(session)
    user_token = model_usage_user.set(user_id or model_usage_user.get())
    try:
        yield
    finally:
        model_usage_session.reset(token)
        model_usage_user.reset(user_token)


@dataclass(frozen=True, slots=True)
class ChannelCapabilities:
    debounce: bool = True
    dialogue: bool = False
    preview: bool = False
    persistent_inbox: bool = False
    workspace: bool = False


LOCAL_CHAT = ChannelCapabilities(
    debounce=False, dialogue=True, preview=True, persistent_inbox=True, workspace=True,
)
DIRECT_CHAT = ChannelCapabilities(dialogue=True)
GROUP_CHAT = ChannelCapabilities()


@dataclass(frozen=True, slots=True)
class Context:
    session: str
    actor: str
    mode: str = "chat"
    owner: bool = False
    group: bool = False
    background: bool = False
    turn: str = ""
    allowed_tools: tuple[str, ...] | None = None
    # Proactive loops carry a creation-time snapshot, independent of Main sessions.
    tool_policy: dict[str, Any] | None = None
    # Group chatter the Bot may answer or pass on; a pass is not delivered.
    interject: bool = False
    memory_profile: str = "default"
    reply_anchor: ReplyAnchor | None = None
    web_message_ids: tuple[str, ...] = ()
    web_edit_seq: int = 0
    stream_reply: bool = False
    tool_call_id: str = ""
    subagent_run: str = ""
    allowed_skills: tuple[str, ...] | None = None
    require_manual_approval: bool = False
    group_wake: str = ""
    routine_event: str = ""
    goal_id: str = ""
    # The sender's display name (nickname) on the platform, when the adapter knows it.
    actor_name: str = ""
    # Group log entries that make up this input, including debounced wake-ups.
    group_input_seqs: tuple[int, ...] = ()

    user_id: str = ""
    user_tier: str = ""
    channel_ref: str = ""
    dm_friend: bool = False
    user_name: str = ""
    user_grants: dict[str, bool] = field(default_factory=dict, hash=False)
    role_grants: dict[str, bool] = field(default_factory=dict, hash=False)
    user_autonomy: dict[str, Any] = field(default_factory=dict, hash=False)
    verified_owner: bool = False
    collaborative: bool = False
    collaboration_override: str = "inherit"
    # 由 Permissions 解析，工具入口按当前策略刷新。不能据此改变 actor 或 owner。
    full_access: bool = False
    # Bound by Permissions for each evaluation, including nested tool calls.
    active_tool: str = ""
    channel_capabilities: ChannelCapabilities | None = None

    @property
    def capabilities(self) -> ChannelCapabilities:
        if self.channel_capabilities is not None:
            return self.channel_capabilities
        # Older snapshots and programmatic callers only supply a channel address.
        if self.session.startswith("web:"):
            return LOCAL_CHAT
        return DIRECT_CHAT if self.channel.startswith("private:") else GROUP_CHAT

    @property
    def access(self) -> SessionAccess:
        # 不把服务对象写入 asdict(ctx) 或任务快照。
        from shiritaibot.auth.access import SessionAccess

        return SessionAccess(self)

    def files(self, home: Path) -> SessionFiles:
        from shiritaibot.auth.guards import SessionFiles

        return SessionFiles(home, self)

    @property
    def channel(self) -> str:
        return self.channel_ref or self.session

    @property
    def personal_memory(self) -> bool:
        return bool(self.user_id and self.memory_profile == f"user:{self.user_id}")

    @property
    def summary_eligible(self) -> bool:
        if self.access.collaborative:
            return not (self.interject or self.routine_event or self.subagent_run)
        return (
            (self.owner or self.personal_memory) and not self.group and not self.interject
            and not self.session.startswith("group:")
        )


def compact_schema(schema: dict) -> dict:
    """Remove defensive bounds from model input, visiting only schema positions."""
    result = {}
    for key, value in schema.items():
        if key == "additionalProperties" and value is False or key == "required" and value == []:
            continue
        if schema.get("type") == "string" and (
            key == "minLength" and value == 1 or key == "maxLength" and value >= 100
        ):
            continue
        if key in {"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"}:
            value = {k: compact_schema(v) if isinstance(v, dict) else v for k, v in value.items()}
        elif key in {"allOf", "anyOf", "oneOf", "prefixItems"}:
            value = [compact_schema(v) if isinstance(v, dict) else v for v in value]
        elif isinstance(value, dict) and key in {
            "items", "contains", "additionalProperties", "propertyNames", "not", "if", "then",
            "else", "unevaluatedProperties", "unevaluatedItems",
        }:
            value = compact_schema(value)
        result[key] = value
    return result


ToolRisk = Literal["safe", "normal", "sensitive", "dangerous"]
Visibility = Literal["any", "owner_any", "owner_private", "foreground_owner"]
PermissionDecision = Literal["deny", "approve", "auto", "allow"]
LeaseScope = Literal["session", "turn", "goal"]


@dataclass(frozen=True, slots=True)
class GrantLease:
    """内存态临时权限租约（会话 / Turn / Goal 级），重启或作用域结束即失效。"""

    id: str
    scope_kind: LeaseScope
    scope_id: str
    session: str = ""
    tool: str = ""
    category: str = ""
    action_prefix: str = ""
    expires_at: float = 0.0
    granted_by: str = ""
    label: str = ""


@dataclass(frozen=True, slots=True)
class ActionAssessment:
    """工具参数级评估结果（纯函数、0-token、无副作用）。"""

    # None 表示沿用工具声明的 risk；运行时仅允许维持或升级，不可私自降级。
    risk: str | None = None
    # 归一化动作键，供规则/租约与审批摘要复用，如 "github:write:owner/repo"。
    action_key: str = ""
    # 0-token 一行操作摘要，审批菜单优先展示。
    summary: str = ""
    # 复合工具委托的目标工具名（替代旧的 Tool.permission_target）。
    delegate_tool: str | None = None
    delegate_args: dict[str, Any] | None = None
    # 命中硬资源守卫时的原因码（非空时 shell 强升单次 manual，文件类直接 deny）。
    sensitive_guard: str = ""
    # 是否允许生成细粒度规则免问（供后续规则授权使用）。
    safe_for_rule_grant: bool = False
    # True 表示 handler 在参数绑定后会自行调用 permissions.check(target)，避免重复弹窗。
    delegate_checked_by_handler: bool = False


@dataclass(frozen=True, slots=True)
class PermissionTrace:
    """权限求值的结构化追踪结果。"""

    decision: PermissionDecision
    layer: str
    rule_id: str = ""
    effective_risk: str = ""
    action_key: str = ""
    sensitive_guard: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, str]:
        """序列化为 JSON 友好结构，供 /api/tools 与调试接口直接返回。"""
        return {
            "decision": self.decision,
            "layer": self.layer,
            "rule_id": self.rule_id,
            "effective_risk": self.effective_risk,
            "action_key": self.action_key,
            "sensitive_guard": self.sensitive_guard,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class ChannelApprovalCaps:
    """渠道级审批与会话能力描述，收敛各 IM 渠道的权限差异。"""

    # 是否支持在当前私聊窗口直接展示数字审批菜单。
    inline_menu: bool = True
    # 是否允许审阅其他会话（如群聊、后台任务）的审批请求；False 表示仅限本会话。
    cross_session_review: bool = True
    # 是否允许跨渠道审阅隔离渠道（如飞书、QQ 官方）的审批请求（仅 WebUI 为 True）。
    can_review_isolated: bool = False
    # 是否允许在审批菜单中执行 5 分钟/永久免问授权。
    can_grant_permanent: bool = True
    # 群聊是否强制锁定为 chat 模式（如飞书群）。
    force_chat_in_group: bool = False
    # 发送审批菜单时是否透传 batch_id 供适配器追踪活跃批次（如飞书）。
    bind_batch_id: bool = False
    # 处理菜单回复时是否强制校验 approver 与当前会话完全匹配（如飞书）。
    require_verified_approver: bool = False


@dataclass(slots=True)
class Tool:
    name: str
    description: str | Text  # plain text, a catalog key, or lazy Text
    schema: dict[str, Any]
    handler: Callable[[Context, dict[str, Any]], Awaitable[Any]]
    risk: str
    # Chat sessions only offer basic conversation tools; extensions stay Agent-only.
    chat: bool = False
    timeout: float | Literal["default"] | None = "default"
    plugin: str = "builtin"
    # Runtime availability (for example a disabled feature); None means always.
    available: Callable[[Context], bool] | None = None
    interactive: bool = False
    tier: str = "core"
    category: str = ""
    brief: str | Text = ""
    core_when: Callable[[Context], bool] | None = None
    read_only: bool = False
    # Old plugin constructors may still supply visibility. It is only a grant default.
    visibility: InitVar[Visibility] = "any"
    boundary: Literal["workspace", "system"] = "system"
    # 可选参数级评估钩子（纯函数、无 I/O），产出风险、委托目标与 0-token 摘要。
    assess: Callable[[Context, dict[str, Any]], ActionAssessment] | None = None

    # 可选的依赖服务，注册时不执行访问检查。
    service: Service | None = None
    multi_user: bool = True
    normalize: Callable[[dict, dict], dict] | None = None
    # A plugin's folder: parameter descriptions may be keys of its locales/.
    catalog: Path | None = None

    default_access: Callable[[Context], bool] | None = None

    def __post_init__(self, visibility: Visibility) -> None:
        if visibility != "any":
            from shiritaibot.auth.access import legacy_default
            self.default_access = legacy_default(visibility)

    def deferred(self, ctx: Context) -> bool:
        return self.tier == "deferred" and not (self.core_when and self.core_when(ctx))

    @property
    def safe(self) -> bool:
        return self.risk == "safe"

    def spec(self) -> dict[str, Any]:
        """The model-facing definition, in the active locale (descriptions may be keys)."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": t(self.description),
                "parameters": compact_schema(localize(self.schema, self.catalog)),
            },
        }


@dataclass(slots=True)
class Reply:
    text: str = ""
    calls: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    opaque: dict[str, Any] = field(default_factory=dict)
    streamed: bool = False


NEEDS_INPUT = "NEEDS_INPUT:"


class Provider(Protocol):
    async def complete(
        self, route: str, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Reply: ...


def handoff_message(text: str, proactive_ids: list[str] | None = None) -> dict:
    message: dict = {"role": "assistant", "content": text, "_proactive": True}
    if proactive_ids:
        message["_proactive_ids"] = proactive_ids
    return message


class RuntimePort(Protocol):
    async def submit(self, ctx: Context, text: str) -> str: ...

    async def session_locale(self, session: str) -> tuple[Locale, bool]: ...

    async def handoff(
        self, session: str, text: str, send, *, proactive_ids: list[str] | None = None
    ) -> None: ...


class ApprovalPort(Protocol):
    menu: ApprovalMenu

    def context(self, ctx: Context) -> Context: ...

    async def resolve(
        self, key: str, allow: bool, *, approver: Context | None = None, feedback: str = ""
    ) -> None: ...

    async def resolve_latest(
        self, approver: Context, allow: bool, *, feedback: str = ""
    ) -> dict: ...


class EventBus:
    """Bounded UI fanout. Slow subscribers lose old activity, never block agents."""

    def __init__(self) -> None:
        self.subscribers: set[asyncio.Queue] = set()

    def emit(self, event: dict[str, Any]) -> None:
        for queue in tuple(self.subscribers):
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(event)


class InteractionRequired(Exception):
    """A plugin tool needs the owner to complete an interaction in private."""

    def __init__(self, key: str, reason: str, ttl: int = 86400):
        super().__init__(reason)
        if not key.strip() or not reason.strip() or ttl < 0:
            raise ValueError("interaction requires a key, reason and non-negative TTL")
        self.key, self.reason, self.ttl = key, reason, ttl


class PublicError(Exception):
    """A deliberately sanitized error suitable for the owner or model.

    The message may be a catalog key with ``{name}`` params; it is rendered in the locale
    active when the error is shown (``str(exc)``), not when it is raised. Plain text that
    is not a key is shown unchanged.
    """

    def __init__(self, *args: Any, **params: Any):
        super().__init__(*args)
        self.params = params

    def __str__(self) -> str:
        if len(self.args) == 1 and isinstance(self.args[0], str):
            return t(self.args[0], **self.params)
        return super().__str__()


class ApprovalDenied(PublicError):
    """主人拒绝本次工具调用，可附带纠偏反馈。"""

    def __init__(self, feedback: str = ""):
        super().__init__("approvals.deniedByOwner")
        self.feedback = feedback
