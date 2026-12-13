import { useTranslation } from "react-i18next";
import type {
  PermissionPreset,
  SessionPolicy,
  ToolPermission,
} from "../../../api/types";
import type { PolicyTarget } from "../../../hooks/usePolicyTarget";
import {
  PERMISSION_PRESETS,
  RISK_META,
  RISK_ORDER,
  guardDestructive,
  matchPreset,
  normalizeRisks,
} from "../../../lib/permissions";
import { SettingRow, Switch } from "../../../ui/workspace";
import { SegmentedControl } from "../../../ui/SegmentedControl";

type Props = { state: PolicyTarget };
type PresetProps = Props & { selectPreset: (p: PermissionPreset) => void };

export function ModeRow({ state }: Props) {
  const { t } = useTranslation("approvals");
  const { fullAccess, forcedChat, mode, update, profile } = state;
  return (
    <SettingRow
      label={t("mode.label")}
      help={t(
        fullAccess
          ? "fullAccessHint"
          : forcedChat
            ? "mode.feishuGroup"
            : "chatHint",
      )}
    >
      <SegmentedControl
        label={t("mode.label")}
        disabled={forcedChat || fullAccess}
        value={mode === "chat" ? "chat" : "agent"}
        onChange={(v) => update({ ...profile, mode: v } as SessionPolicy)}
        options={[
          { value: "chat", label: "Chat" },
          { value: "agent", label: "Agent" },
        ]}
      />
    </SettingRow>
  );
}

export function IsolationRow({ state }: Props) {
  const { t } = useTranslation("approvals");
  const { fullAccess, update, profile } = state;
  return (
    <SettingRow label={t("sandbox.label")} help={t("sandbox.help")}>
      <Switch
        label={t("sandbox.label")}
        disabled={fullAccess}
        value={
          !fullAccess && !!(profile as SessionPolicy).shell_workspace_isolation
        }
        onChange={(v) =>
          update({
            ...profile,
            shell_workspace_isolation: v,
          } as SessionPolicy)
        }
      />
    </SettingRow>
  );
}

export function GuardRow({ state }: Props) {
  const { t } = useTranslation("approvals");
  const { fullAccess, update, profile } = state;
  return (
    <SettingRow
      label={t("guardDestructive.label")}
      help={t("guardDestructive.help")}
    >
      <Switch
        label={t("guardDestructive.label")}
        disabled={fullAccess}
        value={guardDestructive(profile)}
        onChange={(v) =>
          update({
            ...profile,
            guard_destructive: v ? "on" : "off",
          })
        }
      />
    </SettingRow>
  );
}

export function PresetRow({ state, selectPreset }: PresetProps) {
  const { t } = useTranslation("approvals");
  const preset = matchPreset(state.profile.risks);
  return (
    <SettingRow label={t("preset.label")} help={t("preset.help")}>
      <select
        aria-label={t("preset.label")}
        data-preset={preset}
        value={preset}
        onChange={(e) => {
          const p = PERMISSION_PRESETS.find(
            (item) => item.value === e.target.value,
          );
          if (p) selectPreset(p.value);
        }}
      >
        {preset === "custom" && (
          <option value="custom">{t("preset.custom")}</option>
        )}
        {PERMISSION_PRESETS.map((p) => (
          <option key={p.value} value={p.value} data-preset={p.value}>
            {p.shortLabel}
          </option>
        ))}
      </select>
    </SettingRow>
  );
}

export function RiskRows({ state, selectPreset }: PresetProps) {
  const { t } = useTranslation(["approvals", "permissions"]);
  const { profile, update } = state;
  const risks = normalizeRisks(profile.risks);
  return (
    <>
      {RISK_ORDER.map((level) => (
        <SettingRow
          key={level}
          label={RISK_META[level].label}
          help={RISK_META[level].description}
        >
          <select
            aria-label={t("riskDefault", { risk: RISK_META[level].label })}
            value={risks[level]}
            onChange={(e) => {
              const next = {
                ...risks,
                [level]: e.target.value as ToolPermission,
              };
              if (matchPreset(next) === "full_access")
                selectPreset("full_access");
              else update({ ...profile, risks: next });
            }}
          >
            {(["deny", "manual", "auto", "allow"] as const).map((v) => (
              <option key={v} value={v}>
                {t(`permissions:short.${v}`)}
              </option>
            ))}
          </select>
        </SettingRow>
      ))}
    </>
  );
}
