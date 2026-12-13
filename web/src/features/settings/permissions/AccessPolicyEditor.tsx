import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ChevronRight, RotateCcw } from "lucide-react";
import { useTranslation } from "react-i18next";
import type {
  ConfigSnapshot,
  DirectUserTier,
  SessionPolicy,
  Settings,
  UserTierConfig,
} from "../../../api/types";
import { useFullAccessConfirmation } from "../../../components/FullAccessConfirmation";
import { CONFIG_SNAPSHOT_KEY } from "../../../hooks/useConfigDraft";
import { usePolicyTarget } from "../../../hooks/usePolicyTarget";
import { matchPreset } from "../../../lib/permissions";
import { sessionRole } from "../../../lib/sessions";
import type { ConfigPageProps } from "../../../pages/common";
import { SettingRow } from "../../../ui/workspace";
import { SettingSection } from "../SettingsFields";
import { PolicyGrants } from "./PolicyGrants";
import {
  GuardRow,
  IsolationRow,
  ModeRow,
  PresetRow,
  RiskRows,
} from "./PolicyRows";
import { ToolPermissions } from "./ToolPermissions";
import "./permissions.css";

interface AccessScope {
  session?: string;
  channel?: string;
  tier?: DirectUserTier | "owner";
  group?: boolean;
  owner?: boolean;
  dmPolicies?: Record<string, SessionPolicy>;
}

function basePolicy(
  config: Settings,
  { session, channel, tier, group, owner, dmPolicies }: AccessScope,
) {
  const policy = config.policy;
  const id = session ?? channel;
  if (id && dmPolicies?.[id])
    return { profile: dmPolicies[id], source: "session" } as const;
  if (session && session !== channel && policy.sessions[session])
    return { profile: policy.sessions[session], source: "session" } as const;
  if (channel && policy.sessions[channel])
    return { profile: policy.sessions[channel], source: "channel" } as const;
  if (group || id?.startsWith("group:"))
    return { profile: policy.group_default, source: "group_default" } as const;
  const selectedTier = owner ? "owner" : tier;
  const tierPolicy =
    selectedTier &&
    selectedTier !== "blocked" &&
    config.tiers?.[selectedTier]?.policy;
  if (tierPolicy) return { profile: tierPolicy, source: "tier" } as const;
  if (owner || tier === "owner")
    return { profile: policy.owner_default, source: "owner_default" } as const;
  return {
    profile: policy.private_default,
    source: "private_default",
  } as const;
}

export function resolveAccessPolicy(config: Settings, scope: AccessScope) {
  const { profile, source } = basePolicy(config, scope);
  if (matchPreset(profile.risks) === "full_access")
    return {
      profile: {
        ...profile,
        mode: "agent" as const,
        shell_workspace_isolation: false,
      },
      source,
    };
  if (sessionRole(scope.channel ?? scope.session ?? "") === "feishu-group")
    return { profile: { ...profile, mode: "chat" as const }, source };
  return { profile, source };
}

type EditorProps = ConfigPageProps &
  AccessScope & { defaultTier?: UserTierConfig };

export function AccessPolicyEditor(props: EditorProps) {
  const id = props.session ?? props.channel;
  return <PolicyEditor key={id ?? props.tier} {...props} />;
}

function PolicyEditor(props: EditorProps) {
  const {
    client,
    config,
    setConfig,
    act,
    session,
    channel,
    tier,
    defaultTier,
    dmPolicies,
  } = props;
  const { t } = useTranslation(["approvals", "common", "permissions"]);
  const [expanded, setExpanded] = useState(false);
  const [confirmRemoval, setConfirmRemoval] = useState(false);
  const cache = useQueryClient();
  const id = session ?? channel;
  const { source, profile } = resolveAccessPolicy(config, props);
  const stored = id && dmPolicies?.[id];
  const tierConfig =
    tier && tier !== "blocked"
      ? (config.tiers?.[tier] ?? defaultTier)
      : undefined;
  const hasOverride = id
    ? Boolean(config.policy.sessions[id])
    : Boolean(tierConfig?.policy);
  function update(policy: SessionPolicy | null) {
    if (id) {
      const sessions = { ...config.policy.sessions };
      if (policy) sessions[id] = policy;
      else delete sessions[id];
      setConfig({ ...config, policy: { ...config.policy, sessions } });
    } else if (tier && tier !== "blocked" && tierConfig) {
      setConfig({
        ...config,
        tiers: { ...config.tiers, [tier]: { ...tierConfig, policy } },
      });
    }
  }
  const state = usePolicyTarget({
    client,
    config,
    setConfig,
    saved: cache.getQueryData<ConfigSnapshot>(CONFIG_SNAPSHOT_KEY),
    fixed: { session: id, profile, loadTools: expanded, onChange: update },
  });
  const { selectPreset, warningDialog } = useFullAccessConfirmation(
    id ?? tier ?? "",
    state.applyPreset,
  );
  if (stored) {
    const preset = matchPreset(profile.risks);
    const remove = () =>
      void act(async () => {
        await client.removeAccessPolicy(id);
        await Promise.all([
          cache.invalidateQueries({ queryKey: ["access"] }),
          cache.invalidateQueries({ queryKey: ["tools", id] }),
        ]);
      });
    return (
      <SettingSection title={t("toolTable")}>
        <SettingRow label={t("accessSource.session")} help={t("storedHelp")}>
          <span>
            {profile.mode === "agent" ? "Agent" : "Chat"} ·{" "}
            {preset === "custom"
              ? t("preset.custom")
              : t(`permissions:preset.${preset}.shortLabel`)}
          </span>
        </SettingRow>
        <SettingRow label={t("removeStored")}>
          {confirmRemoval ? (
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                className="policy-text-btn"
                onClick={() => setConfirmRemoval(false)}
              >
                {t("common:cancel")}
              </button>
              <button
                type="button"
                className="policy-text-btn"
                onClick={remove}
              >
                {t("confirmRemoveStored")}
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="policy-text-btn"
              onClick={() => setConfirmRemoval(true)}
            >
              {t("restoreInherited")}
            </button>
          )}
        </SettingRow>
      </SettingSection>
    );
  }
  return (
    <div className="settings-stack">
      {warningDialog}
      <SettingSection title={t("toolTable")}>
        <SettingRow label={t("sourceLabel")} help={t("sourceHelp")}>
          <div className="flex flex-wrap items-center gap-2">
            <span>{t(`accessSource.${source}`)}</span>
            {hasOverride && (
              <button
                type="button"
                className="policy-text-btn inline-flex items-center gap-1"
                onClick={() => update(null)}
              >
                <RotateCcw size={13} /> {t("restoreInherited")}
              </button>
            )}
          </div>
        </SettingRow>
        <ModeRow state={state} />
        <PresetRow state={state} selectPreset={selectPreset} />
        {expanded && (
          <>
            <IsolationRow state={state} />
            <GuardRow state={state} />
            <RiskRows state={state} selectPreset={selectPreset} />
          </>
        )}
      </SettingSection>
      {state.fullAccess && (
        <p role="status" className="muted">
          {t("fullAccessHint")}
        </p>
      )}
      <button
        type="button"
        className="collection-back"
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
      >
        <ChevronRight className="work-chevron" size={15} />
        {t("detailsLabel")}
      </button>
      {expanded && (
        <>
          <ToolPermissions state={state} />
          <PolicyGrants state={state} client={client} />
        </>
      )}
    </div>
  );
}
