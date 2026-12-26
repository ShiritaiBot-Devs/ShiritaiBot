import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { DmAccess, DmQuota, UserTierConfig } from "../../../api/types";
import type { ConfigPageProps } from "../../../pages/common";
import { accessRules, updateAccessRules } from "../../../lib/access";
import { EnumControl, SegmentedControl } from "../../../ui/SegmentedControl";
import { Control } from "../../../ui/FieldControl";
import { SettingRow, Switch } from "../../../ui/workspace";
import { SettingSection, SettingsFields } from "../SettingsFields";
import { AccessList } from "./AccessList";
import { RolePermissions } from "../permissions/UserPermissions";
import { tierSettings } from "../../../lib/permissions";
import "./user-settings.css";

const modes = ["legacy", "owner_only", "allowlist", "friends", "open"] as const;
const tiers = ["standard", "trusted", "guest", "blocked"] as const;
const quotaTiers = ["admin", "maintainer", "member", "guest"] as const;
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

const tabs = ["private", "group", "tiers", "access"] as const;

export function UserSettings(props: ConfigPageProps) {
  const { t } = useTranslation("adapters", { keyPrefix: "dm" });
  const query = new URLSearchParams(location.hash.split("?")[1]);
  const [tab, setTab] = useState<(typeof tabs)[number]>(
    () => tabs.find((key) => key === query.get("view")) ?? "private",
  );
  const [adapter, setAdapter] = useState(() => query.get("adapter") ?? "");
  const filter = props.config.adapters.some((item) => item.id === adapter)
    ? adapter
    : "";
  return (
    <div className="settings-stack dm-user-settings">
      <SegmentedControl
        label={t("title")}
        value={tab}
        options={tabs.map((value) => ({ value, label: t(`tabs.${value}`) }))}
        onChange={setTab}
      />
      {tab === "access" ? (
        <AccessSettings {...props} />
      ) : tab === "tiers" ? (
        <TierSettings {...props} />
      ) : (
        <AccessList
          {...props}
          key={tab}
          kind={tab}
          adapter={filter}
          setAdapter={setAdapter}
        />
      )}
    </div>
  );
}

function AccessSettings({ config, setConfig }: ConfigPageProps) {
  const { t } = useTranslation("adapters", { keyPrefix: "dm" });
  const access = config.dm_access;
  const update = (patch: Partial<DmAccess>) =>
    setConfig({ ...config, dm_access: { ...access, ...patch } });
  const sharedPersonas = config.public_personas ?? [];
  const qq = config.adapters.filter((a) => a.type !== "feishu");
  return (
    <>
      {qq.length > 0 && (
        <SettingSection title={t("autoGroups")} help={t("autoGroupsHelp")}>
          {qq.map((item) => (
            <SettingRow key={item.id} label={item.id}>
              <Switch
                label={item.id}
                value={accessRules(config, item).auto_enable_new_groups}
                onChange={(auto_enable_new_groups) =>
                  setConfig(
                    updateAccessRules(config, item, { auto_enable_new_groups }),
                  )
                }
              />
            </SettingRow>
          ))}
        </SettingSection>
      )}
      <SettingSection title={t("access")}>
        <SettingRow label={t("mode")} description={t("modeHelp")}>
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
        <SettingRow label={t("autoBank")} description={t("autoBankHelp")}>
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
    </>
  );
}

function TierSettings(props: ConfigPageProps) {
  const { config, setConfig } = props;
  const { t } = useTranslation("adapters", { keyPrefix: "dm" });
  const [tier, selectTier] = useState<(typeof quotaTiers)[number]>("member");
  const [section, selectSection] = useState<"permissions" | "quota">(() => {
    const field = new URLSearchParams(location.hash.split("?")[1]).get("field");
    return field &&
      !["adapters:dm.tabs.tiers", "adapters:dm.permissions"].includes(field)
      ? "quota"
      : "permissions";
  });
  const current = tierSettings(config, tier) ?? defaultTier;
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
  return (
    <>
      <SettingSection title={t("tabs.tiers")}>
        <SettingRow label={t("tier")} description={t("roleHint")}>
          <EnumControl
            label={t("tier")}
            value={tier}
            options={quotaTiers.map((value) => ({
              value,
              label: t(`tiers.${value}`),
            }))}
            onChange={selectTier}
          />
        </SettingRow>
      </SettingSection>
      <SegmentedControl
        label={t("tabs.tiers")}
        value={section}
        onChange={selectSection}
        options={[
          { value: "permissions", label: t("permissions") },
          { value: "quota", label: t("quotaTitle") },
        ]}
      />
      {section === "permissions" ? (
        <RolePermissions {...props} tier={tier} />
      ) : (
        <SettingSection title={t("quotaTitle")} help={t("quotaHelp")}>
          <SettingRow
            key={`usage-${tier}`}
            label={t("quotaMetric")}
            help={t("quotaTierHelp")}
          >
            <div className="quota-controls">
              <ChoiceMenu
                className="quota-kind"
                label={t("quotaMetric")}
                value={quota.limit_kind}
                options={quotaKinds.map((value) => ({
                  value,
                  label: t(`quotaKinds.${value}`),
                }))}
                onChange={(limit_kind) => updateQuota({ limit_kind })}
              />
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
                  <ChoiceMenu
                    className="quota-period"
                    label={t("quotaPeriod")}
                    value={quota.limit_period}
                    options={quotaPeriods.map((value) => ({
                      value,
                      label: t(`quotaPeriods.${value}`),
                    }))}
                    onChange={(limit_period) => updateQuota({ limit_period })}
                  />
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
            {quota.limit_kind === "cost" && <>{t("quotaCostHelp")} </>}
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
          <SettingRow label={t("allowGoal")} description={t("allowGoalHelp")}>
            <Switch
              label={t("allowGoal")}
              value={current.allow_goal}
              onChange={(allow_goal) => updateTier({ allow_goal })}
            />
          </SettingRow>
          <SettingRow
            label={t("personalMemory")}
            description={t("personalMemoryHelp")}
          >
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
            <SettingRow
              label={t("allowedModels")}
              help={t("allowedModelsHelp")}
            >
              <span className="muted">{t("noModels")}</span>
            </SettingRow>
          )}
        </SettingSection>
      )}
    </>
  );
}
