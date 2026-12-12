import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { DirectUserTier, DmAccess, DmQuota } from "../../../api/types";
import { LoadingBar } from "../../../components/LoadingBar";
import { QueryErrorNotice } from "../../../components/QueryErrorNotice";
import type { ConfigPageProps } from "../../../pages/common";
import { chatPath } from "../../../router/workspaceNavigation";
import { EnumControl } from "../../../ui/SegmentedControl";
import { SettingRow, Switch } from "../../../ui/workspace";
import { SettingSection } from "../SettingsFields";

const modes = ["legacy", "owner_only", "allowlist", "friends", "open"] as const;
const tiers = ["standard", "trusted", "guest", "blocked"] as const;
const quotaTiers = ["standard", "trusted", "guest"] as const;
const quotaKinds = ["unlimited", "tokens", "turns", "cost"] as const;
const quotaPeriods = ["day", "week", "month"] as const;
const defaultQuota: DmQuota = {
  limit_kind: "tokens",
  limit_period: "day",
  limit_value: 500000,
  max_sessions: 5,
  max_requests_per_minute: 10,
  max_requests_per_day: 200,
  max_tokens_per_day: 500000,
  max_concurrent_turns: 1,
  max_routines: 10,
};
const defaultTier = {
  policy: null,
  allowed_models: [] as string[],
  allow_goal: false,
  personal_memory: true,
  quota: defaultQuota,
};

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
  const updateQuota = (
    tier: (typeof quotaTiers)[number],
    patch: Partial<DmQuota>,
  ) => {
    const current = config.tiers?.[tier] ?? defaultTier;
    setConfig({
      ...config,
      tiers: {
        ...config.tiers,
        [tier]: { ...current, quota: { ...current.quota, ...patch } },
      },
    });
  };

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
      <SettingSection title={t("quotaTitle")}>
        <p className="muted quota-help">{t("quotaHelp")}</p>
        {quotaTiers.map((tier) => {
          const quota = config.tiers?.[tier]?.quota ?? defaultQuota;
          return (
            <SettingRow
              key={tier}
              label={t(`tiers.${tier}`)}
              help={t("quotaTierHelp")}
            >
              <div className="quota-controls">
                <select
                  className="quota-kind"
                  aria-label={t(`tiers.${tier}`)}
                  value={quota.limit_kind}
                  onChange={(event) =>
                    updateQuota(tier, {
                      limit_kind: event.target.value as DmQuota["limit_kind"],
                    })
                  }
                >
                  {quotaKinds.map((kind) => (
                    <option key={kind} value={kind}>
                      {t(`quotaKinds.${kind}`)}
                    </option>
                  ))}
                </select>
                {quota.limit_kind !== "unlimited" && (
                  <>
                    <input
                      className="quota-value"
                      type="number"
                      min={0}
                      aria-label={t("quotaValue")}
                      value={quota.limit_value}
                      onChange={(event) =>
                        updateQuota(tier, {
                          limit_value: Number(event.target.value),
                        })
                      }
                    />
                    <select
                      className="quota-period"
                      aria-label={t("quotaPeriod")}
                      value={quota.limit_period}
                      onChange={(event) =>
                        updateQuota(tier, {
                          limit_period: event.target
                            .value as DmQuota["limit_period"],
                        })
                      }
                    >
                      {quotaPeriods.map((period) => (
                        <option key={period} value={period}>
                          {t(`quotaPeriods.${period}`)}
                        </option>
                      ))}
                    </select>
                  </>
                )}
              </div>
            </SettingRow>
          );
        })}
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
              <div>
                {t("tokens", {
                  today: user.tokens_today.toLocaleString(),
                  month: user.tokens_month.toLocaleString(),
                })}
              </div>
              {user.quota.kind !== "unlimited" && (
                <div className="muted">
                  {t("quotaStatus", {
                    used: user.quota.used.toLocaleString(),
                    limit: user.quota.limit.toLocaleString(),
                    period: t(`quotaPeriods.${user.quota.period}`),
                    reset: user.quota.reset_at
                      ? new Date(user.quota.reset_at).toLocaleString()
                      : "-",
                  })}
                </div>
              )}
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
