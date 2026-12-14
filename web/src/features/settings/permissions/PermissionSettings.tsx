import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import {
  ArrowLeft,
  Bot,
  LockKeyhole,
  RotateCcw,
  ShieldCheck,
  ShieldOff,
} from "lucide-react";
import type { ConfigPageProps } from "../../../pages/common";
import type { ConfigSnapshot } from "../../../api/types";
import { usePolicyTarget, type Target } from "../../../hooks/usePolicyTarget";
import { PERMISSION_PRESETS, matchPreset } from "../../../lib/permissions";
import {
  ModeRow,
  IsolationRow,
  GuardRow,
  PresetRow,
  RiskRows,
} from "./PolicyRows";
import { POLICY_FIELDS } from "../../../config/schema";
import { useFullAccessConfirmation } from "../../../components/FullAccessConfirmation";
import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { sessionOptions } from "../../../components/SessionPicker";
import { useSessionDirectory } from "../../../hooks/useSessionDirectory";
import { SectionHeader } from "../../../ui/primitives";
import {
  SettingRow,
  IconButton,
  OpenSettingsButton,
} from "../../../ui/workspace";
import { SettingsFields, SettingSection } from "../SettingsFields";
import { ToolPermissions } from "./ToolPermissions";
import { PolicyGrants } from "./PolicyGrants";
import "./permissions.css";
const scopes = {
  session: "scopeSession",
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
export function PermissionSettings(
  props: ConfigPageProps & { saved?: ConfigSnapshot; initialSession: string },
) {
  const { t } = useTranslation(["approvals", "permissions", "shell"]);
  const [detail, setDetail] = useState(false);
  const shellOptions = useQuery({
    queryKey: ["available-shells"],
    queryFn: () => props.client.shells(),
  });
  const state = usePolicyTarget(props);
  const { directory, names } = useSessionDirectory(props.client);
  const {
    target,
    setTarget,
    profile,
    policy,
    session,
    setSession,
    fullAccess,
    applyPreset,
    knownSessions,
  } = state;
  const preset = matchPreset(profile.risks);
  const { selectPreset, warningDialog } = useFullAccessConfirmation(
    target + ":" + session,
    applyPreset,
  );
  if (detail)
    return (
      <div className="settings-stack">
        {warningDialog}
        <button className="collection-back" onClick={() => setDetail(false)}>
          <ArrowLeft size={14} />
          {t("shell:workspace.backList", {
            title: t("shell:workspace.capabilities"),
          })}
        </button>
        <SettingSection title={t("riskMatrix")}>
          <PresetRow state={state} selectPreset={selectPreset} />
          <GuardRow state={state} />
          <RiskRows state={state} selectPreset={selectPreset} />
        </SettingSection>
        {fullAccess && <p role="status">{t("fullAccessHint")}</p>}
        <ToolPermissions key={target + session} state={state} />
        <PolicyGrants state={state} client={props.client} />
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
        {target === "session" && (
          <>
            <SettingRow label={t("session")} description={names.get(session)}>
              <div className="policy-session-choice">
                <ChoiceMenu
                  value={session}
                  label={t("session")}
                  onChange={setSession}
                  options={sessionOptions({
                    ids: [...knownSessions, ...directory.keys()],
                    directory,
                    showOwner: false,
                  })}
                />
                {policy.sessions[session] && (
                  <IconButton
                    label={t("resetDefault")}
                    onClick={state.restoreSessionDefaults}
                  >
                    <RotateCcw size={15} />
                  </IconButton>
                )}
              </div>
            </SettingRow>
            <SettingRow label={t("sourceLabel")}>
              {t(`accessSource.${state.source}`)}
            </SettingRow>
          </>
        )}
        {target !== "proactive_default" && (
          <>
            <ModeRow state={state} />
            <IsolationRow state={state} />
          </>
        )}
        <GuardRow state={state} />
      </SettingSection>
      {state.sessions.error && (
        <p role="alert">
          {t("sessionsFailed", { error: state.sessions.error.message })}
        </p>
      )}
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
                title={p.hint}
                data-preset={p.value}
                onClick={() => selectPreset(p.value)}
              >
                <Icon size={18} />
                {p.shortLabel}
              </button>
            );
          })}
        </div>
      </section>
      <div className="settings-rows">
        {[
          {
            name: t("shell:workspace.toolPolicy"),
            open: () => setDetail(true),
          },
          {
            name: t("shell:capabilities.mcp"),
            open: () => {
              location.hash = "/settings/mcp";
            },
          },
          {
            name: t("shell:capabilities.skills"),
            open: () => {
              location.hash = "/settings/skills";
            },
          },
        ].map(({ name, open }) => (
          <SettingRow key={name} label={name}>
            <OpenSettingsButton name={name} onClick={open} />
          </SettingRow>
        ))}
      </div>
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
