"""Access decisions and membership for each platform binding."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal

from pydantic import Field

from shiritaibot.core import Model
from shiritaibot.i18n import t

if TYPE_CHECKING:
    from shiritaibot.config import AdapterConfig


class DmAccessConfig(Model):
    mode: Literal["legacy", "owner_only", "allowlist", "friends", "open"] = "legacy"
    default_tier: Literal["trusted", "standard", "guest", "maintainer", "member"] = "standard"
    auto_enable_new_friends: bool = True
    reject_reply: str = Field(default="", max_length=1000)
    welcome_message: str = Field(default="", max_length=2000)


class AccessRules(Model):
    groups: list[str] = Field(default_factory=list)
    friends: list[str] = Field(default_factory=list)
    ignore_users: list[str] = Field(default_factory=list)
    auto_enable_new_groups: bool = False

    def for_binding(self, adapter: AdapterConfig) -> AccessRules:
        if adapter.type == "feishu":
            if any(not re.fullmatch(r"oc_[A-Za-z0-9]+", group) for group in self.groups):
                raise ValueError(t("config.feishuGroup"))
            if self.groups and not adapter.wake_keywords:
                raise ValueError(t("config.feishuWakeWord"))
        if adapter.type == "qq_official":
            if any(
                not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)
                for value in [*self.groups, *self.friends, *self.ignore_users] if value
            ):
                raise ValueError(t("config.qqOpenId"))
            if not self.groups and "auto_enable_new_groups" not in self.model_fields_set:
                return self.model_copy(update={"auto_enable_new_groups": True})
        return self


def binding_key(adapter: AdapterConfig) -> str:
    if adapter.type == "qq_official":
        return f"{adapter.id}:qqofficial.{adapter.app_id}"
    if adapter.type == "feishu":
        return f"{adapter.id}:{adapter.feishu_binding}"
    return f"{adapter.id}:{adapter.type}" if adapter.extension else adapter.id


class AccessControl(Model):
    instances: dict[str, AccessRules] = Field(default_factory=dict)

    def rules(self, adapter: AdapterConfig) -> AccessRules:
        saved = self.instances.get(binding_key(adapter))
        if saved is not None:
            return saved
        # Standalone adapter constructors from older integrations may still supply lists.
        return adapter.legacy_access or AccessRules(auto_enable_new_groups=adapter.type == "qq_official")

    def group_allowed(self, adapter: AdapterConfig, group_id: str) -> bool:
        return group_id in self.rules(adapter).groups

    def auto_groups(self, adapter: AdapterConfig) -> bool:
        return self.rules(adapter).auto_enable_new_groups

    def enable_joined_group(self, adapter: AdapterConfig, group_id: str) -> bool:
        rules = self.rules(adapter)
        if not rules.auto_enable_new_groups or group_id in rules.groups:
            return False
        updated = rules.model_copy(update={"groups": [*rules.groups, group_id]})
        self.instances[binding_key(adapter)] = updated.for_binding(adapter)
        return True

    def ignored(self, adapter: AdapterConfig, actor: str) -> bool:
        return actor in self.rules(adapter).ignore_users

    @staticmethod
    def uses_friends(adapter: AdapterConfig, policy: DmAccessConfig) -> bool:
        if adapter.type == "onebot11":
            return policy.mode in {"legacy", "friends"}
        return adapter.type == "qq_official" and policy.mode == "friends" and policy.auto_enable_new_friends

    def dm_admission(
        self, adapter: AdapterConfig, actor: str, policy: DmAccessConfig, *, friend: bool = False,
    ) -> tuple[bool, str]:
        if not actor or self.ignored(adapter, actor):
            return False, "ignored"
        if actor == adapter.owner_id:
            return True, "owner"
        if policy.mode == "owner_only" or (policy.mode == "legacy" and adapter.type == "feishu"):
            return False, "owner_only"
        if policy.mode == "open":
            return True, "open"
        if actor in self.rules(adapter).friends:
            return True, "allowlist"
        if friend and self.uses_friends(adapter, policy):
            return True, "friend"
        return False, "not_allowed"
