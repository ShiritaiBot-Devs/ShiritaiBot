import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type {
  AccessRow,
  AccessRules,
  DirectUser,
  DirectUserTier,
} from "../../../api/types";
import type { ConfigPageProps } from "../../../pages/common";
import { OpenSettingsButton, SettingRow, Switch } from "../../../ui/workspace";
import { SettingSection } from "../SettingsFields";
import { UserPermissions } from "../permissions/UserPermissions";
import { chatPath } from "../../../router/workspaceNavigation";
import { CollaborationBoundary } from "../permissions/CollaborationBoundary";
import { updateMembership, tiers } from "./access";
import { roleForTier } from "../../../lib/permissions";
import { formatCost } from "../../../lib/usageCosts";
import {
  IdentitySettings,
  GroupPointers,
  type IdentityProps,
} from "./IdentitySettings";

type AccountProps = IdentityProps & {
  disabled: boolean;
  changeTier: (tier: DirectUserTier) => void;
};
export function UserAccount({
  user,
  changeTier,
  disabled,
  ...props
}: AccountProps & { user: DirectUser }) {
  const { t } = useTranslation("adapters", { keyPrefix: "dm" });
  const [editing, setEditing] = useState(false);
  const quotaValue = (value: number) =>
    user.quota.kind === "cost" ? formatCost(value) : value.toLocaleString();
  if (editing)
    return (
      <UserPermissions {...props} user={user} close={() => setEditing(false)} />
    );
  return (
    <>
      <SettingSection title={t("account")}>
        <SettingRow label={t("tier")} description={t("tierHint")}>
          {user.tier === "owner" ? (
            t("tiers.owner")
          ) : (
            <ChoiceMenu
              label={t("tier")}
              value={roleForTier(user.tier)}
              onChange={changeTier}
              disabled={disabled}
              options={tiers.map((value) => ({
                value,
                label: t(`tiers.${value}`),
              }))}
            />
          )}
        </SettingRow>
        <SettingRow label={t("permissions")} description={t("permissionsHint")}>
          <OpenSettingsButton
            name={t("permissions")}
            onClick={() => setEditing(true)}
          />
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
                  used: quotaValue(user.quota.used),
                  limit: quotaValue(user.quota.limit),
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
      <IdentitySettings key={user.id} user={user} {...props} />
    </>
  );
}

export function AccessDetail(
  props: ConfigPageProps &
    AccountProps & {
      rules: AccessRules;
      row: AccessRow;
      user?: DirectUser;
    },
) {
  const { config, setConfig, row, rules, user } = props;
  const { t } = useTranslation(["adapters", "common", "memory", "knowledge"]);
  const [target, selectTarget] = useState("");
  const [member, setMember] = useState<{ id: string; actor: string }>();
  const selected = member && props.accounts.get(member.id);
  if (member && selected)
    return (
      <UserPermissions
        {...props}
        user={selected}
        initialSession={row.channel}
        actor={member.actor}
        close={() => setMember(undefined)}
      />
    );
  const group = row.kind === "group";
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
          <SettingRow label={t("dm.ignore")} description={t("dm.ignoreHelp")}>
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
      {group && (
        <GroupPointers
          {...props}
          session={row.channel}
          inspect={(id, actor) => setMember({ id, actor })}
        />
      )}
      {sessions.length > 0 && (
        <SettingSection title={t("dm.scope")}>
          <SettingRow label={t("dm.target")}>
            <ChoiceMenu
              label={t("dm.target")}
              value={binding}
              onChange={selectTarget}
              options={[
                { value: channel, label: t("dm.channel") },
                ...sessions.map((s) => ({
                  value: s.id,
                  label:
                    (s.title || t("dm.untitled", { number: s.number })) +
                    (s.active ? " · " + t("dm.active") : ""),
                })),
              ]}
            />
          </SettingRow>
        </SettingSection>
      )}
      <SettingSection title={t("dm.resources")}>
        <CollaborationBoundary {...props} id={binding} />
        <SettingRow
          label={t("memory:bindings.store")}
          help={t("memory:settings.hint")}
        >
          <ChoiceMenu
            label={t("memory:bindings.store")}
            value={config.memory.sessions[binding] ?? ""}
            onChange={(value) => bind("memory", value)}
            options={[
              { value: "", label: t("memory:bindings.useDefault") },
              ...eligible.map(([value, p]) => ({ value, label: p.name })),
            ]}
          />
        </SettingRow>
        <SettingRow
          label={t("knowledge:bindings.library")}
          description={t("knowledge:bindings.hint")}
        >
          <ChoiceMenu
            label={t("knowledge:bindings.library")}
            value={config.knowledge.sessions[binding] ?? ""}
            onChange={(value) => bind("knowledge", value)}
            options={[
              { value: "", label: t("knowledge:bindings.default") },
              ...Object.entries(libraries).map(([value, p]) => ({
                value,
                label: p.name,
              })),
            ]}
          />
        </SettingRow>
      </SettingSection>
    </div>
  );
}
