from __future__ import annotations

import asyncio
import json
from itertools import islice

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from shiritaibot.auth import DECISION_RANK, _to_decision
from shiritaibot.core import (
    ActionAssessment,
    ApprovalDenied,
    Context,
    InteractionRequired,
    PermissionDecision,
    PermissionTrace,
    PublicError,
    Tool,
    canonical,
    fingerprint,
    record_usage_for,
    uid,
)
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import describe_session, get_logger
from shiritaibot.core.text import redact_secrets
from shiritaibot.i18n import Text, t
from shiritaibot.tools.deferred import META_NAMES, ToolBundle, catalog, meta_specs, search

log = get_logger("tools.log.source")


def decode_watch_objects(args, schema):
    """Accept JSON-encoded objects only in declared Watch object fields."""
    decoded = dict(args)
    for field, rule in schema.get("properties", {}).items():
        if not any(s.get("type") == "object" for s in [rule, *rule.get("anyOf", [])]):
            continue
        value = args.get(field)
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                continue
        if isinstance(value, dict):
            decoded[field] = decode_watch_objects(value, rule) if "properties" in rule else value
    return decoded


class ToolRegistry:
    def __init__(self, permissions, store):
        self.permissions, self.store = permissions, store
        self.tools: dict[str, Tool] = {}
        # 将工具表绑定到权限层，供复合工具委托求值（delegate_tool）查询目标工具。
        if hasattr(permissions, "tool_lookup"):
            permissions.tool_lookup = self.tools.get
        # Credential values resolved from the vault; tool output is scrubbed of them.
        self.secrets: tuple[str, ...] = ()

    def add(self, tool: Tool) -> None:
        self.validate(tool)
        if tool.name in self.tools:
            raise ValueError(f"duplicate tool: {tool.name}")
        self.tools[tool.name] = tool

    @staticmethod
    def validate(tool: Tool) -> None:
        if tool.name in META_NAMES or tool.tier not in {"core", "deferred"}:
            raise ValueError(t("tools.deferred.invalid"))
        if tool.risk not in {"safe", "normal", "sensitive", "dangerous"}:
            raise ValueError(t("tools.riskInvalid"))
        if tool.visibility not in {"any", "owner_any", "owner_private", "foreground_owner"}:
            raise ValueError("invalid tool visibility")
        Draft202012Validator.check_schema(tool.schema)

    def remove_plugin(self, plugin: str) -> None:
        self.tools = {k: v for k, v in self.tools.items() if v.plugin != plugin}

    def inline_chars(self) -> int:
        config = getattr(self.permissions, "config", None)
        return config.value.context.tool_inline_chars if config else INLINE_CHARS

    def specs(self, ctx: Context) -> list[dict]:
        return self.bundle(ctx, enabled=False).specs

    def bundle(self, ctx: Context, *, enabled: bool = True, threshold: int = 16) -> ToolBundle:
        visible = [tool for _, tool in sorted(self.tools.items())
                   if self.permissions.decision(ctx, tool) != "deny"]
        deferred = [tool for tool in visible if tool.deferred(ctx)] if enabled and len(visible) > threshold else []
        if len(deferred) <= 2:
            return ToolBundle([tool.spec() for tool in visible])
        names = frozenset(tool.name for tool in deferred)
        return ToolBundle(
            [tool.spec() for tool in visible if tool.name not in names] + meta_specs(),
            catalog(deferred), names,
        )

    def search_tools(self, ctx, args, names=None) -> dict:
        return search(
            (tool for tool in self.tools.values()
             if (names is None or tool.name in names) and tool.deferred(ctx)
             and self.permissions.decision(ctx, tool) != "deny"), args,
        )

    def _delegate_handles_check(
        self,
        ctx: Context,
        tool: Tool,
        assessment: ActionAssessment,
        decision: PermissionDecision,
        trace: PermissionTrace,
    ) -> bool:
        """判断复合工具是否可交由 handler 内部对委托目标执行单次审批，避免重复弹窗。"""
        if not assessment.delegate_tool or not assessment.delegate_checked_by_handler:
            return False
        target = self.tools.get(assessment.delegate_tool)
        if target is None:
            return False
        profile = self.permissions.tool_policy(ctx)
        explicit = (
            self.permissions._match_policy_rule(profile, tool, assessment) is not None
            or tool.name in profile.tools
            or self.permissions.category_override(profile, tool.category) is not None
        )
        wrapper_own = _to_decision(
            self.permissions.configured(ctx, tool, assessment=assessment)
        )
        target_decision, _ = self.permissions.evaluate(ctx, target, assessment.delegate_args)
        # 外层被显式设为人工审批且目标处于临时免问时，保留外层校验避免被免问绕过。
        if explicit and wrapper_own == "approve" and self.permissions.quick_granted(
            ctx, target, assessment.delegate_args or {}
        ):
            return False
        return (
            trace.layer != "guard" or decision == target_decision
        ) and DECISION_RANK[wrapper_own] <= DECISION_RANK[target_decision]

    async def execute(self, ctx: Context, name: str, arguments: str | dict, *, deferred_names=None, watch_grant=None) -> str:
        try:
            if name == "tool_search" and deferred_names:
                value = self.search_tools(ctx, arguments, deferred_names)
                return await self.render_result(ctx, name, value)
            tool = self.tools.get(name)
            if not tool:
                raise PublicError("tools.missing")
            args = json.loads(arguments) if isinstance(arguments, str) else arguments
            if tool.plugin == "builtin" and tool.category == "watch" and isinstance(args, dict):
                args = decode_watch_objects(args, tool.schema)
            errors = Draft202012Validator(tool.schema).iter_errors(args)
            details = []
            for error in islice(errors, 3):
                path = "arguments" + error.json_path.removeprefix("$")
                detail = f"{path} [{error.validator or 'false schema'}]: {error.message}"
                detail = redact_secrets(detail, self.secrets)
                details.append(detail if len(detail) <= 512 else detail[:511] + "…")
            if details:
                return canonical({"error": t("tools.schemaInvalid") + "\n".join(details)})
            with record_usage_for(ctx.session):
                decision, trace = self.permissions.evaluate(ctx, tool, args)
                if decision == "deny":
                    raise PublicError("approvals.policyDenied")
                if watch_grant is not None:
                    if not tool.read_only or watch_grant.get("hash") != self.watch_fingerprint(ctx, tool, args):
                        raise PublicError("watch.grantInvalid")
                elif decision != "allow":
                    assessment = self.permissions.assess_call(ctx, tool, args)
                    if not self._delegate_handles_check(ctx, tool, assessment, decision, trace):
                        await self.permissions.check(ctx, tool, args)
                # 等待审批期间策略可能变化。运行时标志只从可信会话取值，不依赖跟踪文本。
                ctx = self.permissions.context(ctx)
                async with asyncio.timeout(tool.timeout):
                    try:
                        value = await tool.handler(ctx, args)
                    except InteractionRequired as request:
                        reason = redact_secrets(request.reason, self.secrets)
                        if not (ctx.background or ctx.goal_id or ctx.subagent_run):
                            raise PublicError(reason) from None
                        raise InteractionRequired(
                            f"{tool.plugin}:{request.key}", reason, request.ttl
                        ) from None
            if watch_grant is not None:
                result = redact_secrets(canonical(value), self.secrets)
                if len(result.encode()) > 1024 * 1024:
                    raise PublicError("watch.toolResultLimit")
                return result
            return await self.render_result(ctx, name, value)
        except InteractionRequired:
            raise
        except (ValidationError, json.JSONDecodeError):
            return canonical({"error": t("tools.schemaInvalidShort")})
        except ApprovalDenied as exc:
            payload = {"error": describe_error(exc)}
            if exc.feedback:
                payload["owner_feedback"] = redact_secrets(exc.feedback, self.secrets)
            return canonical(payload)
        except PublicError as exc:
            return canonical({"error": describe_error(exc)})
        except TimeoutError:
            return canonical({"error": t("tools.timeout")})
        except Exception as exc:
            log.error(
                Text("tools.log.raised", name=name, name2=describe_error(exc)),
                describe_session(ctx.session),
                exc=exc,
            )
            await self.store.activity("tool.failed", f"{name}: {describe_error(exc)}", ctx.session)
            return canonical({"error": t("tools.failed", name=describe_error(exc))})

    def watch_fingerprint(self, ctx, tool, args):
        return fingerprint([ctx.session, ctx.actor, ctx.memory_profile, tool.name, tool.plugin,
                            tool.risk, tool.schema, self.permissions.configured(ctx, tool), args])

    async def render_result(self, ctx, name, value):
        result = redact_secrets(canonical(value), self.secrets)
        limit = self.inline_chars()
        if len(result) > limit and name != "artifact_read":
            key = uid()
            await self.store.put(
                "artifact", key, {"content": result, "memory_profile": ctx.memory_profile}, ctx.session
            )
            preview = artifact_preview(result, key, limit)
            if name == "file_read":
                preview.update({field: value[field] for field in (
                    "path", "kind", "total_lines", "start_line", "end_line"
                )})
            result = redact_secrets(canonical(preview), self.secrets)
        await self.store.activity("tool.completed", name, ctx.session)
        return result


INLINE_CHARS = 8000


def artifact_preview(result: str, key: str, limit: int) -> dict:
    """Head and tail of a saved result: the start sets context, the end has errors/totals."""
    head, tail = limit * 5 // 16, limit * 3 // 16
    return {
        "preview": result[:head] + "\n…\n" + result[-tail:],
        "artifact": key,
        "truncated": True,
        "total_chars": len(result),
        "total_lines": result.count("\n") + 1,
        "read_with": "artifact_read",
    }


def schema(properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


TEXT = {"type": "string", "minLength": 1, "maxLength": 16000}
