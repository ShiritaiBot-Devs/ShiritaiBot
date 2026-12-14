import { useTranslation } from "react-i18next";
import type { PermissionPreset, SessionPolicy } from "../../../api/types";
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
import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { SegmentedControl } from "../../../ui/SegmentedControl";

type Props = { state: PolicyTarget };
type PresetProps = Props & { selectPreset: (p: PermissionPreset) => void };

export function ModeRow({ state }: Props) {
  const { t } = useTranslation("approvals");
  const { fullAccess, forcedChat, mode, update, profile } = state;
  return (
    <SettingRow
      label={t("mode.label")}
      description={t(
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
    <SettingRow label={t("sandbox.label")} description={t("sandbox.help")}>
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
      description={t("guardDestructive.help")}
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
    <SettingRow label={t("preset.label")} description={t("preset.help")}>
      <ChoiceMenu
        label={t("preset.label")}
        className={preset === "full_access" ? "policy-full-access" : undefined}
        value={preset}
        onChange={(value) => {
          if (value !== "custom") selectPreset(value);
        }}
        options={[
          ...(preset === "custom"
            ? [{ value: "custom" as const, label: t("preset.custom") }]
            : []),
          ...PERMISSION_PRESETS.map((p) => ({
            value: p.value,
            label: p.shortLabel,
            title: p.hint,
            className:
              p.value === "full_access" ? "policy-full-access" : undefined,
          })),
        ]}
      />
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
          description={RISK_META[level].description}
        >
          <ChoiceMenu
            label={t("riskDefault", { risk: RISK_META[level].label })}
            value={risks[level]}
            options={(["deny", "manual", "auto", "allow"] as const).map(
              (value) => ({ value, label: t(`permissions:short.${value}`) }),
            )}
            onChange={(value) => {
              const next = {
                ...risks,
                [level]: value,
              };
              if (matchPreset(next) === "full_access")
                selectPreset("full_access");
              else update({ ...profile, risks: next });
            }}
          />
        </SettingRow>
      ))}
    </>
  );
}
