"""工具及技能范围的继承。原始范围始终保留，以便会话降权后恢复。"""

from __future__ import annotations

from dataclasses import replace

from shiritaibot.core import Context, PublicError, Tool


def native_context(ctx: Context, instance, tools: dict[str, Tool], *, dynamic: bool) -> Context:
    skill_tools = {name for name, tool in tools.items() if tool.category == "skills" and tool.plugin == "builtin"}
    skill_readers = {name for name in skill_tools if tools[name].risk == "safe"}
    if dynamic:
        names = tools if instance.tools is None else instance.tools
        allowed = {name for name in names if name in tools}
        skills = ctx.allowed_skills
        if instance.skills is not None:
            skills = tuple(name for name in dict.fromkeys(instance.skills)
                           if ctx.allowed_skills is None or name in ctx.allowed_skills)
            if skills:
                allowed.update(skill_readers)
            else:
                allowed.difference_update(skill_readers)
        if instance.read_only:
            allowed = {name for name in allowed if tools[name].risk == "safe"}
        manual = ctx.require_manual_approval
    else:
        allowed = set(instance.native_tools) - skill_tools
        skills = tuple(name for name in instance.native_skills
                       if ctx.allowed_skills is None or name in ctx.allowed_skills)
        if skills:
            allowed.update(skill_readers)
        manual = ctx.require_manual_approval or instance.native_manual_approval
    # 根据已注册服务的类别识别委派能力，工具改名不影响授权。
    allowed.difference_update(name for name, tool in tools.items() if tool.category == "subagent")
    if ctx.allowed_tools is not None:
        allowed.intersection_update(ctx.allowed_tools)
    return replace(ctx, allowed_tools=tuple(sorted(allowed)), allowed_skills=skills,
                   require_manual_approval=manual)


def resume_context(ctx: Context, row: dict) -> Context:
    origin = Context(row["scope"], **row["origin"])
    if not ctx.access.account and (origin.owner or ctx.actor != origin.actor):
        raise PublicError("subagent.resumeOwnerOnly")
    if not ctx.access.private:
        if origin.user_id != ctx.user_id or origin.memory_profile != ctx.memory_profile:
            raise PublicError("subagent.resumeOwnerOnly")
        origin = replace(origin, user_grants=ctx.user_grants, user_autonomy=ctx.user_autonomy, user_tier=ctx.user_tier)
    if ctx.allowed_tools is not None:
        allowed = set(ctx.allowed_tools)
        if origin.allowed_tools is not None:
            allowed.intersection_update(origin.allowed_tools)
        origin = replace(origin, allowed_tools=tuple(sorted(allowed)))
    if ctx.allowed_skills is not None:
        skills = list(ctx.allowed_skills)
        if origin.allowed_skills is not None:
            skills = [s for s in skills if s in origin.allowed_skills]
        origin = replace(origin, allowed_skills=tuple(dict.fromkeys(skills)))
    return origin


def can_access_run(ctx: Context, row: dict) -> bool:
    if ctx.access.private:
        return True
    origin = row.get("origin", {})
    return bool(
        ctx.user_id and row.get("scope") == ctx.session
        and origin.get("user_id") == ctx.user_id and origin.get("memory_profile") == ctx.memory_profile
        and ctx.access.subagent_kind(row.get("kind"))
    )


def require_run(ctx: Context, row: dict | None) -> dict:
    if not row or not can_access_run(ctx, row):
        raise PublicError("subagent.taskMissing")
    return row


def require_cli(ctx: Context) -> None:
    if not ctx.access.granted("subagent_cli"):
        raise PublicError("approvals.block.cli")


def require_dynamic(ctx: Context, settings, model: str) -> None:
    if not settings.policy.dynamic_subagent:
        raise PublicError("subagent.dynamicDisabled")
    if model and not settings.policy.dynamic_subagent_model_override:
        raise PublicError("subagent.noModelOverride")
