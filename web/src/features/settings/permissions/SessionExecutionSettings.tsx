import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import {
  ArrowLeft,
  Bot,
  LockKeyhole,
  ShieldCheck,
  ShieldOff,
} from "lucide-react";
import type { ConfigPageProps } from "../../../pages/common";
import type { ConfigSnapshot } from "../../../api/types";
import { usePolicyTarget, type Target } from "../../../hooks/usePolicyTarget";
import { PERMISSION_PRESETS } from "../../../lib/permissions";
import { ModeRow, IsolationRow, PresetRow, RiskRows } from "./PolicyRows";
import { POLICY_FIELDS } from "../../../config/schema";
import { useFullAccessConfirmation } from "../../../components/FullAccessConfirmation";
import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { SectionHeader } from "../../../ui/primitives";
import { SettingRow, OpenSettingsButton } from "../../../ui/workspace";
import { SettingsFields, SettingSection } from "../SettingsFields";
import { ToolPermissions } from "./ToolPermissions";
import { PolicyGrants } from "./PolicyGrants";
import "./permissions.css";
const scopes = {
  owner_default: "scopeOwner",
  private_default: "scopePrivate",
  group_default: "scopeGroup",
  proactive_default: "scopeProactive",
} as const;
const presetIcons = {
  strict: LockKeyhole,
  balanced: ShieldCheck,
  autonomous: Bot,
  full_access: ShieldOff,
};
export function SessionExecutionSettings(
  props: ConfigPageProps & { saved?: ConfigSnapshot },
) {
  const { t } = useTranslation(["approvals", "permissions", "shell"]);
  const [detail, setDetail] = useState(false);
  const shellOptions = useQuery({
    queryKey: ["available-shells"],
    queryFn: () => props.client.shells(),
  });
  const state = usePolicyTarget(props);
  const { target, setTarget, profile, policy, fullAccess, applyPreset } = state;
  const { editing, setEditing, resetTemplate } = state;
  const configured = policy.execution_presets;
  const { preset } = state;
  const { selectPreset, warningDialog } = useFullAccessConfirmation(
    target,
    applyPreset,
  );
  if (detail || editing)
    return (
      <div className="settings-stack">
        {warningDialog}
        <button
          className="collection-back"
          onClick={() => {
            setDetail(false);
            setEditing(undefined);
          }}
        >
          <ArrowLeft size={14} />
          {t("shell:workspace.backList", {
            title: t("shell:workspace.capabilities"),
          })}
        </button>
        <SettingSection
          title={
            editing
              ? t(`permissions:preset.${editing}.shortLabel`)
              : t(scopes[target])
          }
          actions={
            editing && configured?.[editing] ? (
              <button
                type="button"
                className="ui-quiet"
                onClick={resetTemplate}
              >
                {t("resetDefault")}
              </button>
            ) : undefined
          }
        >
          {editing ? (
            <p className="muted">{t("preset.editHint")}</p>
          ) : (
            <PresetRow state={state} selectPreset={selectPreset} />
          )}
          <RiskRows state={state} selectPreset={selectPreset} />
        </SettingSection>
        {fullAccess && <p role="status">{t("fullAccessHint")}</p>}
        <ToolPermissions key={target} state={state} />
        <PolicyGrants state={state} />
      </div>
    );
  return (
    <div className="settings-stack">
      {warningDialog}
      <SettingSection title={t("availability.title")}>
        <SettingRow
          label={t("scope")}
          description={t(
            target === "proactive_default"
              ? "proactiveHint"
              : "availability.hint",
          )}
        >
          <ChoiceMenu
            label={t("scope")}
            value={target}
            options={Object.entries(scopes).map(([value, key]) => ({
              value,
              label: t(key),
            }))}
            onChange={(value) => setTarget(value as Target)}
          />
        </SettingRow>
        {target !== "proactive_default" && (
          <>
            <ModeRow state={state} />
            <IsolationRow state={state} />
          </>
        )}
      </SettingSection>
      <section className="settings-group">
        <SectionHeader title={t("preset.label")} />
        <div className="setting-options policy-presets">
          {PERMISSION_PRESETS.map((p) => {
            const Icon = presetIcons[p.value];
            return (
              <button
                type="button"
                key={p.value}
                aria-pressed={preset === p.value}
                title={
                  p.value !== "full_access" && configured?.[p.value]
                    ? t("preset.changed")
                    : p.hint
                }
                data-preset={p.value}
                disabled={state.restricted && p.value === "full_access"}
                onClick={() => selectPreset(p.value)}
              >
                <Icon size={18} />
                {p.shortLabel}
              </button>
            );
          })}
        </div>
        <p className="setting-description">
          {preset === "custom"
            ? t("preset.custom")
            : preset !== "full_access" && configured?.[preset]
              ? t("preset.changed")
              : PERMISSION_PRESETS.find((p) => p.value === preset)?.hint}
        </p>
        <SettingRow
          label={t("shell:workspace.toolPolicy")}
          description={t(scopes[target])}
        >
          <OpenSettingsButton
            name={t("shell:workspace.toolPolicy")}
            onClick={() => setDetail(true)}
          />
        </SettingRow>
      </section>
      <SettingSection title={t("preset.configure")} help={t("preset.editHint")}>
        {PERMISSION_PRESETS.map(({ value, shortLabel, hint }) => {
          if (value === "full_access") return null;
          return (
            <SettingRow
              key={value}
              label={shortLabel}
              description={configured?.[value] ? t("preset.changed") : hint}
            >
              <OpenSettingsButton
                name={shortLabel}
                onClick={() => setEditing(value)}
              />
            </SettingRow>
          );
        })}
      </SettingSection>
      <SettingSection
        title={t("approvalSettings")}
        help={t("approvalSettingsHint")}
      >
        <ShellCommandSetting
          value={props.config.policy.shell_command}
          options={shellOptions.data ?? []}
          onChange={(shell_command) =>
            props.setConfig({
              ...props.config,
              policy: { ...props.config.policy, shell_command },
            })
          }
        />
        <SettingsFields
          value={policy}
          fields={POLICY_FIELDS.filter(
            (field) => field.key !== "shell_command",
          )}
          onChange={(next) =>
            props.setConfig({ ...props.config, policy: next })
          }
        />
      </SettingSection>
    </div>
  );
}

type ShellOption = {
  name: string;
  path: string;
  prefix_args: string[];
  command_arg: string;
};

function ShellCommandSetting({
  value,
  options,
  onChange,
}: {
  value: string[];
  options: ShellOption[];
  onChange: (value: string[]) => void;
}) {
  const { t } = useTranslation("fields");
  const executable = value[0] ?? "";
  const executableName = executable.split(/[\\/]/).pop()?.toLowerCase();
  const selected = options.find(
    (option) =>
      option.path.toLowerCase() === executable.toLowerCase() ||
      option.path.split(/[\\/]/).pop()?.toLowerCase() === executableName,
  );
  const fallback: ShellOption = {
    name: executable.split(/[\\/]/).pop() || executable,
    path: executable,
    prefix_args: [],
    command_arg: "",
  };
  const current = selected ?? fallback;
  const choices = selected || !executable ? options : [fallback, ...options];

  return (
    <SettingRow
      label={t("policy.shell_command.label")}
      help={t("policy.shell_command.help")}
    >
      <ChoiceMenu
        label={t("policy.shell_command.label")}
        value={current.path}
        disabled={!choices.length}
        options={
          choices.length
            ? choices.map((option) => ({
                value: option.path,
                label: option.name,
                title: option.path,
              }))
            : [{ value: "", label: t("policy.shell_command.unavailable") }]
        }
        onChange={(path) => {
          const next = options.find((option) => option.path === path);
          if (next)
            onChange([next.path, ...next.prefix_args, next.command_arg]);
        }}
      />
    </SettingRow>
  );
}
