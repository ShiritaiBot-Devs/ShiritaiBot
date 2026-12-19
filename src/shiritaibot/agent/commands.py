from __future__ import annotations

import asyncio
import base64
import re
from collections.abc import Iterable
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING

from shiritaibot.agent.context import context_usage
from shiritaibot.agent.help_menu import HelpSection, render_help_menu
from shiritaibot.auth import commands as command_policy
from shiritaibot.auth import denial_message
from shiritaibot.auth.commands import DM_COMMANDS, can_manage_dm
from shiritaibot.auth.menu import RISK_LABELS
from shiritaibot.config import SessionPolicy, Settings, ToolPolicy
from shiritaibot.core import PublicError, uid
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import get_logger
from shiritaibot.i18n import LOCALE_NAMES, LOCALES, Text, normalize, t, use_locale
from shiritaibot.store import is_settings_command
from shiritaibot.tokens import BREAKDOWN_ORDER

if TYPE_CHECKING:
    from shiritaibot.plugin.core.hooks import Handler

COMMANDS = {
    "help": "commands.help.description",
    "id": "commands.id.description",
    "link": "identity.description",
    "status": "commands.status.description",
    "usage": "commands.usage.description",
    "context": "commands.context.description",
    "compact": "commands.compact.description",
    "models": "commands.models.description",
    "model": "commands.model.description",
    "personas": "commands.personas.description",
    "persona": "commands.persona.description",
    # Values may be catalog keys; visible_builtin_commands renders them (docs/I18N.md).
    "lang": "commands.lang.description",
    "new": "commands.new.description",
    "sessions": "commands.dm.list",
    "switch": "commands.dm.switch",
    "rename": "commands.dm.rename",
    "archive": "commands.dm.archive",
    "delete": "commands.dm.delete",
    "clear": "commands.clear.description",
    "stop": "commands.stop.description",
    "goal": "commands.goal.description",
    "tools": "commands.tools.description",
    "permissions": "commands.permissions.description",
    "access": "commands.access.description",
    "mode": "commands.mode.description",
    "tasks": "commands.tasks.description",
    "memory": "commands.memory.description",
    "approve": "commands.approve.description",
    "deny": "commands.deny.description",
    "grants": "commands.grants.description",
}


ALIASES = {"cancel": "stop", "reset": "clear", "s": "sessions", "sw": "switch", "permission": "permissions"}
BUILTIN_COMMANDS = frozenset({*COMMANDS, *ALIASES})
COMMAND_GROUPS = {
    "builtin:session": ("commands.sections.session", ("help", "id", "link", "status", "usage", "context", "compact", "new", "sessions", "switch", "rename", "clear", "archive", "delete", "stop", "mode", "lang", "goal")),
    "builtin:models": ("commands.sections.models", ("models", "model", "personas", "persona")),
    "builtin:tools": ("commands.sections.tools", ("tools", "permissions", "access", "approve", "deny", "grants")),
    "builtin:memory": ("commands.sections.memory", ("memory", "tasks")),
}
log = get_logger("commands.log.source")


def slash_command(text: str, *, builtin_only: bool = False) -> bool:
    """A question like /stop怎么用 is prose. Plugins match their own exact aliases."""
    if not text.startswith("/"):
        return False
    parts = text[1:].split(maxsplit=1)
    if not parts:
        return not builtin_only  # A bare slash opens help in an active chat.
    name = parts[0].lower()
    if name in {"stop", "cancel", "clear", "reset"} and len(parts) > 1:
        return False
    return name in BUILTIN_COMMANDS if builtin_only else bool(re.fullmatch(r"[a-z0-9_-]+", name))


def builtin_slash(text: str) -> bool:
    return slash_command(text, builtin_only=True)


def collaboration_text(ctx, settings: Settings) -> str:
    return t("commands.collaboration", paradigm=settings.collaboration.paradigm.upper(),
             state=t("commands.inTeam" if ctx.collaborative else "commands.isolated"),
             user=ctx.user_id or ("owner" if ctx.owner else "?"))


def identity_text(actor: str, session: str) -> str:
    target = session.rsplit(":", 1)[-1].rsplit("/", 1)[-1]
    return t("commands.id.value", actor=actor, target=target, session=session)


def visible_builtin_commands(ctx, registry) -> dict[str, str]:
    config = getattr(registry.permissions, "config", None)
    settings = config.value if config is not None else Settings()
    ctx = registry.permissions.context(ctx)
    return {
        name: t(description) for name, description in COMMANDS.items()
        if command_policy.visible(ctx, name, settings, registry)
    }


def help_section_titles(handlers: Iterable[Handler]) -> dict[str, str]:
    return {
        **{key: t(title) for key, (title, _) in COMMAND_GROUPS.items()},
        **{f"plugin:{handler.plugin}": t("commands.sections.plugin", plugin=handler.plugin) for handler in handlers},
    }


def help_sections(runtime, ctx) -> list[HelpSection]:
    from shiritaibot.plugin.core.hooks import usage

    commands = visible_builtin_commands(ctx, runtime.registry)
    entries = {
        key: [(f"/{name}", commands[name]) for name in names if name in commands]
        for key, (_, names) in COMMAND_GROUPS.items()
    }
    hooks = getattr(runtime, "hooks", None)
    handlers = hooks.commands_for_context(ctx) if hooks is not None else []
    for handler in handlers:
        entries.setdefault(f"plugin:{handler.plugin}", []).append((usage(handler), t(handler.description)))
    titles = help_section_titles(handlers)
    configured = {section.id: section.visible for section in runtime.config.value.help_menu_sections}
    return [
        (titles[key], entries[key])
        for key in dict.fromkeys((*configured, *titles))
        if configured.get(key, True) and entries.get(key)
    ]


def permission_usage(ctx, name: str) -> str:
    scope = ctx.access.approval_scope
    lines = [t("commands.permissions.view", command=name)]
    if scope:
        if scope == "group_user":
            lines.append(t("commands.permissions.groupPersonal"))
        elif scope == "user":
            lines.append(t("commands.permissions.personal"))
        else:
            lines.append(t("commands.permissions.session"))
        lines.append(t("commands.permissions.edit", command=name))
        lines.append(t("commands.permissions.fullAccess", command=name))
    else:
        lines.append(t("commands.permissions.readOnly"))
    return "\n".join(lines)


def command_help(runtime, ctx, argument: str) -> str:
    from shiritaibot.plugin.core.hooks import usage

    tokens = argument.removeprefix("/").split()
    if len(tokens) == 1:
        key = tokens[0].lower()
        name = ALIASES.get(key, key)
        if name in visible_builtin_commands(ctx, runtime.registry):
            if name in {"permissions", "tools"}:
                return permission_usage(ctx, name)
            if name == "new" and can_manage_dm(ctx):
                answer = t("commands.help.syntax.newDm")
            elif name == "lang" and not command_policy.can_manage_context(ctx):
                answer = t("commands.help.syntax.viewLanguage")
            elif name == "link" and ctx.session.startswith("web:"):
                answer = t("commands.help.syntax.linkWeb")
            elif name in {
                "help", "link", "model", "persona", "lang", "switch", "rename", "archive", "delete",
                "clear", "goal", "mode", "memory", "approve", "deny", "grants",
            }:
                answer = t(f"commands.help.syntax.{name}")
            else:
                answer = f"/{name} · {t(COMMANDS[name])}"
            for alias, target in ALIASES.items():
                if target == name:
                    answer += "\n" + t("commands.help.alias", alias=alias)
            return answer
    hooks = getattr(runtime, "hooks", None)
    if tokens and hooks is not None:
        lines = [
            f"{usage(handler)} · {t(handler.description)}" if handler.description else usage(handler)
            for handler in hooks.commands_for_context(ctx)
            if len(tokens) <= len(handler.path)
            and all(token in handler.path[i] for i, token in enumerate(tokens))
        ]
        if lines:
            return "\n".join(lines)
    return t("commands.help.unavailable")


async def cancel_web_queue(runtime, ctx):
    if ctx.owner and ctx.session.startswith("web:"):
        await runtime.store.cancel_web_queue(ctx.session)


def format_context_usage(usage: dict | None) -> str:
    if usage and "modes" in usage:
        return "\n\n".join(
            f"{mode.title()}\n{format_context_usage(usage['modes'].get(mode))}" for mode in ("chat", "work")
        )
    if not usage:
        return t("commands.context.empty")
    used, limit = usage["used"], usage["limit"]
    is_window = usage.get("limit_source") == "window"
    label = t("commands.context.window" if is_window else "commands.context.tokenBudget")
    approx = "≈" if usage.get("estimated") else ""
    lines = [usage["model"], f"{label}  {approx}{used:,} / {limit:,} ({used / limit:.1%})"]
    rate = usage.get("cache_hit_rate")
    if rate is not None:
        cache = usage.get("cache") or {}
        lines.append(
            t(
                "commands.context.cacheHit",
                rate=f"{rate:.1%}",
                cached=f"{cache.get('cached', 0):,}",
                input=f"{cache.get('input', 0):,}",
            )
        )
    breakdown = usage.get("breakdown") or {}
    for key in BREAKDOWN_ORDER:
        count = breakdown.get(key)
        if count and limit:
            lines.append(f"{t('commands.context.' + key)}  ≈{count:,} ({count / limit:.1%})")
    reserve = min(usage.get("reserved_output", 0), max(0, limit - used))
    if reserve:
        lines.append(f"{t('commands.context.reserved')}  {reserve:,}")
    lines.append(f"{t('commands.context.free')}  {max(0, limit - used - reserve):,}")
    return "\n".join(lines)


async def command(runtime, ctx, text):
    settings_only = ctx.session.startswith("web:") and is_settings_command(text)
    parts = text.strip()[1:].split(maxsplit=1)
    name, argument = parts[0] if parts else "help", parts[1] if len(parts) > 1 else ""
    name, argument = name.lower(), argument.strip()
    name = ALIASES.get(name, name)
    cfg = runtime.config.value
    ctx = runtime.registry.permissions.context(ctx)
    private = ctx.access.private and not ctx.background
    actor = runtime.actors.get(ctx.session)
    image = None
    try:
        await command_policy.authorize(ctx, name, argument, cfg, runtime.registry)
        allowed_models = None if ctx.access.account else cfg.tier_for(ctx.user_tier).allowed_models
        allowed_personas = None if ctx.access.account else cfg.public_personas
        if name == "help" and argument:
            answer = command_help(runtime, ctx, argument)
        elif name == "help":
            sections = help_sections(runtime, ctx)
            body = "\n\n".join(
                title + "\n" + "\n".join(
                    f"{usage} — {description}" if description else usage
                    for usage, description in entries
                )
                for title, entries in sections
            )
            answer = t("commands.help.title", body=body or t("commands.help.empty"))
            if sections and cfg.help_menu_style != "text" and not ctx.background:
                try:
                    image = await asyncio.to_thread(
                        render_help_menu, "ShiritaiBot", sections, cfg.help_menu_style
                    )
                except (OSError, ValueError) as exc:
                    log.warning(Text("commands.log.helpImageFailed", exc=describe_error(exc)))
        elif name == "link":
            from shiritaibot.adapters.dm import link_reply
            if ctx.owner and ctx.session.startswith("web:") and not ctx.background:
                if argument:
                    raise PublicError("identity.invalidMerge")
                code = await runtime.store.dm.link_code("owner", ctx.session)
                answer = t("identity.code", code=code["code"])
            elif (
                ctx.user_id and ctx.channel_ref and not ctx.background
                and await runtime.registry.permissions.context_valid(ctx)
            ):
                answer = await link_reply(runtime.store.dm, ctx, text)
            else:
                raise PublicError("identity.unavailable")
        elif name == "id":
            answer = identity_text(ctx.actor, ctx.channel) + "\n" + collaboration_text(ctx, cfg)
        elif name == "access":
            answer = await command_policy.manage_access(runtime, ctx, argument)
        elif name == "usage":
            if not ctx.user_id or ctx.group:
                answer = t("commands.usage.unavailable")
            elif ctx.owner:
                answer = t("commands.usage.unlimited")
            else:
                quota = cfg.tier_for(ctx.user_tier).quota
                report = await runtime.store.dm.usage(ctx.user_id, quota, cfg.models)
                if report["kind"] == "unlimited":
                    answer = t("commands.usage.unlimited")
                else:
                    unit = t("commands.usage.units." + report["kind"])
                    answer = t(
                        "commands.usage.value",
                        used=f"{report['used']:,.2f}" if report["kind"] == "cost" else f"{report['used']:,}",
                        limit=f"{report['limit']:,.2f}" if report["kind"] == "cost" else f"{report['limit']:,}",
                        unit=unit,
                        period=t("commands.usage.periods." + report["period"]),
                        reset=datetime.fromisoformat(report["reset_at"]).strftime("%Y-%m-%d %H:%M %Z"),
                    )
        elif name == "context":
            answer = format_context_usage(await context_usage(runtime.store, ctx.session, cfg.policy.max_context_tokens))
        elif name == "compact":
            count = await runtime.compact_context(ctx)
            answer = t("commands.compact.done", count=count) if count else t("commands.compact.empty")
        elif name in DM_COMMANDS or name == "new" and can_manage_dm(ctx):
            if name == "sessions":
                rows = await runtime.store.dm.sessions(ctx)
                answer = t("commands.dm.heading") + "\n" + "\n".join(
                    t("commands.dm.entry", active="*" if row["id"] == ctx.session else " ",
                      number=row["number"], title=row["title"] or t("commands.dm.untitled"),
                      count=row["messages"], at=(
                          datetime.fromtimestamp(row["last_message_at"]).strftime("%m-%d %H:%M")
                          if row["last_message_at"] else "—"
                      ))
                    for row in rows
                )
            else:
                tier = cfg.tier_for(ctx.user_tier)
                row = await runtime.store.dm.change(
                    ctx, name, argument, max_sessions=0 if ctx.owner else tier.quota.max_sessions,
                )
                answer = t(f"commands.dm.changed.{name}", number=row["number"],
                           title=row["title"] or t("commands.dm.untitled"))
        elif name in {"new", "clear"}:
            if goals := getattr(runtime, "goals", None):
                await goals.cancel(ctx, owner=ctx.owner)
            if getattr(runtime, "stop_computer_use", None):
                await runtime.stop_computer_use(ctx)
            if actor:
                actor.task.cancel()
                await asyncio.gather(actor.task, return_exceptions=True)
                if runtime.actors.get(ctx.session) is actor:
                    runtime.actors.pop(ctx.session, None)
            await cancel_web_queue(runtime, ctx)
            await runtime.store.reset_history(ctx.session, memory_profile=ctx.memory_profile)
            answer = t("commands.new.done")
        elif name == "stop":
            if goals := getattr(runtime, "goals", None):
                await goals.cancel(ctx, owner=ctx.owner)
            if getattr(runtime, "stop_computer_use", None):
                await runtime.stop_computer_use(ctx)
            if actor:
                await actor.submit(ctx, "/stop")
            else:
                await cancel_web_queue(runtime, ctx)
            answer = t("commands.stop.sent")
        elif name == "goal":
            answer = await runtime.goals.control(ctx, argument)
        elif name == "models":
            providers = {p.id for p in cfg.providers if p.enabled}
            answer = t("commands.models.title") + (
                "\n".join(
                    t("commands.models.item", display_name=m.display_name, id=m.id)
                    for m in cfg.models
                    if m.enabled and m.provider in providers and (allowed_models is None or m.id in allowed_models)
                )
                or t("commands.models.none")
            )
        elif name == "personas":
            answer = t("commands.personas.title") + (
                "\n".join(f"{p.id} · {p.name}" for p in cfg.personas if p.enabled and (allowed_personas is None or p.id in allowed_personas))
                or t("commands.personas.none")
            )
        elif name == "persona":
            if argument:
                if argument != "default" and not any(
                    p.id == argument and p.enabled and (allowed_personas is None or p.id in allowed_personas)
                    for p in cfg.personas
                ):
                    raise PublicError("commands.persona.missing")
                await runtime.store.put(
                    "session_persona",
                    ctx.session,
                    {"persona": "" if argument == "default" else argument},
                )
            selected = await runtime.store.get("session_persona", ctx.session)
            persona = (
                cfg.selected_persona(selected.get("persona", "") if selected else "")
                or cfg.selected_persona()
            )
            answer = t("commands.persona.current", value=persona.id + ' · ' + persona.name if persona else t("commands.persona.base"))
            if argument:
                answer += t("commands.persona.nextTurn")
        elif name in {"model", "status"}:
            if name == "model" and argument:
                providers = {p.id for p in cfg.providers if p.enabled}
                if argument != "default" and not any(
                    m.id == argument and m.enabled and m.provider in providers
                    and (allowed_models is None or m.id in allowed_models) for m in cfg.models
                ):
                    raise PublicError("commands.model.missing")
                await runtime.store.put(
                    "session_model",
                    ctx.session,
                    {"model": "" if argument == "default" else argument},
                )
            selected = await runtime.store.get("session_model", ctx.session)
            model = selected.get("model") if selected else None
            model_names = {m.id: m.display_name for m in cfg.models}

            def display(ref):
                return model_names.get(ref, t("commands.model.unknownProvider", ref=ref))

            routes = cfg.with_session_routes(ctx.session).routes
            if model:
                models = display(model)
            elif ctx.mode != "agent":
                models = " → ".join(map(display, routes["chat"])) or t("commands.status.notConfigured")
            else:
                models = " → ".join(map(display, routes["agent"])) or t("commands.status.notConfigured")
                if cfg.agent_split and routes["agent_chat"] and routes["router"]:
                    models = t(
                        "commands.status.splitModels",
                        work=models,
                        chat=" → ".join(map(display, routes["agent_chat"])),
                    ) + t("commands.status.autoSplit")
            answer = (
                t("commands.status.summary", session=ctx.session, mode=ctx.mode, models=models)
                if ctx.owner else t("commands.dm.status", mode=ctx.mode)
            )
            if argument:
                answer += t("commands.model.nextTurn")
            if name == "status":
                selected = await runtime.store.get("session_persona", ctx.session)
                persona = (
                    cfg.selected_persona(selected.get("persona", "") if selected else "")
                    or cfg.selected_persona()
                )
                answer += t("commands.status.persona", value=persona.name if persona else t("commands.persona.base"))
                locale, _ = await runtime.session_locale(ctx.session)
                answer += "\n" + t("commands.lang.status", name=LOCALE_NAMES[locale])
                answer += t("commands.status.state", state=t("commands.status.busy") if actor and actor.current else t("commands.status.idle"), queued=actor.queue.qsize() if actor else 0)
        elif name == "lang":
            options = ", ".join(f"{code} ({LOCALE_NAMES[code]})" for code in LOCALES)
            if argument:
                # Stored apart from SessionPolicy: a policy entry replaces the session's
                # defaults wholesale, and /lang must not touch mode or tool permissions.
                if argument.casefold() in {"default", "auto"}:
                    await runtime.store.delete("session_locale", ctx.session)
                elif chosen := normalize(argument):
                    await runtime.store.put("session_locale", ctx.session, {"locale": chosen})
                else:
                    raise PublicError("commands.lang.unknown", value=argument[:40], options=options)
            locale, forced = await runtime.session_locale(ctx.session)
            # Confirm in the language just chosen.
            with use_locale(locale):
                answer = t(
                    "commands.lang.current_session" if forced else "commands.lang.current_default",
                    name=LOCALE_NAMES[locale],
                )
                if argument:
                    answer += "\n" + t("commands.lang.saved")
                answer += "\n" + t("commands.lang.usage", options=options)
        elif name == "tools" and not private and not argument:
            registry = runtime.registry
            visible = [
                f"{tool.name} · {t(tool.description)}"
                for tool in registry.tools.values()
                if not tool.plugin.startswith("mcp:") and registry.permissions.decision(ctx, tool) != "deny"
            ]
            answer = "\n".join(visible) or t("commands.dm.noTools")
        elif name in {"tools", "permissions"} and argument.startswith("check "):
            key = argument.split(maxsplit=1)[1]
            tool = runtime.registry.tools.get(key)
            if tool is not None:
                decision, trace = runtime.registry.permissions.evaluate(ctx, tool)
                rule = ctx.access.grant_rule(tool.name, tool.category)
                status = denial_message(trace) if decision == "deny" else t(
                    "commands.permission." + ("manual" if decision == "approve" else decision)
                )
            elif key in command_policy.OPERATION_GRANTS:
                category = command_policy.OPERATION_GRANTS[key]
                rule = ctx.access.grant_rule(key, category)
                status = t("commands.permissions.enabled" if ctx.access.granted(key, category)
                           else "commands.permissions.disabled")
            else:
                raise PublicError("tools.missing")
            source = t(f"commands.permissions.grant_{rule[0] if rule else 'default'}")
            answer = f"{key} · {ctx.mode} · {source}\n{status}"
        elif name in {"tools", "permissions", "mode"}:
            permissions = runtime.registry.permissions
            profile = permissions.session_policy(ctx).model_copy(deep=True)
            scope = ctx.access.approval_scope
            grouped: dict[str, list] = {}
            for tool in sorted(runtime.registry.tools.values(), key=lambda item: item.name):
                if ctx.access.tool_granted(tool):
                    grouped.setdefault(tool.category or "core", []).append(tool)
            known_categories = set(grouped) | set(profile.categories)
            expand_category = ""
            mutated = False
            if argument:
                args = argument.split()
                if name == "mode":
                    args = ["mode", *args]
                if len(args) == 1 and args[0] != "reset" and name != "mode":
                    target_cat = args[0]
                    has_prefix = target_cat in {"mcp", "plugin"} and any(
                        cat.startswith(f"{target_cat}:") for cat in grouped
                    )
                    if target_cat in known_categories or has_prefix:
                        expand_category = target_cat
                    else:
                        raise PublicError("commands.tools.unknownGroup", category=target_cat, command=name)
                else:
                    if not scope:
                        raise PublicError("commands.permissions.readOnly")
                    if args[0] == "mode" and name != "mode":
                        raise PublicError("commands.help.syntax.mode")
                    if args == ["reset"]:
                        profile = await permissions.set_execution(ctx, lambda _: None)
                        mutated = True
                    else:
                        usage = permission_usage(ctx, name) if name != "mode" else t("commands.help.syntax.mode")
                        if len(args) not in {2, 3}:
                            raise PublicError(usage)

                        def update(current: SessionPolicy) -> SessionPolicy:
                            data = current.model_dump()
                            data.setdefault("categories", {})
                            if len(args) == 3 and args[0] == "risk":
                                level, perm = args[1], args[2]
                                if level in {"safe", "normal", "sensitive", "dangerous"} and perm in {
                                    "deny",
                                    "manual",
                                    "auto",
                                    "allow",
                                }:
                                    data["risks"][level] = perm
                                else:
                                    raise PublicError(usage)
                            elif len(args) == 3 and args[0] == "group":
                                cat, value = args[1], args[2]
                                prefix, sep, suffix = cat.partition(":")
                                valid_cat = bool(re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", cat)) and (
                                    cat in known_categories
                                    or cat in {"mcp", "plugin"}
                                    or (bool(sep) and prefix in {"mcp", "plugin"} and bool(suffix))
                                )
                                if valid_cat and value in {
                                    "deny",
                                    "manual",
                                    "auto",
                                    "allow",
                                    "inherit",
                                }:
                                    if value == "inherit":
                                        data["categories"].pop(cat, None)
                                    else:
                                        data["categories"][cat] = value
                                else:
                                    raise PublicError("commands.tools.invalid", command=name)
                            elif len(args) == 2:
                                target, value = args
                                if target == "mode" and value in {"agent", "chat"}:
                                    data["mode"] = value
                                elif target == "preset" and (template := cfg.policy.execution_preset(value)) is not None:
                                    data.update(template.model_dump())
                                elif target in runtime.registry.tools and value in {
                                    "deny",
                                    "manual",
                                    "auto",
                                    "allow",
                                    "inherit",
                                }:
                                    if value == "inherit":
                                        data["tools"].pop(target, None)
                                    else:
                                        data["tools"][target] = value
                                else:
                                    raise PublicError("commands.tools.invalid", command=name)
                            else:
                                raise PublicError(usage)
                            return SessionPolicy.model_validate(data)

                        save = permissions.set_session if name == "mode" else permissions.set_execution
                        profile = await save(ctx, update)
                        mutated = True
            if mutated and scope in {"user", "group_user"}:
                ctx = permissions.context(replace(ctx, user_autonomy=profile.model_dump(include=set(ToolPolicy.model_fields))))
            labels = {
                "deny": t("commands.permission.deny"),
                "manual": t("commands.permission.manual"),
                "auto": t("commands.permission.auto"),
                "allow": t("commands.permission.allow"),
            }
            preset_name = cfg.policy.execution_preset_name(profile)
            risk_summary = " / ".join(
                f"{title}:{labels[getattr(profile.risks, key)]}"
                for key, title in (
                    ("safe", t("commands.risk.safe")),
                    ("normal", t("commands.risk.normal")),
                    ("sensitive", t("commands.risk.sensitive")),
                    ("dangerous", t("commands.risk.dangerous")),
                )
            )
            answer = t(
                "commands.tools.summary",
                session=ctx.session,
                mode=profile.mode,
                preset_name=preset_name,
                risk_summary=risk_summary,
            )
            if scope == "group_user":
                answer += "\n" + t("commands.permissions.groupPersonal")
            if name == "permissions":
                answer = collaboration_text(ctx, cfg) + "\n" + answer
            if name != "mode":
                if expand_category:
                    items = (
                        grouped.get(expand_category)
                        if expand_category in grouped
                        else [
                            tool
                            for cat, cat_tools in sorted(grouped.items())
                            if cat.startswith(f"{expand_category}:")
                            for tool in cat_tools
                        ]
                    )
                    matched_override = permissions.category_override(profile, expand_category)
                    group_policy = (
                        labels[matched_override[1]]
                        if matched_override is not None
                        else t("commands.tools.groupInherit")
                    )
                    lines = [
                        t(
                            "commands.tools.groupHeader",
                            category=expand_category,
                            policy=group_policy,
                        )
                    ]
                    if items:
                        for tool in items:
                            decision, trace = permissions.evaluate(ctx, tool)
                            status = denial_message(trace) if decision == "deny" else labels[permissions.configured(ctx, tool)]
                            lines.append(f"{tool.name} · {status}")
                    else:
                        lines.append(t("commands.tools.groupEmpty"))
                    answer += "\n" + "\n".join(lines)
                else:
                    categories = sorted(set(grouped) | set(profile.categories))
                    lines = []
                    for cat in categories:
                        # mcp / plugin 为通配父分组，汇总其子分组工具数以与 /tools <category> 一致。
                        if cat in {"mcp", "plugin"}:
                            items = [
                                *grouped.get(cat, []),
                                *(
                                    tool
                                    for subcat, cat_tools in sorted(grouped.items())
                                    if subcat.startswith(f"{cat}:")
                                    for tool in cat_tools
                                ),
                            ]
                        else:
                            items = grouped.get(cat, [])
                        matched = permissions.category_override(profile, cat)
                        policy_label = (
                            labels[matched[1]]
                            if matched is not None
                            else t("commands.tools.groupInherit")
                        )
                        custom_count = sum(1 for tool in items if tool.name in profile.tools)
                        unavailable_count = sum(
                            1 for tool in items if permissions.decision(ctx, tool) == "deny"
                        )
                        line = t(
                            "commands.tools.groupRow",
                            category=cat,
                            count=len(items),
                            policy=policy_label,
                        )
                        if custom_count:
                            line += t("commands.tools.groupCustom", count=custom_count)
                        if unavailable_count:
                            line += t("commands.tools.groupUnavailable", count=unavailable_count)
                        lines.append(line)
                    if lines:
                        answer += "\n" + "\n".join(lines)
                answer += "\n" + t("commands.tools.groupHint", command=name)
            if profile.full_access:
                answer += t("commands.tools.fullAccess")
            if profile.mode == "chat":
                answer += t("commands.tools.chatHint")
            if mutated:
                answer += t("commands.tools.saved")
        elif name == "tasks":
            rows = await runtime.store.list("subagent_run", limit=20)
            answer = t("commands.tasks.title") + (
                "\n".join(f"{row['id']} · {row.get('status', '')}" for row in rows) or t("commands.tasks.none")
            )
        elif name == "memory":
            memory = runtime.memory_for(ctx.memory_profile)
            rows = (await memory.search(query=argument, limit=10))["results"]
            answer = t("commands.memory.title") + (
                "\n".join(row["text"][:500] for row in rows) or t("commands.memory.none")
            )
        elif name == "grants":
            permissions = runtime.registry.permissions
            # The subcommand word works in either language.
            word = next((w for w in ("撤销", "revoke") if argument.startswith(w)), "")  # i18n: ok
            if word:
                parts = argument.removeprefix(word).split()
                if not parts:
                    raise PublicError("commands.grants.usage")
                answer = await permissions.revoke_grant(ctx, parts[0], parts[1] if len(parts) > 1 else "")
            else:
                rows = await permissions.grant_rows(ctx)
                leases = permissions.active_leases(ctx)
                grant_sections: list[str] = []
                if rows:
                    row_lines = "\n".join(
                        f"{row.get('scope', '')} · "
                        + (
                            f"{row['rule_id']} ({row.get('action_prefix')})"
                            if row.get("rule_id")
                            else row["tool"]
                        )
                        + f" · {t(RISK_LABELS.get(row.get('risk')) or row.get('risk') or '')}"
                        + f" · {datetime.fromtimestamp(row['created']):%Y-%m-%d}"
                        + (f" — {row.get('reason', '')}" if row.get("reason") else "")
                        for row in rows
                    )
                    grant_sections.append(t("commands.grants.title") + row_lines)
                if leases:
                    lease_lines = "\n".join(
                        t(
                            "commands.grants.leaseItem",
                            id=lease["id"],
                            scope=lease["scope"] or lease["scope_id"],
                            kind=t(f"commands.grants.leaseKind.{lease['scope_kind']}"),
                            label=lease["label"],
                            seconds=lease["remaining_seconds"],
                        )
                        for lease in leases
                    )
                    grant_sections.append(t("commands.grants.leasesTitle") + lease_lines)
                answer = (
                    t("commands.grants.none")
                    if not grant_sections
                    else "\n\n".join(grant_sections) + t("commands.grants.revokeHint")
                )
        elif name in {"approve", "deny"}:
            parts = argument.strip().split(None, 1)
            if not parts:
                raise PublicError("commands.approve.usage", name=name)
            key = parts[0]
            feedback = parts[1].strip() if len(parts) > 1 else ""
            if name == "approve" and feedback:
                raise PublicError("commands.approve.usage", name=name)
            await runtime.registry.permissions.resolve(
                key,
                name == "approve",
                approver=ctx,
                feedback=feedback if name == "deny" else "",
            )
            answer = t("commands.approve.allowed") if name == "approve" else t("commands.approve.denied")
        else:
            answer = t("commands.unknown")
    except PublicError as exc:
        if settings_only:
            raise PublicError(str(exc)) from exc
        answer = str(exc)
    if name == "link":
        await runtime.deliver(ctx.session, answer)
        return "settings_command"
    if settings_only:
        await runtime.deliver(ctx.session, answer)
        return "settings_command"
    turn = uid()
    await runtime.store.append(
        ctx.session,
        turn,
        {
            "role": "user",
            "content": text,
            "_command": True,
            **({"_client_ids": list(ctx.web_message_ids)} if ctx.web_message_ids else {}),
        },
        memory_profile=ctx.memory_profile,
    )
    reply = {"role": "assistant", "content": answer, "_command": True}
    if image is not None and ctx.session.startswith("web:"):
        await runtime.store.put(
            "help_image", turn, {"png": base64.b64encode(image).decode("ascii")}, ctx.session
        )
        reply["_help_image"] = turn
        image = None
    await runtime.store.append(
        ctx.session,
        turn,
        reply,
        memory_profile=ctx.memory_profile,
    )
    if image is None:
        await runtime.deliver(ctx.session, answer)
    else:
        await runtime.deliver(ctx.session, answer, image=image)
    return "command"
