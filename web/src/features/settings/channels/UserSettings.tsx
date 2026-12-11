import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { DirectUserTier, DmAccess } from "../../../api/types";
import { LoadingBar } from "../../../components/LoadingBar";
import { QueryErrorNotice } from "../../../components/QueryErrorNotice";
import type { ConfigPageProps } from "../../../pages/common";
import { chatPath } from "../../../router/workspaceNavigation";
import { EnumControl } from "../../../ui/SegmentedControl";
import { SettingRow, Switch } from "../../../ui/workspace";
import { SettingSection } from "../SettingsFields";

const modes = ["legacy", "owner_only", "allowlist", "friends", "open"] as const;
const tiers = ["standard", "trusted", "guest", "blocked"] as const;

export function UserSettings({
  client,
  config,
  setConfig,
  act,
}: ConfigPageProps) {
  const { t } = useTranslation("adapters", { keyPrefix: "dm" });
  const cache = useQueryClient();
  const users = useQuery({
    queryKey: ["dm-users"],
    queryFn: () => client.directUsers(),
    refetchInterval: 10000,
  });
  const access = config.dm_access;
  const update = (patch: Partial<DmAccess>) =>
    setConfig({ ...config, dm_access: { ...access, ...patch } });
  const changeTier = (user: string, tier: DirectUserTier) =>
    void act(async () => {
      await client.updateDirectUser(user, tier);
      await cache.invalidateQueries({ queryKey: ["dm-users"] });
    });

  return (
    <div className="settings-stack">
      <SettingSection title={t("access")}>
        <SettingRow label={t("mode")} help={t("modeHelp")}>
          <EnumControl
            label={t("mode")}
            value={access.mode}
            options={modes.map((value) => ({
              value,
              label: t(`modes.${value}`),
            }))}
            onChange={(mode) => update({ mode })}
          />
        </SettingRow>
        <SettingRow label={t("defaultTier")}>
          <EnumControl
            label={t("defaultTier")}
            value={access.default_tier}
            options={tiers
              .slice(0, 3)
              .map((value) => ({ value, label: t(`tiers.${value}`) }))}
            onChange={(tier) => {
              if (tier !== "blocked") update({ default_tier: tier });
            }}
          />
        </SettingRow>
        <SettingRow label={t("autoFriends")}>
          <Switch
            label={t("autoFriends")}
            value={access.auto_enable_new_friends}
            onChange={(auto_enable_new_friends) =>
              update({ auto_enable_new_friends })
            }
          />
        </SettingRow>
        {(["welcome_message", "reject_reply"] as const).map((key) => (
          <SettingRow key={key} label={t(key)}>
            <input
              aria-label={t(key)}
              value={access[key]}
              maxLength={key === "reject_reply" ? 1000 : 2000}
              onChange={(event) => update({ [key]: event.target.value })}
            />
          </SettingRow>
        ))}
      </SettingSection>
      {users.isPending && <LoadingBar label={t("title")} />}
      {users.isError && <QueryErrorNotice message={users.error.message} />}
      {users.data?.length === 0 && <p className="muted">{t("empty")}</p>}
      {users.data?.map((user) => {
        const title =
          user.display_name || user.identities[0]?.platform_user_id || user.id;
        return (
          <SettingSection key={user.id} title={title}>
            <SettingRow label={t("tier")}>
              {user.tier === "owner" ? (
                t("tiers.owner")
              ) : (
                <EnumControl
                  label={t("tier")}
                  value={user.tier}
                  options={tiers.map((value) => ({
                    value,
                    label: t(`tiers.${value}`),
                  }))}
                  onChange={(tier) => changeTier(user.id, tier)}
                />
              )}
            </SettingRow>
            <SettingRow label={t("identities")}>
              {user.identities.map((identity) => (
                <div key={identity.channel_ref}>
                  {identity.adapter_id} ·{" "}
                  {identity.nickname_cache || identity.platform_user_id}
                </div>
              ))}
            </SettingRow>
            <SettingRow label={t("usage")}>
              {t("tokens", {
                today: user.tokens_today,
                month: user.tokens_month,
              })}
            </SettingRow>
            <SettingRow label={t("sessions", { count: user.sessions.length })}>
              {user.sessions.map((session) => (
                <div key={session.id}>
                  <a href={"#/" + chatPath(session.id)}>
                    {session.title || t("untitled", { number: session.number })}
                  </a>
                  {Boolean(session.active) && <> · {t("active")}</>}
                </div>
              ))}
            </SettingRow>
          </SettingSection>
        );
      })}
    </div>
  );
}
