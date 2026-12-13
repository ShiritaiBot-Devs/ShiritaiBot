import { useState } from "react";
import { useTranslation } from "react-i18next";
import type {
  AccessRow,
  AccessRules,
  DirectUser,
  DirectUserTier,
  SessionPolicy,
} from "../../../api/types";
import type { ConfigPageProps } from "../../../pages/common";
import { SettingRow, Switch } from "../../../ui/workspace";
import { SettingSection } from "../SettingsFields";
import { chatPath } from "../../../router/workspaceNavigation";
import { AccessPolicyEditor } from "../permissions/AccessPolicyEditor";
import { updateMembership, tiers } from "./access";

type AccountProps = {
  disabled: boolean;
  changeTier: (tier: DirectUserTier) => void;
};
export function UserAccount({
  user,
  changeTier,
  disabled,
}: AccountProps & { user: DirectUser }) {
  const { t } = useTranslation("adapters", { keyPrefix: "dm" });
  return (
    <SettingSection title={t("account")}>
      <SettingRow label={t("tier")} help={t("tierHint")}>
        {user.tier === "owner" ? (
          t("tiers.owner")
        ) : (
          <select
            aria-label={t("tier")}
            value={user.tier}
            onChange={(e) => changeTier(e.target.value as DirectUserTier)}
            disabled={disabled}
          >
            {tiers.map((tier) => (
              <option key={tier} value={tier}>
                {t(`tiers.${tier}`)}
              </option>
            ))}
          </select>
        )}
      </SettingRow>
      <SettingRow label={t("usage")}>
        <div>
          {t("tokens", {
            today: user.tokens_today.toLocaleString(),
            month: user.tokens_month.toLocaleString(),
          })}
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
        </div>
      </SettingRow>
      <SettingRow label={t("identities")}>
        <div>
          {user.identities.map((identity) => (
            <div key={identity.channel_ref}>
              {identity.adapter_id} ·{" "}
              {identity.nickname_cache || identity.platform_user_id}
            </div>
          ))}
        </div>
      </SettingRow>
      {user.sessions.length > 0 && (
        <SettingRow label={t("sessions", { count: user.sessions.length })}>
          <div>
            {user.sessions.map((session) => (
              <div key={session.id}>
                <a href={"#/" + chatPath(session.id)}>
                  {session.title || t("untitled", { number: session.number })}
                </a>
                {!!session.active && " · " + t("active")}
              </div>
            ))}
          </div>
        </SettingRow>
      )}
    </SettingSection>
  );
}

export function AccessDetail(
  props: ConfigPageProps &
    AccountProps & {
      rules: AccessRules;
      row: AccessRow;
      user?: DirectUser;
      policies?: Record<string, SessionPolicy>;
    },
) {
  const { config, setConfig, row, rules, user, policies } = props;
  const { t } = useTranslation(["adapters", "common", "memory", "knowledge"]);
  const [target, selectTarget] = useState("");
  const group = row.kind === "group";
  const tier = user?.tier || row.tier || undefined;
  const sessions =
    user?.sessions.filter(
      (s) => s.channel_ref === row.channel && s.id !== row.channel,
    ) ?? [];
  const session = sessions.find((s) => s.id === target)?.id;
  const channel = row.channel;
  const binding = session ?? channel;
  const profiles = {
    default: { name: t("memory:profiles.default"), audience: "personal" },
    feishu: { name: t("memory:profiles.feishu"), audience: "personal" },
    ...config.memory.profiles,
  };
  const eligible = Object.entries(profiles).filter(
    ([, p]) => p.audience === (row.owner ? "personal" : "shared"),
  );
  const libraries = {
    ...config.knowledge.libraries,
    default: { name: t("knowledge:defaultLibrary") },
  };
  function bind(key: "memory" | "knowledge", value: string) {
    const next = { ...config[key].sessions };
    if (value) next[binding] = value;
    else delete next[binding];
    setConfig({ ...config, [key]: { ...config[key], sessions: next } });
  }
  const membership = group ? "groups" : "friends";
  const ignored = rules.ignore_users.includes(row.id);
  return (
    <div className="settings-stack">
      <SettingSection title={t("dm.status")}>
        <SettingRow label={t(row.allowed ? "dm.allowed" : "dm.denied")}>
          {t(`dm.reasons.${row.reason}`)}
        </SettingRow>
        {(!row.owner || rules.friends.includes(row.id)) && (
          <SettingRow
            label={t(group ? "dm.enabled" : "dm.allowlist")}
            help={group ? undefined : t("dm.modeHelp")}
          >
            <Switch
              label={t(group ? "dm.enabled" : "dm.allowlist")}
              value={rules[membership].includes(row.id)}
              onChange={(v) =>
                setConfig(updateMembership(config, [row], membership, v))
              }
            />
          </SettingRow>
        )}
        {!group && (!row.owner || ignored) && (
          <SettingRow label={t("dm.ignore")} help={t("dm.ignoreHelp")}>
            <Switch
              label={t("dm.ignore")}
              value={ignored}
              onChange={(v) =>
                setConfig(updateMembership(config, [row], "ignore_users", v))
              }
            />
          </SettingRow>
        )}
      </SettingSection>
      {user && <UserAccount {...props} user={user} />}
      {sessions.length > 0 && (
        <SettingSection title={t("dm.scope")}>
          <SettingRow label={t("dm.target")}>
            <select
              aria-label={t("dm.target")}
              value={binding}
              onChange={(e) => selectTarget(e.target.value)}
            >
              <option value={channel}>{t("dm.channel")}</option>
              {sessions.map((s) => (
                <option value={s.id} key={s.id}>
                  {s.title || t("dm.untitled", { number: s.number })}
                  {!!s.active && " · " + t("dm.active")}
                </option>
              ))}
            </select>
          </SettingRow>
        </SettingSection>
      )}
      <AccessPolicyEditor
        {...props}
        tier={tier}
        channel={channel}
        session={session}
        dmPolicies={policies}
        owner={row.owner}
        group={group}
      />
      <SettingSection title={t("dm.resources")}>
        <SettingRow
          label={t("memory:bindings.store")}
          help={t("memory:settings.hint")}
        >
          <select
            aria-label={t("memory:bindings.store")}
            value={config.memory.sessions[binding] ?? ""}
            onChange={(e) => bind("memory", e.target.value)}
          >
            <option value="">{t("memory:bindings.useDefault")}</option>
            {eligible.map(([id, p]) => (
              <option key={id} value={id}>
                {p.name}
              </option>
            ))}
          </select>
        </SettingRow>
        <SettingRow
          label={t("knowledge:bindings.library")}
          help={t("knowledge:bindings.hint")}
        >
          <select
            aria-label={t("knowledge:bindings.library")}
            value={config.knowledge.sessions[binding] ?? ""}
            onChange={(e) => bind("knowledge", e.target.value)}
          >
            <option value="">{t("knowledge:bindings.default")}</option>
            {Object.entries(libraries).map(([id, p]) => (
              <option key={id} value={id}>
                {p.name}
              </option>
            ))}
          </select>
        </SettingRow>
      </SettingSection>
    </div>
  );
}
