import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type {
  DirectUserTier,
  DmAccess,
  DmQuota,
  UserTierConfig,
} from "../../../api/types";
import { LoadingBar } from "../../../components/LoadingBar";
import { QueryErrorNotice } from "../../../components/QueryErrorNotice";
import type { ConfigPageProps } from "../../../pages/common";
import { chatPath } from "../../../router/workspaceNavigation";
import { EnumControl, SegmentedControl } from "../../../ui/SegmentedControl";
import { Control } from "../../../ui/FieldControl";
import { SettingRow, Switch } from "../../../ui/workspace";
import { SettingSection, SettingsFields } from "../SettingsFields";
import "./user-settings.css";

const modes = ["legacy", "owner_only", "allowlist", "friends", "open"] as const;
const tiers = ["standard", "trusted", "guest", "blocked"] as const;
const quotaTiers = ["standard", "trusted", "guest"] as const;
const quotaKinds = ["unlimited", "tokens", "turns", "cost"] as const;
const quotaPeriods = ["day", "week", "month"] as const;
const defaultQuota: DmQuota = {
  limit_kind: "tokens",
  limit_period: "day",
  limit_value: 0,
  max_sessions: 5,
  max_requests_per_minute: 10,
  max_requests_per_day: 200,
  max_tokens_per_day: 500000,
  max_concurrent_turns: 1,
  max_routines: 10,
};
const defaultTier: UserTierConfig = {
  policy: null,
  allowed_models: [],
  allow_goal: false,
  personal_memory: true,
  quota: defaultQuota,
};
const limits = [
  ["max_sessions", 1000],
  ["max_routines", 1000],
  ["max_requests_per_minute", undefined],
  ["max_requests_per_day", undefined],
  ["max_concurrent_turns", 32],
  ["max_tokens_per_day", undefined],
] as const;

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
  const [tier, selectTier] = useState<(typeof quotaTiers)[number]>("standard");
  const current = config.tiers?.[tier] ?? defaultTier;
  const quota = current.quota;
  const updateTier = (patch: Partial<UserTierConfig>) => {
    setConfig({
      ...config,
      tiers: {
        ...config.tiers,
        [tier]: { ...current, ...patch },
      },
    });
  };
  const updateQuota = (patch: Partial<DmQuota>) =>
    updateTier({ quota: { ...quota, ...patch } });
  const dailyTokens =
    quota.limit_kind === "tokens" && quota.limit_period === "day";
  const effectiveLimit =
    quota.limit_value || (dailyTokens ? quota.max_tokens_per_day : 0);
  const models = config.models.filter((model) => model.kind !== "embedding");
  const sharedPersonas = config.public_personas ?? [];

  return (
    <div className="settings-stack dm-user-settings">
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
        <SettingRow label={t("autoBank")} help={t("autoBankHelp")}>
          <Switch
            label={t("autoBank")}
            value={config.memory.auto_provision_user_bank ?? false}
            onChange={(enabled) =>
              setConfig({
                ...config,
                memory: { ...config.memory, auto_provision_user_bank: enabled },
              })
            }
          />
        </SettingRow>
        {config.personas.length || sharedPersonas.length ? (
          <SettingsFields
            value={config}
            fields={[
              {
                key: "public_personas",
                kind: "multiselect",
                label: t("publicPersonas"),
                help: t("publicPersonasHelp"),
                options: [
                  ...new Set([
                    ...config.personas.map((persona) => persona.id),
                    ...sharedPersonas,
                  ]),
                ],
                optionLabels: Object.fromEntries(
                  config.personas.map((persona) => [
                    persona.id,
                    persona.name || persona.id,
                  ]),
                ),
              },
            ]}
            onChange={setConfig}
          />
        ) : (
          <SettingRow
            label={t("publicPersonas")}
            help={t("publicPersonasHelp")}
          >
            <span className="muted">{t("noPersonas")}</span>
          </SettingRow>
        )}
      </SettingSection>
      <SettingSection title={t("quotaTitle")} help={t("quotaHelp")}>
        <div className="dm-tier-picker">
          <SegmentedControl
            label={t("quotaTitle")}
            value={tier}
            options={quotaTiers.map((value) => ({
              value,
              label: t(`tiers.${value}`),
            }))}
            onChange={selectTier}
          />
        </div>
        <SettingRow
          key={`usage-${tier}`}
          label={t("quotaMetric")}
          help={t("quotaTierHelp")}
        >
          <div className="quota-controls">
            <select
              className="quota-kind"
              aria-label={t("quotaMetric")}
              value={quota.limit_kind}
              onChange={(event) =>
                updateQuota({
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
                <div className="quota-value">
                  <Control
                    spec={{
                      key: "limit_value",
                      kind: "number",
                      label: t("quotaValue"),
                      min: 0,
                      step: quota.limit_kind === "cost" ? 0.01 : 1,
                    }}
                    value={quota.limit_value}
                    onChange={(value) =>
                      updateQuota({ limit_value: Number(value) })
                    }
                  />
                </div>
                <select
                  className="quota-period"
                  aria-label={t("quotaPeriod")}
                  value={quota.limit_period}
                  onChange={(event) =>
                    updateQuota({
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
        <p className="muted quota-help" role="status">
          {quota.limit_kind === "unlimited" || !effectiveLimit
            ? t("noUsageLimit")
            : t(
                dailyTokens && !quota.limit_value
                  ? "usingFallback"
                  : "effectiveQuota",
                {
                  limit: effectiveLimit.toLocaleString(undefined, {
                    maximumFractionDigits: 10,
                  }),
                  kind: t(`quotaKinds.${quota.limit_kind}`),
                  period: t(`quotaPeriods.${quota.limit_period}`),
                },
              )}{" "}
          {t("limitsHelp")}
        </p>
        <div className="dm-tier-limits" key={tier}>
          {limits.map(([key, max]) => (
            <SettingRow
              key={key}
              label={t(`limits.${key}`)}
              help={t(`limitsHelpText.${key}`)}
            >
              <Control
                spec={{
                  key,
                  kind: "number",
                  label: t(`limits.${key}`),
                  min: 0,
                  max,
                  step: 1,
                }}
                value={quota[key]}
                onChange={(value) => updateQuota({ [key]: Number(value) })}
              />
            </SettingRow>
          ))}
        </div>
        <SettingRow label={t("allowGoal")} help={t("allowGoalHelp")}>
          <Switch
            label={t("allowGoal")}
            value={current.allow_goal}
            onChange={(allow_goal) => updateTier({ allow_goal })}
          />
        </SettingRow>
        <SettingRow label={t("personalMemory")} help={t("personalMemoryHelp")}>
          <Switch
            label={t("personalMemory")}
            value={current.personal_memory}
            onChange={(personal_memory) => updateTier({ personal_memory })}
          />
        </SettingRow>
        {models.length || current.allowed_models.length ? (
          <SettingsFields
            value={current}
            fields={[
              {
                key: "allowed_models",
                kind: "multiselect",
                label: t("allowedModels"),
                help: t("allowedModelsHelp"),
                options: [
                  ...new Set([
                    ...models.map((model) => model.id),
                    ...current.allowed_models,
                  ]),
                ],
              },
            ]}
            onChange={updateTier}
          />
        ) : (
          <SettingRow label={t("allowedModels")} help={t("allowedModelsHelp")}>
            <span className="muted">{t("noModels")}</span>
          </SettingRow>
        )}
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
              {user.quota.kind !== "unlimited" && user.quota.limit > 0 && (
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
