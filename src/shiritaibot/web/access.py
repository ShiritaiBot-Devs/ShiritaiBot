"""Dashboard directory for group and private chat access."""

from __future__ import annotations

import asyncio
import json
from typing import Literal

from shiritaibot.access import AccessControl, DmAccessConfig
from shiritaibot.adapters.onebot11 import OneBot
from shiritaibot.app import Application
from shiritaibot.config import AdapterConfig, Instance, Settings
from shiritaibot.core import Context, Model


class AdapterPreview(Instance):
    type: Literal["onebot11", "feishu", "qq_official"]
    owner_id: str
    app_id: str = ""
    domain: Literal["feishu", "lark"] = "feishu"


class AccessPreview(Model):
    adapters: list[AdapterPreview]
    access: AccessControl
    dm_access: DmAccessConfig

    def settings(self, current: Settings) -> Settings:
        adapters = []
        saved = {(adapter.id, adapter.type): adapter for adapter in current.adapters}
        for draft in self.adapters:
            base = saved.get((draft.id, draft.type)) or AdapterConfig(id=draft.id)
            adapters.append(base.model_copy(update=draft.model_dump(exclude_unset=True)))
        return current.model_copy(update={
            "adapters": adapters, "access": self.access, "dm_access": self.dm_access,
        })


async def access_directory(runtime: Application, preview: AccessPreview | None = None) -> dict:
    saved = runtime.config.value
    settings = preview.settings(saved) if preview else saved
    adapters = {adapter.id: adapter for adapter in settings.adapters}
    names: dict[str, str] = {}
    friends: set[str] = set()

    async def discover(bot: OneBot) -> None:
        account = bot.self_id
        groups, contacts = await asyncio.gather(
            bot.group_names(refresh=preview is None), bot.friend_names(refresh=preview is None)
        )
        if runtime.adapters.instances.get(bot.config.id) is not bot or account != bot.self_id:
            return
        for group, name in groups.items():
            names[bot.config.session(group, group=True)] = name
        for actor, name in contacts.items():
            channel = bot.config.session(actor)
            names[channel] = name
            friends.add(channel)

    await asyncio.gather(*(
        discover(bot) for adapter in adapters.values()
        if adapter.type == "onebot11" and isinstance(bot := runtime.adapters.instances.get(adapter.id), OneBot)
    ))
    # Keep removed manual entries visible while the dashboard is previewing a draft.
    for source in (settings, saved) if preview else (settings,):
        for adapter in source.adapters:
            rules = source.access.rules(adapter)
            for actor in (adapter.owner_id, *rules.friends, *rules.ignore_users):
                if actor:
                    names.setdefault(adapter.session(actor), "")
            for group in rules.groups:
                if group:
                    names.setdefault(adapter.session(group, group=True), "")

    identities = await runtime.store.query(
        "SELECT i.channel_ref, i.user_id, i.active_session, i.nickname_cache, u.tier, u.grants, u.autonomy, u.display_name "
        "FROM user_identities i JOIN users u ON u.id=i.user_id"
    )
    users = {row["channel_ref"]: row for row in identities}
    for channel, identity in users.items():
        names[channel] = names.get(channel) or identity["nickname_cache"] or ""
    for row in await runtime.store.query(
        "SELECT id FROM records WHERE kind='session' AND id GLOB 'group:*' "
        "UNION SELECT session FROM group_messages WHERE session GLOB 'group:*:*'"
    ):
        names.setdefault(row["id"], "")
    for row in await runtime.store.list("qq_official_chat", limit=-1):
        channel = row["id"]
        if row.get("present", True):
            names[channel] = row.get("name") or names.get(channel, "")
            if row.get("is_friend"):
                friends.add(channel)

    rows = []
    for channel, name in sorted(names.items()):
        if channel.count(":") != 2:
            continue
        kind, adapter_id, target = channel.split(":", 2)
        adapter = adapters.get(adapter_id)
        actor = target.rpartition("/")[2]
        group = kind == "group"
        # An old app or workspace can share the same local adapter id.
        if not adapter or channel != adapter.session(actor, group=group):
            continue
        owner = not group and actor == adapter.owner_id
        identity = users.get(channel, {})
        if identity:
            owner = identity["user_id"] == "owner"
        tier = "" if group else identity.get("tier", "owner" if owner else settings.dm_access.default_tier)
        friend = channel in friends
        if not adapter.enabled:
            allowed, reason = False, "adapter_disabled"
        elif group:
            allowed = settings.access.group_allowed(adapter, actor)
            reason = "group_enabled" if allowed else "group_disabled"
        elif tier == "blocked":
            allowed, reason = False, "blocked"
        else:
            allowed, reason = settings.access.dm_admission(adapter, actor, settings.dm_access, friend=friend)
        ctx = Context(
            identity.get("active_session", channel), actor, owner=owner, group=group, channel_ref=channel,
            user_id=identity.get("user_id", ""), user_tier=tier, verified_owner=owner and bool(identity),
            user_grants=json.loads(identity.get("grants","{}")), user_autonomy=json.loads(identity.get("autonomy","{}")),
            user_name=identity.get("display_name",""),
        )
        policy, source = runtime.permissions.resolve_session_policy(ctx)
        rows.append({
            "adapter_id": adapter_id, "kind": kind, "id": actor, "channel": channel,
            "session": ctx.session, "name": name, "user_id": ctx.user_id, "tier": tier,
            "owner": owner, "friend": friend, "allowed": allowed, "reason": reason,
            "policy_source": source, "mode": policy.mode, "full_access": policy.full_access,
        })
    return {"rows": rows, "dm_policies": runtime.permissions.dm_policies}
