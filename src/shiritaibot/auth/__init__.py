from __future__ import annotations

import asyncio
import fnmatch
import json
import os
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Literal

from cryptography.fernet import Fernet
from pydantic import Field, StrictBool

from shiritaibot.auth.desktop_notice import approval_notice
from shiritaibot.auth.guards import command_touches_sensitive
from shiritaibot.auth.menu import QUICK_SECONDS, ApprovalMenu, deterministic_summary
from shiritaibot.auth.review import review_message as _review_message
from shiritaibot.auth.review import scrub
from shiritaibot.auth.shell_safety import action_prefix_matches, scan_shell_command
from shiritaibot.config import (
    ConfigRevisionConflict,
    PolicyRule,
    SessionPolicy,
    ToolPolicy,
)
from shiritaibot.core import (
    ActionAssessment,
    ApprovalDenied,
    ChannelApprovalCaps,
    Context,
    GrantLease,
    LeaseScope,
    Model,
    PermissionDecision,
    PermissionTrace,
    PublicError,
    Tool,
    canonical,
    fingerprint,
    now,
    uid,
)
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import brief, describe_session, get_logger
from shiritaibot.i18n import Text, t
from shiritaibot.prompts import prompt as prompt_text

if TYPE_CHECKING:
    from shiritaibot.agent.context import ReviewHistory
    from shiritaibot.llm import ProviderManager
    from shiritaibot.memory import MemoryManager

log = get_logger("approvals.log.source")
# Environment variable names that hold credentials and get stored in the Vault.
SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH", re.I)

RISK_RANK: dict[str, int] = {"safe": 0, "normal": 1, "sensitive": 2, "dangerous": 3}
DECISION_RANK: dict[PermissionDecision, int] = {
    "allow": 0,
    "auto": 1,
    "approve": 2,
    "deny": 3,
}
# Goal 级任务租约默认最长有效期（15 分钟）；Goal 结束/取消时提前回收。
GOAL_LEASE_SECONDS = 900


def _to_decision(perm: str) -> PermissionDecision:
    if perm == "allow":
        return "allow"
    if perm == "auto":
        return "auto"
    if perm == "manual":
        return "approve"
    return "deny"


class Review(Model):
    allow: StrictBool
    reason: str = Field(min_length=1, max_length=2000)


class Vault:
    """Encrypted credentials at rest; API only exposes names, never values."""

    def __init__(self, home: Path, store):
        self.home, self.store = home, store
        self.cipher: Fernet

    async def open(self) -> None:
        def key() -> bytes:
            path = self.home / "master.key"
            if not path.exists():
                with path.open("xb") as stream:
                    os.chmod(path, 0o600)
                    stream.write(Fernet.generate_key())
            return path.read_bytes()

        self.cipher = Fernet(await asyncio.to_thread(key))

    async def set(self, name: str, value: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", name):
            raise PublicError("invalid secret name")
        await self.store.put(
            "secret", name, {"cipher": self.cipher.encrypt(value.encode()).decode()}
        )

    async def resolve(self, ref: str) -> str:
        if not ref:
            return ""
        if ref.startswith("env:"):
            return os.environ.get(ref[4:], "")
        if ref.startswith("secret:"):
            row = await self.store.get("secret", ref[7:])
            return self.cipher.decrypt(row["cipher"].encode()).decode() if row else ""
        raise PublicError("secret reference required")

    async def protect_settings(self, settings, plugin_schemas: dict | None = None):
        """Accept inline credentials while keeping configuration and API reads secret-free."""
        result = settings.model_copy(deep=True)

        async def protect(value):
            if not value or value.startswith(("env:", "secret:")):
                return value
            name = "inline-" + uid()
            await self.set(name, value)
            return "secret:" + name

        for provider in (*result.providers, *result.stt.providers, *result.tts.providers):
            provider.api_key = await protect(provider.api_key)
        for adapter in result.adapters:
            adapter.token = await protect(adapter.token)
            adapter.app_secret = await protect(adapter.app_secret)
        for search_provider in ("tavily", "serpapi", "deepseek"):
            search = getattr(result.web_search, search_provider)
            search.api_key = await protect(search.api_key)
        for server in result.mcp_servers:
            # HTTP headers usually carry authorization; env only for credential-like names.
            for key, item in server.headers.items():
                server.headers[key] = await protect(item)
            for key, item in server.env.items():
                if SECRET_NAME.search(key):
                    server.env[key] = await protect(item)

        async def walk(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in {"password", "api_key", "token", "access_token"} and isinstance(
                        item, str
                    ):
                        value[key] = await protect(item)
                    else:
                        await walk(item)
            elif isinstance(value, list):
                for item in value:
                    await walk(item)

        async def protect_schema(value, schema):
            if not isinstance(schema, dict):
                return value
            if schema.get("writeOnly") and isinstance(value, str):
                return await protect(value)
            if isinstance(value, dict):
                for key, item in value.items():
                    value[key] = await protect_schema(
                        item, schema.get("properties", {}).get(key, {})
                    )
            elif isinstance(value, list):
                for index, item in enumerate(value):
                    value[index] = await protect_schema(item, schema.get("items", {}))
            return value

        for plugin in result.plugins:
            await walk(plugin.settings)
            await protect_schema(plugin.settings, (plugin_schemas or {}).get(plugin.id, {}))
        return result


@dataclass(frozen=True, slots=True)
class _Evaluation:
    """一次求值的内部结果。审批和委托共用本次参数评估，不跨请求缓存。"""

    context: Context
    trace: PermissionTrace
    assessment: ActionAssessment | None = None
    delegated: bool = False

    def ensure_permitted(self) -> None:
        if self.trace.decision == "deny":
            if self.trace.layer == "guard" and not self.trace.sensitive_guard:
                raise PublicError(self.trace.reason)
            raise PublicError(denial_message(self.trace))


def denial_message(trace: PermissionTrace) -> str:
    # Never expose arguments, matching policy text or host paths in chat errors.
    key = trace.layer if trace.layer in {"tool", "category", "risk", "rule", "delegate", "guard"} else trace.reason
    label = f"approvals.block.{key}"
    message = t(label)
    return message if message != label else t("approvals.policyDenied")


class Permissions:
    @property
    def command_handler(self):
        # Supply the default host handler for standalone runtime construction.
        from shiritaibot.commands import command

        return command

    def __init__(self, config, store):
        self.config, self.store = config, store
        self.pending: dict[str, asyncio.Future] = {}
        self._pending_scope: dict[str, str] = {}
        self._pending_review: dict[str, tuple[Context, str]] = {}
        self.resolve_lock = asyncio.Lock()
        self.notify: Callable[..., Awaitable[None]] | None = None
        self.approval_endpoint: Callable[[str], bool] | None = None
        self.llm: ProviderManager | None = None
        self.memory_for: Callable[[str], MemoryManager] | None = None
        # 由 ToolRegistry 绑定，用于复合工具（delegate_tool）的统一委托求值。
        self.tool_lookup: Callable[[str], Tool | None] | None = None
        self.menu = ApprovalMenu(self)
        self.quick: dict[tuple[str, str], float] = {}
        self.leases: dict[str, GrantLease] = {}
        self.policy_lock = asyncio.Lock()
        self.dm_policies: dict[str, SessionPolicy] = {}
        # Identical auto-approved calls within a minute reuse the verdict instead of
        # paying for a second full review round-trip.
        self.review_cache: dict[str, tuple[float, str]] = {}
        self.secrets: tuple[str, ...] = ()

    def caps(self, session: str) -> ChannelApprovalCaps:
        """返回指定会话所属渠道的审批与模式能力画像。"""
        return self.config.value.approval_caps(session)

    async def stored_target_context(self, session: str) -> Context:
        row = await self.store.dm.session(session) if session.startswith(("sess:", "private:")) else {}
        if row:
            channel = row["channel_ref"]
            owner = row["user_id"] == "owner" and row["bound_user"] == "owner"
            return Context(
                session, row["platform_user_id"], owner=owner, channel_ref=channel,
                user_id=row["user_id"], user_tier=row["tier"], verified_owner=owner,
                user_name=row.get("display_name", ""), user_grants=row.get("grants", {}),
                role_grants=self.config.value.grants_for_role(row["tier"]),
                user_autonomy=row.get("autonomy", {}),
            )
        return self.target_context(session)

    def target_context(self, session: str) -> Context:
        settings = self.config.value
        owner = settings.is_owner_session(session)
        group = session.startswith("group:")
        actor = "" if group else session.rsplit(":", 1)[-1].rsplit("/", 1)[-1]
        return Context(session, actor, owner=owner, group=group)

    async def load_dm_policies(self) -> int:
        upgraded = 0
        for row in await self.store.query("SELECT session,data FROM dm_policy_overrides"):
            policy = SessionPolicy.model_validate_json(row["data"])
            if policy.upgrade_legacy_access():
                await self.store.execute(
                    "UPDATE dm_policy_overrides SET data=? WHERE session=?",
                    (policy.model_dump_json(), row["session"]),
                )
                upgraded += 1
            self.dm_policies[row["session"]] = policy
        return upgraded

    async def upgrade_stored_snapshots(self) -> int:
        """启动时迁移持久化任务快照。精确更新策略字段，保留任务内容和时间戳。"""
        upgraded = 0
        for kind, path in (
            ("session", "$.tool_policy"),
            ("watch", "$.tool_policy"),
            ("subagent_run", "$.origin.tool_policy"),
            ("session_goals", "$.origin.tool_policy"),
        ):
            rows = await self.store.query(
                "SELECT id, json_extract(data, ?) AS policy FROM records "
                "WHERE kind=? AND json_type(data, ?)='object' AND json_type(data, ?) IS NULL",
                (path, kind, path, path + ".access_version"),
            )
            for row in rows:
                policy = ToolPolicy.model_validate_json(row["policy"])
                if policy.upgrade_legacy_access():
                    await self.store.execute(
                        "UPDATE records SET data=json_set(data, ?, json(?)) WHERE kind=? AND id=?",
                        (path, policy.model_dump_json(), kind, row["id"]),
                    )
                    upgraded += 1
        return upgraded

    def session_policy(self, ctx: Context) -> SessionPolicy:
        return self.resolve_session_policy(ctx)[0]

    @staticmethod
    def _grants_only(policy: SessionPolicy) -> bool:
        # Full DM policies (including old snapshots) are always saved with all fields.
        return policy.model_fields_set == {"tools", "rules"}

    def resolve_session_policy(self, ctx: Context, *, inherited: bool = False) -> tuple[SessionPolicy, str]:
        policy = self.config.value.policy
        ctx = replace(ctx, role_grants=self.config.value.grants_for_role(ctx.user_tier))
        override = None if inherited else policy.sessions.get(ctx.session)
        dm = None if inherited or override else self.dm_policies.get(ctx.session)
        if override:
            result, source = override, "session"
        elif dm and not self._grants_only(dm):
            result, source = dm, "dm_policy_overrides"
        elif (not inherited or ctx.channel != ctx.session) and (channel := policy.sessions.get(ctx.channel)):
            result, source = channel, "channel"
        elif not ctx.group and (tier_policy := self.config.value.tier_for(ctx.user_tier).policy):
            result, source = tier_policy, "tier"
        elif ctx.group or ctx.session.startswith("group:"):
            result, source = policy.group_default, "group_default"
        elif ctx.owner or ctx.session.startswith("web:"):
            result, source = policy.owner_default, "owner_default"
        else:
            result, source = policy.private_default, "private_default"
        team = self._collaborative(ctx)
        if team and source.endswith("_default"):
            result = result.model_copy(update={"mode": "agent"})
        if dm and self._grants_only(dm) and not result.full_access:
            def allowed(name: str) -> bool:
                tool = self.tool_lookup(name) if self.tool_lookup else None
                category = self.category_override(result, tool.category) if tool else None
                return result.tools.get(name) != "deny" and not (category and category[1] == "deny")

            tools = {k: v for k, v in dm.tools.items() if allowed(k)}
            ids = {r.id for r in result.rules}
            rules = [r for r in dm.rules if r.id not in ids and allowed(r.tool)]
            result = result.model_copy(update={
                "tools": {**result.tools, **tools},
                "rules": rules[:100 - len(result.rules)] + result.rules,
            })
        # User preferences affect approval only. Mode and isolation belong to the session.
        if ctx.user_autonomy and ctx.access.approval_scope != "session":
            preferences = ToolPolicy.model_validate(ctx.user_autonomy)
            result = result.model_copy(update={
                key: getattr(preferences, key) for key in preferences.model_fields_set
            })
        if team or (ctx.user_id and not ctx.owner and ctx.access.granted("shell")):
            result = result.model_copy(update={"shell_workspace_isolation": True})
        if ctx.session.startswith("group:") and self.caps(ctx.channel).force_chat_in_group:
            result = result.model_copy(update={"mode": "chat"})
        return result, source

    def full_access(self, ctx: Context) -> bool:
        return self.tool_policy(ctx).full_access

    def _collaborative(self, ctx: Context) -> bool:
        override = self.dm_policies.get(ctx.session)
        if override or ctx.collaboration_override != "inherit":
            ctx = replace(ctx, collaboration_override=override.collaboration if override else "inherit")
        return self.config.value.collaborative(ctx)

    def _context_for(self, ctx: Context, profile: ToolPolicy, *, active_tool: str = "") -> Context:
        mode = profile.mode if isinstance(profile, SessionPolicy) else "agent"
        override = self.dm_policies.get(ctx.session)
        team = self._collaborative(ctx)
        ctx = replace(
            ctx, mode=mode, full_access=profile.full_access, collaborative=team, active_tool=active_tool,
            role_grants=self.config.value.grants_for_role(ctx.user_tier),
            collaboration_override=override.collaboration if override else "inherit",
        )
        if ctx.background and not ctx.tool_policy:
            ctx = replace(ctx, tool_policy=profile.model_dump())
        if not ctx.subagent_run and (team or ctx.memory_profile.startswith("team:")):
            ctx = replace(ctx, memory_profile=self.config.value.context_memory(ctx))
        return ctx

    def context(self, ctx: Context) -> Context:
        return self._context_for(ctx, self.tool_policy(ctx))

    async def set_execution(self, ctx: Context, update) -> SessionPolicy:
        """Write only the caller's execution policy, never grants or session boundaries."""
        if ctx.access.approval_scope != "session":
            return await self.set_autonomy(ctx, update)

        def apply(current: SessionPolicy):
            selected = update(current)
            if selected is None:
                default, _ = self.resolve_session_policy(ctx, inherited=True)
                if all(getattr(current, k) == getattr(default, k) for k in ("mode", "shell_workspace_isolation", "collaboration")):
                    return None
                selected = default
            return current.model_copy(update={k: getattr(selected, k) for k in ToolPolicy.model_fields})

        return await self.set_session(ctx, apply)

    async def set_autonomy(self, ctx: Context, update) -> SessionPolicy:
        scope = ctx.access.approval_scope
        if scope not in {"user", "group_user"} or not await self.context_valid(ctx):
            raise PublicError("approvals.bindingChanged")
        updated = update(self.session_policy(ctx))
        data = updated.model_dump(include=set(ToolPolicy.model_fields)) if updated else None
        if scope == "group_user":
            data = await self.store.dm.set_group_autonomy(ctx, data)
        elif not await self.store.execute(
            "UPDATE users SET autonomy=?,updated=? WHERE id=? AND tier<>'blocked' "
            "AND EXISTS(SELECT 1 FROM user_identities WHERE user_id=users.id AND channel_ref=?)",
            (json.dumps(data or {}), int(time.time()), ctx.user_id, ctx.channel),
        ):
            raise PublicError("approvals.bindingChanged")
        return self.session_policy(replace(ctx, user_autonomy=data or {}))

    async def _delete_dm_policy(self, session: str) -> None:
        await self.store.execute("DELETE FROM dm_policy_overrides WHERE session=?", (session,))
        self.dm_policies.pop(session, None)

    async def clear_dm_policy(self, session: str) -> None:
        """The dashboard can clear a chat override even after its channel is disabled."""
        async with self.policy_lock:
            await self._delete_dm_policy(session)

    async def set_session(
        self,
        ctx: Context,
        value: SessionPolicy | Callable[[SessionPolicy], SessionPolicy | None],
        *,
        approver: Context | None = None,
        grant_only: bool = False,
    ) -> SessionPolicy:
        if ctx.background:
            raise PublicError("approvals.proactiveDefaultsOnly")
        async with self.policy_lock:
            if (
                ctx.session.startswith(("sess:", "private:"))
                and await self.store.dm.session(ctx.session)
                and ctx.session not in self.config.value.policy.sessions
            ):
                async with self.config.lock:
                    if not self.config.value.adapter_context_valid(approver or ctx):
                        raise PublicError("approvals.bindingChanged")
                    current = self.dm_policies.get(ctx.session)
                    sparse = grant_only and (current is None or self._grants_only(current))
                    base = (current or SessionPolicy(tools={}, rules=[])) if sparse else self.session_policy(ctx)
                    update = value(base) if callable(value) else value
                    if update is None or (sparse and not update.tools and not update.rules):
                        await self._delete_dm_policy(ctx.session)
                    else:
                        await self.store.execute(
                            "INSERT INTO dm_policy_overrides VALUES(?,?) ON CONFLICT(session) DO UPDATE SET data=excluded.data",
                            (ctx.session, update.model_dump_json(exclude_unset=sparse)),
                        )
                        self.dm_policies[ctx.session] = update
                    return self.session_policy(ctx)
            while True:
                version = self.config.version
                settings = self.config.value.model_copy(deep=True)
                if not settings.adapter_context_valid(approver or ctx):
                    raise PublicError("approvals.bindingChanged")
                base = settings.policy.sessions.get(ctx.session) if grant_only else None
                update = value(base or self.session_policy(ctx)) if callable(value) else value
                if update is None:
                    settings.policy.sessions.pop(ctx.session, None)
                else:
                    settings.policy.sessions[ctx.session] = update
                try:
                    await self.config.save(settings, expected_version=version)
                except ConfigRevisionConflict:
                    continue
                if update is None and ctx.session in self.dm_policies:
                    await self._delete_dm_policy(ctx.session)
                return self.session_policy(ctx)

    def tool_policy(self, ctx: Context) -> ToolPolicy:
        if ctx.background:
            return (ToolPolicy.model_validate(ctx.tool_policy) if ctx.tool_policy
                    else self.config.value.policy.proactive_default)
        return self.session_policy(ctx)

    @staticmethod
    def category_override(profile: ToolPolicy, category: str) -> tuple[str, str] | None:
        """解析分组策略覆写；MCP / 插件工具支持精确分组与总分组回落。"""
        if profile.full_access or not category:
            return None
        if category in profile.categories:
            return category, profile.categories[category]
        prefix, sep, _ = category.partition(":")
        if sep and prefix in {"mcp", "plugin"} and prefix in profile.categories:
            return prefix, profile.categories[prefix]
        return None

    @staticmethod
    def effective_risk(tool: Tool, assessment: ActionAssessment | None) -> str:
        """计算有效风险等级：评估结果仅允许维持或升级，不得低于工具声明风险。"""
        if (
            assessment is not None
            and assessment.risk in RISK_RANK
            and RISK_RANK[assessment.risk] >= RISK_RANK.get(tool.risk, 3)
        ):
            return assessment.risk
        return tool.risk

    @staticmethod
    def rule_grant_target(
        tool_name: str, assessment: ActionAssessment | None
    ) -> tuple[str, str]:
        """当调用具备安全规则授权资格时，返回 (action_prefix, 展示名称)。"""
        if assessment is None or not assessment.safe_for_rule_grant or not assessment.action_key:
            return "", ""
        key = assessment.action_key
        if key.startswith("shell:"):
            label = key.removeprefix("shell:").replace(":", " ").strip()
        else:
            label = key
        return key, label or tool_name

    def _command(self, tool: Tool, assessment: ActionAssessment | None = None) -> bool:
        if tool.service and tool.service.command:
            return True
        if assessment and assessment.delegate_tool and self.tool_lookup:
            target = self.tool_lookup(assessment.delegate_tool)
            return bool(target and target.service and target.service.command)
        return False

    def assess_call(self, ctx: Context, tool: Tool, args: dict[str, Any]) -> ActionAssessment:
        """普通工具无需提供 assess，Shell 的命令扫描集中在此处。"""
        info = tool.assess(ctx, args) if tool.assess else ActionAssessment()
        if not self._command(tool):
            return info
        cmd = str(args.get("command", "")).strip()
        guard = info.sensitive_guard or command_touches_sensitive(cmd)
        if tool.assess is None:
            scan = scan_shell_command(cmd)
            return ActionAssessment(
                action_key=scan.action_key,
                summary=deterministic_summary(tool, args),
                sensitive_guard=guard,
                safe_for_rule_grant=scan.safe_for_rule_grant and not guard,
            )
        return replace(info, sensitive_guard=guard, safe_for_rule_grant=info.safe_for_rule_grant and not guard)

    def can_offer_grant(
        self, ctx: Context, tool: Tool, info: ActionAssessment | None, boundary: str,
    ) -> bool:
        """Web 审批记录与 IM 菜单共享授权选项；执行授权时另行校验当前策略。"""
        return (
            boundary == "system" and not ctx.background and not ctx.require_manual_approval
            and self.caps(ctx.channel).can_grant_permanent
            and not (info and info.sensitive_guard)
            and (not self._command(tool) or bool(self.rule_grant_target(tool.name, info)[0]))
        )

    def _rule_matches(
        self, rule: PolicyRule, tool: Tool, assessment: ActionAssessment | None
    ) -> bool:
        """判断单条声明式规则是否命中当前工具及参数评估结果。"""
        if rule.tool and not fnmatch.fnmatchcase(tool.name, rule.tool):
            return False
        if rule.category:
            cat = tool.category
            if cat != rule.category and not (
                rule.category in {"mcp", "plugin"} and cat.startswith(rule.category + ":")
            ):
                return False
        if rule.read_only is not None and tool.read_only != rule.read_only:
            return False
        if rule.action_prefix:
            if assessment is None or not action_prefix_matches(
                assessment.action_key, rule.action_prefix
            ):
                return False
            # 对 shell 的放行/自动规则，必须已通过词法安全扫描（防 && / $() 绕过前缀规则）。
            if rule.effect != "deny" and self._command(tool, assessment) and not assessment.safe_for_rule_grant:
                return False
        return True

    def _match_policy_rule(
        self, profile: ToolPolicy, tool: Tool, assessment: ActionAssessment | None
    ) -> PolicyRule | None:
        """按“deny 规则恒优先，其余按声明顺序首条命中”匹配细粒度规则。"""
        rules = getattr(profile, "rules", ())
        for rule in rules:
            if rule.effect == "deny" and self._rule_matches(rule, tool, assessment):
                return rule
        for rule in rules:
            if rule.effect != "deny" and self._rule_matches(rule, tool, assessment):
                return rule
        return None

    def configured(
        self,
        ctx: Context,
        tool: Tool,
        *,
        effective_risk: str | None = None,
        assessment: ActionAssessment | None = None,
    ) -> str:
        return self._configured(self.tool_policy(ctx), tool, assessment, effective_risk or tool.risk)[0]

    def _configured(
        self, profile: ToolPolicy, tool: Tool, assessment: ActionAssessment | None, risk: str,
    ) -> tuple[str, str, str, str]:
        """返回配置值及其来源，供目录、运行时和授权指纹共用。"""
        if profile.full_access:
            return "allow", "full_access", "", "preset:full_access"
        if rule := self._match_policy_rule(profile, tool, assessment):
            return rule.effect, "rule", rule.id, f"rule:{rule.id}"
        if tool.name in profile.tools:
            return profile.tools[tool.name], "tool", "", f"tool:{tool.name}"
        if cat := self.category_override(profile, tool.category):
            return cat[1], "category", "", f"category:{cat[0]}"
        return profile.risks.for_risk(risk), "risk", "", f"risk:{risk}"

    def _gate(
        self, ctx: Context, tool: Tool, profile: ToolPolicy, args: dict | None,
    ) -> PermissionTrace | None:
        # 先确认请求仍属于当前绑定，避免旧会话继承其他用户的授权。
        if ctx.user_tier == "blocked":
            return PermissionTrace("deny", "capability", effective_risk=tool.risk, reason="blocked")
        if not self.config.value.adapter_context_valid(ctx):
            return PermissionTrace(
                "deny", "adapter", effective_risk=tool.risk, reason="adapter_invalid"
            )
        if (
            ctx.subagent_run
            and not ctx.background
            and (self.config.value.context_memory(ctx) != ctx.memory_profile)
        ):
            return PermissionTrace(
                "deny", "adapter", effective_risk=tool.risk, reason="memory_profile_mismatch"
            )
        service = tool.service

        # L1 applies to every approval preset, including full_access.
        if not ctx.access.tool_granted(tool):
            rule = ctx.access.grant_rule(tool.name, tool.category)
            source = rule[0] if rule else "default"
            return PermissionTrace("deny", "capability", effective_risk=tool.risk, reason=f"grant_{source}")
        isolation = ctx.collaborative or isinstance(profile, SessionPolicy) and profile.shell_workspace_isolation
        if self._command(tool) and not ctx.owner and not isolation:
            return PermissionTrace("deny", "isolation", effective_risk=tool.risk, reason="isolation")
        policy = self.config.value.policy
        if not ctx.background and ctx.mode != "agent" and not tool.chat:
            return PermissionTrace(
                "deny", "mode", effective_risk=tool.risk, reason="chat_mode"
            )
        if (ctx.background or ctx.routine_event) and tool.interactive:
            return PermissionTrace(
                "deny", "interactive", effective_risk=tool.risk, reason="background_interactive"
            )
        if ctx.allowed_tools is not None and tool.name not in ctx.allowed_tools:
            reason = "not_in_allowed_tools"
            if ctx.subagent_run:
                reason = "nested" if tool.category == "subagent" else "subagent_tools"
            return PermissionTrace("deny", "allowed_tools", effective_risk=tool.risk, reason=reason)
        if service and service.available and not service.available(ctx):
            why = service.unavailable_reason
            return PermissionTrace("deny", "available", effective_risk=tool.risk, reason=why() if callable(why) else why)
        if tool.available and not tool.available(ctx):
            return PermissionTrace("deny", "available", effective_risk=tool.risk, reason="unavailable")
        if args is not None and service and service.limit and (reason := service.limit(ctx, args)):
            return PermissionTrace("deny", "guard", effective_risk=tool.risk, reason=reason)
        if any(fnmatch.fnmatchcase(tool.name, x) for x in policy.denied_tools):
            return PermissionTrace(
                "deny", "legacy", effective_risk=tool.risk, reason="denied_tools"
            )
        for scope, names in policy.scope_tools.items():
            if fnmatch.fnmatchcase(ctx.session, scope) and not any(
                fnmatch.fnmatchcase(tool.name, n) for n in names
            ):
                return PermissionTrace(
                    "deny", "legacy", effective_risk=tool.risk, reason="scope_tools"
                )

        return None

    def evaluate(
        self, ctx: Context, tool: Tool, args: dict[str, Any] | None = None,
    ) -> tuple[PermissionDecision, PermissionTrace]:
        """无副作用的目录或调用预览，不触发审批和租约消费。"""
        trace = self._evaluate(ctx, tool, args).trace
        return trace.decision, trace

    def _evaluate(
        self, ctx: Context, tool: Tool, args: dict[str, Any] | None,
        *, depth: int = 0, dispatch: bool = False,
    ) -> _Evaluation:
        profile = self.tool_policy(ctx)
        ctx = self._context_for(ctx, profile, active_tool=tool.name)
        if gate := self._gate(ctx, tool, profile, args):
            return _Evaluation(ctx, gate)
        if args is not None and tool.service and tool.service.manual_approval:
            if tool.service.manual_approval(ctx, args):
                ctx = replace(ctx, require_manual_approval=True)

        # L2：参数级评估（仅运行时传入 args 时执行）
        assessment = self.assess_call(ctx, tool, args) if args is not None else None
        eff_risk = self.effective_risk(tool, assessment)
        action_key = assessment.action_key if assessment else ""
        guard = assessment.sensitive_guard if assessment else ""

        perm, layer, rule_id, reason = self._configured(profile, tool, assessment, eff_risk)
        decision = _to_decision(perm)
        delegated = False
        d_decision: PermissionDecision | None = None

        # 复合工具取更严格的结论。只有声明了内部校验的包装器才能交由目标完成审批。
        if assessment is not None and assessment.delegate_tool and depth < 2:
            target = self.tool_lookup(assessment.delegate_tool) if self.tool_lookup else None
            if target is not None:
                child = self._evaluate(ctx, target, assessment.delegate_args, depth=depth + 1)
                d_trace = child.trace
                d_decision = d_trace.decision
                if dispatch and assessment.delegate_checked_by_handler and d_decision != "deny":
                    # 区分包装器自身的默认权限与目标动作提升的风险。
                    explicit = layer != "risk"
                    own = decision if explicit else _to_decision(profile.risks.for_risk(tool.risk))
                    delegated = DECISION_RANK[own] <= DECISION_RANK[d_decision]
                    if delegated and explicit and own == "approve" and self.lease_granted(
                        ctx, target, assessment.delegate_args or {}, assessment=child.assessment,
                    ):
                        delegated = False
                if d_trace.sensitive_guard and not guard:
                    guard = d_trace.sensitive_guard
                if RISK_RANK.get(d_trace.effective_risk, -1) > RISK_RANK.get(eff_risk, -1):
                    eff_risk = d_trace.effective_risk
                if DECISION_RANK[d_decision] > DECISION_RANK[decision]:
                    decision, layer, rule_id, reason = (
                        d_decision,
                        "delegate",
                        "",
                        f"delegate:{target.name}",
                    )
            elif self.tool_lookup is not None and not assessment.delegate_checked_by_handler:
                decision, layer, rule_id, reason = (
                    "deny",
                    "delegate",
                    "",
                    f"delegate_missing:{assessment.delegate_tool}",
                )

        # L4：敏感资源守卫与强制单次人工审批
        if guard:
            if self._command(tool, assessment) and ctx.owner and not ctx.collaborative:
                if decision in {"allow", "auto"}:
                    decision, layer, rule_id, reason = "approve", "guard", "", guard
            else:
                decision, layer, rule_id, reason = "deny", "guard", "", guard
        if ctx.require_manual_approval and decision in {"allow", "auto"}:
            decision, layer, rule_id, reason = (
                "approve",
                "guard",
                "",
                "require_manual_approval",
            )

        if delegated and layer == "guard" and decision != d_decision:
            delegated = False
        trace = PermissionTrace(
            decision=decision,
            layer=layer,
            rule_id=rule_id,
            effective_risk=eff_risk,
            action_key=action_key,
            sensitive_guard=guard,
            reason=reason,
        )
        return _Evaluation(ctx, trace, assessment, delegated)

    def decision(self, ctx: Context, tool: Tool) -> str:
        return self.evaluate(ctx, tool)[0]

    async def auto_review(
        self, ctx: Context, tool: Tool, args: dict, *, assessment: ActionAssessment | None = None,
        trace: PermissionTrace | None = None, history: ReviewHistory | None = None,
    ) -> None:
        if history is not None and history.pending_input:
            raise PublicError("approvals.inputChanged")
        key = uid()[:10]
        secrets = self.secrets
        body = {
            "tool": tool.name,
            "args": scrub(args, secrets),
            "hash": fingerprint(
                [ctx.session, ctx.memory_profile, ctx.subagent_run, tool.name, args]
            ),
            **({"subagent_run": ctx.subagent_run} if ctx.subagent_run else {}),
            "status": "pending",
            "reviewer": "model",
            "turn": ctx.turn,
            "expires": now().timestamp() + self.config.value.policy.approval_timeout,
        }
        await self.store.put("approval", key, body, ctx.session)
        review = None
        cfg = self.config.value.with_session_routes(ctx.session, deep=True)
        cfg.routes["approval"] = cfg.routes.get("approval") or cfg.routes.get("light", [])
        try:
            if self.llm is None:
                raise PublicError("approvals.autoUnavailable")
            # Direct calls outside an Agent turn have no live conversation.
            messages = (
                history.select(body["args"]) if history is not None
                else await self.store.review_history(ctx.session, ctx.turn, ctx.memory_profile)
            )
            trace = trace or self.evaluate(ctx, tool, args)[1]
            spec = tool.spec()["function"]
            request = {
                "session": ctx.session,
                **({"subagent_run": ctx.subagent_run} if ctx.subagent_run else {}),
                "channel": ctx.channel,
                "actor": ctx.actor,
                "owner": ctx.owner,
                "group": ctx.group,
                "mode": ctx.mode,
                "background": ctx.background,
                "scheduled": bool(ctx.routine_event),
                "tool": spec["name"],
                "description": scrub(spec["description"], secrets),
                "parameters": spec["parameters"],
                "risk": trace.effective_risk,
                "permission": trace.reason,
                "action_key": scrub(trace.action_key, secrets),
                "summary": scrub(assessment.summary, secrets) if assessment else "",
                "arguments": body["args"],
                "conversation": [_review_message(m, secrets) for m in messages],
            }
            signature = fingerprint([body["hash"], ctx.turn, cfg.routes["approval"], request])
            now_mono = time.monotonic()
            cached = self.review_cache.get(signature)
            if cached is not None and cached[0] > now_mono:
                body.update(
                    status="approved", reason=t("approvals.reuse", value=cached[1])
                )
            else:
                started = time.monotonic()
                async with asyncio.timeout(cfg.policy.approval_timeout):
                    review = await self.decision_review(request, cfg)
                    if review is None:
                        review = await self.text_review(request, cfg)
                body.update(
                    status="approved" if review.allow else "denied",
                    reason=review.reason,
                    elapsed=round(time.monotonic() - started, 2),
                )
        except asyncio.CancelledError:
            body.update(status="cancelled", reason=t("approvals.cancelled"))
            await self.store.put("approval", key, body, ctx.session)
            raise
        except PublicError as exc:
            body.update(status="denied", reason=t("approvals.autoFailedError", exc=describe_error(exc)))
        except Exception:
            body.update(status="denied", reason=t("approvals.autoFailed"))
        body["reason"] = scrub(body["reason"], secrets)
        await self.store.put("approval", key, body, ctx.session)
        # A correction can arrive during model inference or the final database write.
        # Return to the Agent loop before executing or caching an obsolete approval.
        if body["status"] == "approved" and history is not None and history.pending_input:
            body.update(status="cancelled", reason=t("approvals.inputChanged"))
            await self.store.put("approval", key, body, ctx.session)
            raise PublicError("approvals.inputChanged")
        elapsed = t("approvals.elapsed", elapsed=body['elapsed']) if "elapsed" in body else ""
        (log.log if body["status"] == "approved" else log.warning)(
            t("approvals.autoResult", verdict=t("approvals.verdict.approved") if body['status'] == 'approved' else t("approvals.verdict.denied"), name=tool.name, args=brief(body["args"], 80), reason=brief(body['reason'], 120), elapsed=elapsed),
            describe_session(ctx.session, self.store),
        )
        if body["status"] != "approved":
            raise PublicError(t("approvals.autoDenied") + body["reason"])
        # 审批结果写入后再校验一次。缓存和执行使用同一结论，不跨 await 复用。
        current = self.evaluate(ctx, tool, args)[0]
        if current not in {"auto", "allow"}:
            raise PublicError("approvals.changedDuring")
        if review is not None and current == "auto":
            ttl = time.monotonic() + 60
            memo = brief(body["reason"], 120)
            self.review_cache[signature] = (ttl, memo)
            if len(self.review_cache) > 200:
                self.review_cache = {
                    k: v for k, v in self.review_cache.items() if v[0] > time.monotonic()
                }

    async def decision_review(self, request: dict, cfg) -> Review | None:
        """Jev-style decision models in the approval route; None hands over to text models.

        Only an approval at the allow threshold is final, so an unsure decision model never
        approves alone; denials and unsure verdicts follow approval_on_deny / _on_unsure.
        """
        assert self.llm is not None
        answers = await self.llm.decide(
            "approval",
            request,
            {
                "verdict": {
                    "type": "choice",
                    "instructions": prompt_text("APPROVAL_CRITERIA", "en"),
                    "criteria": {
                        "allow": "The call matches the user's explicit request; risk acceptable",
                        "deny": "Overreach, unrequested side effects, or insufficient grounds",
                    },
                }
            },
            settings=cfg,
        )
        if answers is None:
            return None
        try:
            probabilities = answers["verdict"]["probabilities"]
            allow = float(probabilities.get("allow", 0))
            deny = float(probabilities.get("deny", 0))
        except (KeyError, TypeError, ValueError, AttributeError):
            log.warning("approvals.log.decisionIncomplete")
            return None
        policy = cfg.policy
        if allow >= policy.approval_allow_threshold and allow >= deny:
            return Review(allow=True, reason=t("approvals.jev.approved", allow=allow))
        if deny >= policy.approval_deny_threshold:
            verdict, action = t("approvals.jev.denied"), policy.approval_on_deny
        else:
            verdict, action = t("approvals.jev.unsure"), policy.approval_on_unsure
        if action == "fallback":
            log.log(Text("approvals.log.jevHandoff", verdict=verdict, allow=allow))
            return None
        return Review(allow=False, reason=t("approvals.jev.verdict", verdict=verdict, allow=allow))

    async def text_review(self, request: dict, cfg) -> Review:
        assert self.llm is not None
        reply = await self.llm.complete(
            "approval",
            prompt_text("APPROVAL_REVIEW"),
            [{"role": "user", "content": canonical(request)}],
            [],
            settings=cfg,
        )
        return Review.model_validate(json.loads(reply.text))

    def watch_fingerprint(self, ctx: Context, tool: Tool, args: dict) -> str:
        return fingerprint([ctx.session, ctx.actor, ctx.memory_profile, tool.name, tool.plugin,
                            tool.risk, tool.schema, self.configured(ctx, tool), args])

    async def authorize(
        self, ctx: Context, tool: Tool, args: dict, *, watch_grant: dict | None = None,
        history: ReviewHistory | None = None,
    ) -> Context:
        """工具实际执行的唯一授权入口。等待期间策略可能变化，返回刷新后的上下文。"""
        ctx = await self._live_origin(ctx)
        result = self._evaluate(ctx, tool, args, dispatch=True)
        result.ensure_permitted()
        if tool.service and tool.service.preflight:
            await tool.service.preflight(result.context, args)
        if watch_grant is not None:
            if (
                not tool.read_only or (tool.service and not tool.service.watchable)
                or watch_grant.get("hash") != self.watch_fingerprint(result.context, tool, args)
            ):
                raise PublicError("watch.grantInvalid")
        elif not result.delegated and result.trace.decision != "allow":
            await self._review(tool, args, result, history)
            current = await self._live_origin(result.context)
            refreshed = self._evaluate(current, tool, args, dispatch=True)
            refreshed.ensure_permitted()
            return refreshed.context
        return result.context

    async def context_valid(self, ctx: Context) -> bool:
        """Revalidate a live turn against current DM overrides and the verified sender."""
        if ctx.turn and ctx.collaborative != self._collaborative(ctx):
            return False
        if ctx.channel_ref and ctx.user_id:
            return await self.store.dm.identity_valid(ctx)
        return True

    async def _live_origin(self, ctx: Context) -> Context:
        # A permanent grant can change the caller's approval preference mid-turn.
        if ctx.access.approval_scope == "group_user":
            if ctx.turn and ctx.collaborative != self._collaborative(ctx):
                raise PublicError("approvals.bindingChanged")
            return await self.store.dm.refresh_group_autonomy(ctx)
        if not await self.context_valid(ctx):
            raise PublicError("approvals.bindingChanged")
        return ctx

    async def check(self, ctx: Context, tool: Tool, args: dict) -> None:
        """斜杠命令、Watch 等直接校验目标时，始终由本次调用完成审批。"""
        ctx = await self._live_origin(ctx)
        result = self._evaluate(ctx, tool, args)
        result.ensure_permitted()
        if tool.service and tool.service.preflight:
            await tool.service.preflight(result.context, args)
        if result.trace.decision != "allow":
            await self._review(tool, args, result)

    async def _review(
        self, tool: Tool, args: dict, result: _Evaluation, history: ReviewHistory | None = None,
    ) -> None:
        ctx, trace = result.context, result.trace
        decision = trace.decision
        assessment = result.assessment
        assert assessment is not None
        if trace.sensitive_guard and not assessment.sensitive_guard:
            assessment = replace(assessment, sensitive_guard=trace.sensitive_guard)
        if trace.sensitive_guard:
            log.log("approvals.log.secretFile", describe_session(ctx.session, self.store))
        if not trace.sensitive_guard and self.lease_granted(
            ctx, tool, args, assessment=assessment
        ):
            log.log(Text("approvals.log.quickGrant", name=tool.name), describe_session(ctx.session, self.store))
            return
        if decision == "auto":
            await self.auto_review(ctx, tool, args, assessment=assessment, trace=trace, history=history)
            return
        if ctx.routine_event and not ctx.owner:
            raise PublicError("approvals.scheduledManual")
        boundary = "workspace" if not ctx.owner and not ctx.background else "system"
        thread = {}
        if boundary == "workspace":
            if not ctx.user_id:
                raise PublicError("approvals.policyDenied")
            if ctx.group:
                rows = await self.store.query(
                    "SELECT channel_ref FROM user_identities JOIN users ON users.id=user_id "
                    "WHERE user_id=? AND reachable=1 AND tier<>'blocked' "
                    "ORDER BY (channel_ref=preferred_channel) DESC,last_seen DESC", (ctx.user_id,),
                )
                target = next((r["channel_ref"] for r in rows if not self.approval_endpoint
                               or self.approval_endpoint(r["channel_ref"])), "")
                if not target:
                    raise PublicError("approvals.noPersonalChannel")
            else:
                target = ctx.channel
                thread = await self.store.dm.session(ctx.session)
                if thread.get("bound_user") != ctx.user_id or thread["tier"] == "blocked":
                    raise PublicError("approvals.bindingChanged")
        else:
            target = self.approval_target(ctx)
        key = uid()[:10]
        future = asyncio.get_running_loop().create_future()
        self.pending[key] = future
        self._pending_scope[key] = ctx.session
        self._pending_review[key] = (ctx, boundary)
        grant_prefix, grant_label = self.rule_grant_target(tool.name, assessment)
        can_grant = self.can_offer_grant(ctx, tool, assessment, boundary)
        body = {
            "tool": tool.name,
            "args": args,
            "hash": fingerprint([ctx.session, ctx.memory_profile, tool.name, args]),
            "status": "pending",
            "expires": now().timestamp() + self.config.value.policy.approval_timeout,
            "turn": ctx.turn,
            "reviewer": "human",
            "boundary": boundary,
            "user_id": ctx.user_id,
            "channel_ref": target if boundary == "workspace" else ctx.channel,
            "actor_name": ctx.actor_name,
            "session_title": thread.get("title", ""),
            "risk": trace.effective_risk or tool.risk,
            "reason": "",
            "batch": "",
            **({"subagent_run": ctx.subagent_run} if ctx.subagent_run else {}),
            **({"goal_id": ctx.goal_id} if ctx.goal_id else {}),
            **({"require_manual_approval": True} if ctx.require_manual_approval else {}),
            **({"sensitive_guard": trace.sensitive_guard} if trace.sensitive_guard else {}),
            **(
                {
                    "can_grant": True,
                    **({"grant_prefix": grant_prefix} if grant_prefix else {}),
                    **({"grant_label": grant_label} if grant_label else {}),
                }
                if can_grant
                else {}
            ),
        }
        where = describe_session(ctx.session, self.store)
        try:
            await self.store.put("approval", key, body, ctx.session)
            log.log(Text("approvals.log.waiting", key=key, name=tool.name, brief=brief(args, 80)), where)
            await self.menu.submit(ctx, tool, args, key, assessment=assessment, target=target,
                                   title=thread.get("title", ""), boundary=boundary)
            if not future.done():
                await approval_notice(ctx, tool.name)
            async with asyncio.timeout(self.config.value.policy.approval_timeout):
                outcome = await future
            approved, feedback = outcome if isinstance(outcome, tuple) else (bool(outcome), "")
            if not approved:
                log.log(Text("approvals.log.ownerDenied", name=tool.name), where)
                raise ApprovalDenied(feedback)
            log.log(Text("approvals.log.ownerApproved", name=tool.name), where)
            if self.evaluate(ctx, tool, args)[0] not in {"approve", "allow", "auto"}:
                raise PublicError("approvals.changedDuring")
        except TimeoutError:
            log.warning(Text("approvals.log.timeout", key=key, name=tool.name), where)
            await self._end_waiting(key, "expired")
            raise PublicError("approvals.timedOut") from None
        except asyncio.CancelledError:
            await self._end_waiting(key, "cancelled")
            raise
        finally:
            self.pending.pop(key, None)
            self._pending_scope.pop(key, None)
            self._pending_review.pop(key, None)

    def _prune_leases(self) -> None:
        now_mono = time.monotonic()
        expired = [k for k, lease in self.leases.items() if lease.expires_at <= now_mono]
        for k in expired:
            self.leases.pop(k, None)

    def _lease_matches_call(
        self, lease: GrantLease, ctx: Context, tool: Tool, assessment: ActionAssessment
    ) -> bool:
        if lease.scope_kind == "session":
            if lease.scope_id != ctx.session:
                return False
        elif lease.scope_kind == "turn":
            if not ctx.turn or lease.scope_id != ctx.turn:
                return False
        elif lease.scope_kind == "goal":
            if not ctx.goal_id or lease.scope_id != ctx.goal_id:
                return False
        else:
            return False
        if not (lease.tool or lease.category or lease.action_prefix):
            return False
        if lease.tool and tool.name != lease.tool:
            return False
        if lease.category:
            cat = tool.category
            if cat != lease.category and not (
                lease.category in {"mcp", "plugin"} and cat.startswith(lease.category + ":")
            ):
                return False
        if lease.action_prefix:
            if not action_prefix_matches(assessment.action_key, lease.action_prefix):
                return False
            if self._command(tool, assessment):
                if not assessment.safe_for_rule_grant:
                    return False
        return True

    def lease_granted(
        self,
        ctx: Context,
        tool: Tool,
        args: dict,
        *,
        assessment: ActionAssessment | None = None,
    ) -> GrantLease | None:
        """检查当前调用是否命中未过期且安全的活跃租约（会话 / Turn / Goal 级）。"""
        if ctx.background or ctx.require_manual_approval or (ctx.user_id and not ctx.owner):
            return None
        info = assessment or self.assess_call(ctx, tool, args)
        if info.sensitive_guard or (
            self._command(tool) and command_touches_sensitive(str(args.get("command", "")))
        ):
            return None
        self._prune_leases()
        for lease in self.leases.values():
            if self._lease_matches_call(lease, ctx, tool, info):
                return lease
        # 兼容直接写入 self.quick 的既有单测调用。
        key = (ctx.session, tool.name)
        expires = self.quick.get(key, 0)
        if expires > time.monotonic():
            return GrantLease(
                id=f"quick:{tool.name}",
                scope_kind="session",
                scope_id=ctx.session,
                session=ctx.session,
                tool=tool.name,
                expires_at=expires,
            )
        self.quick.pop(key, None)
        return None

    def quick_granted(self, ctx: Context, tool: Tool, args: dict) -> bool:
        return self.lease_granted(ctx, tool, args) is not None

    def grant_lease(
        self,
        *,
        scope_kind: LeaseScope,
        scope_id: str,
        session: str,
        tool: str = "",
        category: str = "",
        action_prefix: str = "",
        ttl: float = QUICK_SECONDS,
        granted_by: str = "",
        label: str = "",
    ) -> GrantLease:
        """创建或刷新一条内存态临时权限租约（同类范围自动去重续期）。"""
        self._prune_leases()
        expires_at = time.monotonic() + ttl
        for existing in self.leases.values():
            if (
                existing.scope_kind == scope_kind
                and existing.scope_id == scope_id
                and existing.tool == tool
                and existing.category == category
                and existing.action_prefix == action_prefix
            ):
                updated = GrantLease(
                    id=existing.id,
                    scope_kind=scope_kind,
                    scope_id=scope_id,
                    session=session,
                    tool=tool,
                    category=category,
                    action_prefix=action_prefix,
                    expires_at=expires_at,
                    granted_by=granted_by or existing.granted_by,
                    label=label or existing.label,
                )
                self.leases[existing.id] = updated
                return updated
        lease_id = f"lease:{uid()[:8]}"
        lease = GrantLease(
            id=lease_id,
            scope_kind=scope_kind,
            scope_id=scope_id,
            session=session,
            tool=tool,
            category=category,
            action_prefix=action_prefix,
            expires_at=expires_at,
            granted_by=granted_by,
            label=label,
        )
        self.leases[lease_id] = lease
        return lease

    def active_leases(self, approver: Context | None = None) -> list[dict]:
        """返回当前未过期的活跃租约列表（供 /grants 与 WebUI 展示和撤销）。"""
        self._prune_leases()
        now_mono = time.monotonic()
        items: list[dict] = []
        for lease in self.leases.values():
            if approver is not None and lease.session and not self.can_review(lease.session, approver):
                continue
            items.append(
                {
                    "id": lease.id,
                    "scope": lease.session,
                    "scope_kind": lease.scope_kind,
                    "scope_id": lease.scope_id,
                    "tool": lease.tool,
                    "category": lease.category,
                    "action_prefix": lease.action_prefix,
                    "label": lease.label or lease.action_prefix or lease.tool or lease.category,
                    "remaining_seconds": max(1, round(lease.expires_at - now_mono)),
                    "granted_by": lease.granted_by,
                }
            )
        return items

    def revoke_lease(self, ctx: Context, lease_id: str) -> GrantLease | None:
        """按 ID 撤销活跃租约并校验审阅权限。"""
        self._prune_leases()
        lease = self.leases.get(lease_id)
        if lease is None:
            return None
        if lease.session and not self.can_review(lease.session, ctx):
            raise PublicError("approvals.sessionInvalid")
        self.leases.pop(lease_id, None)
        if lease.scope_kind == "session" and lease.tool and not lease.action_prefix:
            self.quick.pop((lease.session or lease.scope_id, lease.tool), None)
        return lease

    def revoke_scope_leases(self, scope_kind: LeaseScope, scope_id: str) -> int:
        """撤销指定作用域（如结束的 Goal 或取消的 Turn）的全部临时租约。"""
        if not scope_id:
            return 0
        matched = [
            lease_id
            for lease_id, lease in self.leases.items()
            if lease.scope_kind == scope_kind and lease.scope_id == scope_id
        ]
        for lease_id in matched:
            lease = self.leases.pop(lease_id, None)
            if (
                lease is not None
                and lease.scope_kind == "session"
                and lease.tool
                and not lease.action_prefix
            ):
                self.quick.pop((lease.session or lease.scope_id, lease.tool), None)
        return len(matched)

    def _pending_matches_grant(
        self, row: dict, ctx: Context, tool_name: str, action_prefix: str,
    ) -> bool:
        if row.get("boundary") == "workspace" or row.get("status") != "pending" or row.get("tool") != tool_name:
            return False
        if row.get("require_manual_approval") or row.get("sensitive_guard"):
            return False
        tool = self.tool_lookup(tool_name) if self.tool_lookup else None
        if tool is None:
            return False
        info = self.assess_call(ctx, tool, row.get("args") or {})
        if info.sensitive_guard:
            return False
        return not action_prefix or (
            (not self._command(tool, info) or info.safe_for_rule_grant)
            and action_prefix_matches(info.action_key, action_prefix)
        )

    async def grant_quick(
        self,
        session: str,
        tool: str,
        *,
        menu_target: str | None = None,
        action_prefix: str = "",
        scope_kind: LeaseScope = "session",
        scope_id: str = "",
        ttl: float = QUICK_SECONDS,
        label: str = "",
    ) -> GrantLease:
        async with self.config.lock:
            if menu_target is not None and not self.approval_target_current(menu_target):
                raise PublicError("approvals.menuExpired")
            target_scope_id = scope_id or session
            lease = self.grant_lease(
                scope_kind=scope_kind,
                scope_id=target_scope_id,
                session=session,
                tool=tool,
                action_prefix=action_prefix,
                ttl=ttl,
                granted_by=menu_target or "web:owner",
                label=label,
            )
            if scope_kind == "session" and not action_prefix:
                self.quick[(session, tool)] = lease.expires_at
        ctx = await self.stored_target_context(session)
        for row in await self.store.list("approval", scope=session):
            if scope_kind == "goal" and row.get("goal_id") != target_scope_id:
                continue
            if not self._pending_matches_grant(row, ctx, tool, action_prefix):
                continue
            try:
                await self.resolve(row["id"], True)
            except PublicError:
                continue
        return lease

    @staticmethod
    def _rule_id_for(tool: str, action_prefix: str) -> str:
        raw = f"grant:{action_prefix or tool}"
        cleaned = re.sub(r"[^A-Za-z0-9:_-]+", "_", raw)[:64]
        return cleaned or f"grant:{uid()[:8]}"

    async def grant_permanent(
        self,
        session: str,
        tool: str,
        risk: str,
        reason: str,
        *,
        menu_target: str | None = None,
        origin: Context | None = None,
        action_prefix: str = "",
        label: str = "",
    ) -> str:
        if menu_target:
            owner_id = self.config.value.approval_target_owner(menu_target)
            approver = Context(menu_target, owner_id, "agent", owner=True)
        else:
            approver = Context("web:owner", "owner", "agent", owner=True)
        ctx = origin or await self.stored_target_context(session)
        if ctx.session != session or (ctx.group and (not ctx.owner or ctx.access.approval_scope != "group_user")):
            raise PublicError("approvals.policyDenied")
        rule_id = self._rule_id_for(tool, action_prefix) if action_prefix else ""
        display = label or action_prefix or tool

        def grant(profile: SessionPolicy) -> SessionPolicy:
            if menu_target is not None and not self.approval_target_current(menu_target):
                raise PublicError("approvals.menuExpired")
            updated = profile.model_copy(deep=True)
            if action_prefix:
                updated.rules = [r for r in updated.rules if r.id != rule_id]
                while len(updated.rules) >= 100:
                    # 超出规则上限时仅淘汰最旧的非 deny 授权规则，绝不静默删掉用户设置的 deny 规则
                    evict = next(
                        (
                            idx
                            for idx in range(len(updated.rules) - 1, -1, -1)
                            if updated.rules[idx].id.startswith("grant:")
                            and updated.rules[idx].effect != "deny"
                        ),
                        None,
                    )
                    if evict is None:
                        raise PublicError("approvals.policyDenied")
                    updated.rules.pop(evict)
                updated.rules.insert(
                    0,
                    PolicyRule(
                        id=rule_id,
                        effect="allow",
                        tool=tool,
                        action_prefix=action_prefix,
                        note=brief(display or reason, 120),
                    ),
                )
            else:
                updated.tools[tool] = "allow"
            return updated

        if ctx.group:
            await self.set_execution(await self._live_origin(ctx), grant)
        else:
            await self.set_session(ctx, grant, approver=approver, grant_only=True)
        grant_key = rule_id or tool
        await self.store.put(
            "approval_grant",
            f"{session}|{grant_key}",
            {
                "tool": tool,
                **({"actor": ctx.actor, "user_id": ctx.user_id} if ctx.group else {}),
                **({"rule_id": rule_id, "action_prefix": action_prefix} if action_prefix else {}),
                **({"label": label} if label else {}),
                "risk": risk,
                "reason": reason,
                "created": now().timestamp(),
            },
            session,
        )
        saved = await self.remember(
            session,
            t("approvals.grant.memoryTitle", tool=display),
            t("approvals.grant.memoryBody", session=session, tool=display, now=now()),
        )
        for row in await self.store.list("approval", scope=session):
            if not self._pending_matches_grant(row, ctx, tool, action_prefix):
                continue
            try:
                await self.resolve(row["id"], True)
            except PublicError:
                continue
        tail = t("approvals.grant.remembered") if saved else t("approvals.grant.notRemembered")
        return t("approvals.grant.done", tool=display, tail=tail)

    async def approve_with_grant(
        self,
        key: str,
        *,
        mode: Literal["quick", "always"],
        approver: Context,
    ) -> str:
        """从 WebUI 审批卡片授予 5 分钟/Goal 临时租约或同类永久免问，并放行当前待审请求。"""
        row = await self.store.get("approval", key)
        if row is None or not self.is_waiting(row) or not self.can_review_request(key, approver) or not approver.owner:
            raise PublicError("approvals.notFound")
        scope = str(row["scope"])
        tool_name = str(row["tool"])
        args = row.get("args") or {}
        if (
            row.get("require_manual_approval")
            or row.get("sensitive_guard")
            or scope.startswith("background:")
            or not self.caps(row.get("channel_ref") or scope).can_grant_permanent
        ):
            raise PublicError("approvals.policyDenied")
        probe_tool = self.tool_lookup(tool_name) if self.tool_lookup else None
        if probe_tool is None:
            raise PublicError("approvals.policyDenied")
        scope_ctx = self._pending_review[key][0]
        assessment = self.assess_call(scope_ctx, probe_tool, args)
        if assessment.sensitive_guard or (
            self._command(probe_tool) and command_touches_sensitive(str(args.get("command", "")))
        ):
            raise PublicError("approvals.policyDenied")
        prefix, label = self.rule_grant_target(tool_name, assessment)
        if self._command(probe_tool) and not prefix:
            raise PublicError("approvals.policyDenied")

        display = label or prefix or tool_name
        if mode == "quick":
            goal_id = str(row.get("goal_id") or "")
            is_goal = bool(prefix and goal_id)
            await self.grant_quick(
                scope,
                tool_name,
                menu_target=None,
                action_prefix=prefix,
                scope_kind="goal" if is_goal else "session",
                scope_id=goal_id if is_goal else scope,
                ttl=GOAL_LEASE_SECONDS if is_goal else QUICK_SECONDS,
                label=label,
            )
            if is_goal:
                msg = t("approvals.menu.quickRuleGoalGranted", label=display)
            elif prefix:
                msg = t("approvals.menu.quickRuleGranted", label=display)
            else:
                msg = t("approvals.menu.quickGranted", name=tool_name)
        else:
            msg = await self.grant_permanent(
                scope,
                tool_name,
                str(row.get("risk") or probe_tool.risk),
                str(row.get("reason") or ""),
                origin=scope_ctx,
                menu_target=None,
                action_prefix=prefix,
                label=label,
            )

        if self.is_waiting(await self.store.get("approval", key)):
            await self.resolve(key, True, approver=approver)
        return msg

    async def _grant_origin(self, row: dict) -> Context:
        if not row.get("actor"):
            return await self.stored_target_context(row["scope"])
        from shiritaibot.adapters.dm import thread_context
        user = await self.store.dm.group_identity(row["scope"], row["actor"])
        if not user or user["user_id"] != row["user_id"]:
            raise PublicError("approvals.bindingChanged")
        return self.context(thread_context(Context(row["scope"], row["actor"], group=True), user))

    async def grant_rows(self, approver: Context) -> list[dict]:
        scope = approver.session if not self.caps(approver.session).cross_session_review else None
        rule_ids_by_scope: dict[str, set[str]] = {}
        rows: list[dict] = []
        for row in await self.store.list("approval_grant", scope=scope):
            row_scope = row["scope"]
            if not self.can_review(row_scope, approver):
                continue
            if row.get("actor"):
                try:
                    policy = self.session_policy(await self._grant_origin(row))
                except PublicError:
                    continue
                if row.get("rule_id"):
                    if not any(r.id == row["rule_id"] for r in policy.rules):
                        continue
                elif policy.tools.get(row["tool"]) != "allow":
                    continue
                rows.append(row)
                continue
            rule_id = str(row.get("rule_id") or "")
            if rule_id:
                rule_ids = rule_ids_by_scope.get(row_scope)
                if rule_ids is None:
                    policy = self.session_policy(await self.stored_target_context(row_scope))
                    rule_ids = {r.id for r in policy.rules}
                    rule_ids_by_scope[row_scope] = rule_ids
                if rule_id not in rule_ids:
                    # 规则已在 WebUI 或预设重置中删除，过滤陈旧授权记录
                    continue
            rows.append(row)
        return rows

    async def revoke_grant(self, ctx: Context, tool: str, session: str = "") -> str:
        if tool.startswith("lease:") or tool in self.leases:
            lease = self.revoke_lease(ctx, tool)
            if lease is None:
                raise PublicError("approvals.noGrant", target=session or ctx.session, tool=tool)
            display = lease.label or lease.action_prefix or lease.tool or lease.category
            return t(
                "approvals.revoke.leaseDone",
                target=lease.session or lease.scope_id,
                label=display,
            )
        target = session or ctx.session
        if not re.fullmatch(r"[A-Za-z0-9_]+:[^|\s]+", target) or not self.can_review(target, ctx):
            raise PublicError("approvals.sessionInvalid")
        row = await self.store.get("approval_grant", f"{target}|{tool}")
        grant_key = tool
        if row is None:
            for item in await self.store.list("approval_grant", scope=target):
                if item.get("action_prefix") == tool or item.get("rule_id") == tool:
                    row = item
                    grant_key = item["id"].partition("|")[2]
                    break
        if row is None:
            raise PublicError("approvals.noGrant", target=target, tool=tool)
        target_ctx = ctx if target == ctx.session else await self._grant_origin(row)
        rule_id = str(row.get("rule_id") or "")
        action_prefix = str(row.get("action_prefix") or "")
        tool_name = str(row.get("tool") or tool)
        display = str(row.get("label") or action_prefix or tool_name)

        def revoke(profile: SessionPolicy) -> SessionPolicy:
            updated = profile.model_copy(deep=True)
            if rule_id:
                updated.rules = [r for r in updated.rules if r.id != rule_id]
            elif updated.tools.get(tool_name) == "allow":
                if self._grants_only(profile):
                    del updated.tools[tool_name]
                else:
                    updated.tools[tool_name] = "manual"
            return updated

        # A grant masked by a new default still needs to be revocable.
        dm = self.dm_policies.get(target) if target not in self.config.value.policy.sessions else None
        policy_now = dm or self.session_policy(target_ctx)
        if (rule_id and any(r.id == rule_id for r in policy_now.rules)) or (
            not rule_id and policy_now.tools.get(tool_name) == "allow"
        ):
            if row.get("actor"):
                await self.set_execution(target_ctx, revoke)
            else:
                await self.set_session(target_ctx, revoke, approver=ctx, grant_only=True)
        await self.store.delete("approval_grant", f"{target}|{grant_key}")
        if not action_prefix:
            self.quick.pop((target, tool_name), None)
        for lease_id in [
            lid
            for lid, lease in list(self.leases.items())
            if lease.session == target
            and lease.tool == tool_name
            and lease.action_prefix == action_prefix
        ]:
            self.leases.pop(lease_id, None)
        await self.remember(
            target,
            t("approvals.revoke.memoryTitle", tool=display),
            t("approvals.revoke.memoryBody", tool=display, now=now()),
        )
        return t("approvals.revoke.done", target=target, tool=display)

    async def remember(self, session: str, note: str, content: str) -> bool:
        """Record a grant as a long-term fact; the note is the verbatim evidence."""
        settings = self.config.value
        if self.memory_for is None or not settings.personal_memory_session(session):
            return False
        try:
            turn = uid()
            profile = settings.session_memory(session)
            if profile.startswith("team:"):
                return False
            await self.store.append(
                session,
                turn,
                {"role": "user", "content": prompt_text("SYSTEM_NOTE", note=note), "_speaker": "system"},
                memory_profile=profile,
            )
            ctx = Context(session, "owner", "agent", owner=True, turn=turn, memory_profile=profile)
            await self.memory_for(profile).save_fact(ctx, content, note)
            return True
        except Exception:
            log.warning(Text("approvals.log.grantMemoryFailed", note=note), describe_session(session, self.store))
            return False

    def approval_target(self, ctx: Context | None = None) -> str:
        settings = self.config.value
        if ctx is not None and not self.caps(ctx.channel).cross_session_review:
            return settings.isolated_approval_target(ctx)
        return settings.owner_notification_session()

    def approval_target_current(self, target: str) -> bool:
        if not self.caps(target).cross_session_review:
            return self.config.value.isolated_approval_target_valid(target)
        return target == self.approval_target()

    def can_review(self, scope: str, approver: Context | None) -> bool:
        if approver is None:
            return True  # 已鉴权的 WebUI 审批 API。
        if not approver.owner or approver.group or approver.background:
            return False
        approver_caps = self.caps(approver.session)
        if not approver_caps.cross_session_review:
            return self.config.value.can_isolated_approver_review(scope, approver)
        return approver_caps.can_review_isolated or self.caps(scope).cross_session_review

    def can_review_request(self, key: str, approver: Context | None) -> bool:
        origin, boundary = self._pending_review.get(key, (None, "system"))
        if boundary == "workspace":
            return bool(
                origin and approver and not approver.owner and approver.user_id
                and approver.user_id == origin.user_id and (origin.group or approver.channel == origin.channel)
                and not approver.group and not approver.background
                and self.config.value.adapter_context_valid(approver)
            )
        return self.can_review(origin.channel if origin else self._pending_scope.get(key, ""), approver)

    def is_waiting(self, row: dict | None) -> bool:
        return bool(
            row
            and row["status"] == "pending"
            and row.get("reviewer") != "model"
            and row["expires"] >= now().timestamp()
            and (future := self.pending.get(row["id"]))
            and not future.done()
        )

    async def _end_waiting(self, key: str, status: str) -> None:
        async with self.resolve_lock:
            row = await self.store.get("approval", key)
            if row and row["status"] in {"pending", "cancelled"}:
                row["status"] = status
                await self.store.put("approval", key, row, row["scope"])
        self.menu.settled(key)

    @staticmethod
    def _clean_feedback(feedback: str) -> str:
        return " ".join(str(feedback or "").split())[:500]

    def has_pending(self, approver: Context | None = None) -> bool:
        return any(
            not future.done()
            and (approver is None or self.can_review_request(key, approver))
            for key, future in self.pending.items()
        )

    async def resolve_latest(
        self, approver: Context, allow: bool, *, feedback: str = ""
    ) -> dict:
        async with self.resolve_lock, self.config.lock:
            rows = [
                row
                for row in await self.store.list("approval")
                if self.is_waiting(row) and self.can_review_request(row["id"], approver)
            ]
            if not rows:
                raise PublicError("approvals.noPending")
            row = next((row for row in rows if row["scope"] == approver.session), rows[0])
            return await self._resolve(row["id"], allow, approver, None, feedback=feedback)

    async def resolve(
        self,
        key: str,
        allow: bool,
        *,
        approver: Context | None = None,
        menu_target: str | None = None,
        feedback: str = "",
    ) -> None:
        # Serialize the identity check and decision with live config saves.
        async with self.resolve_lock, self.config.lock:
            await self._resolve(key, allow, approver, menu_target, feedback=feedback)

    async def _resolve(
        self,
        key: str,
        allow: bool,
        approver: Context | None,
        menu_target: str | None,
        *,
        feedback: str = "",
    ) -> dict:
        row = await self.store.get("approval", key)
        if (
            not self.is_waiting(row)
            or not self.can_review_request(row["id"], approver)
            or (menu_target is not None and row.get("boundary") != "workspace"
                and not self.approval_target_current(menu_target))
        ):
            raise PublicError("approvals.notFound")
        origin, boundary = self._pending_review.get(key, (None, "system"))
        if origin:
            await self._live_origin(origin)
        if boundary == "workspace":
            if not approver or approver.channel != row["channel_ref"]:
                raise PublicError("approvals.notFound")
            identity = await self.store.dm.for_channel(row["channel_ref"])
            if identity.get("user_id") != row["user_id"] or identity.get("tier") == "blocked":
                raise PublicError("approvals.bindingChanged")
        future = self.pending[key]
        note = "" if allow else self._clean_feedback(feedback)
        row["status"] = "approved" if allow else "denied"
        if note:
            row["feedback"] = note
        await self.store.put("approval", key, row, row["scope"])
        if future.done():
            row["status"] = "cancelled"
            await self.store.put("approval", key, row, row["scope"])
            raise PublicError("approvals.waitCancelled")
        future.set_result((allow, note))
        self.menu.settled(key)
        return row
