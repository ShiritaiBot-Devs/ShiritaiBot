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
import type {
  ConfigSnapshot,
  SessionPolicy,
  ToolPermission,
} from "../../../api/types";
import { usePolicyTarget, type Target } from "../../../hooks/usePolicyTarget";
import {
  PERMISSION_PRESETS,
  RISK_META,
  RISK_ORDER,
  guardDestructive,
  matchPreset,
  normalizeRisks,
} from "../../../lib/permissions";
import { POLICY_FIELDS } from "../../../config/schema";
import { useFullAccessConfirmation } from "../../../components/FullAccessConfirmation";
import { SessionOptions } from "../../../components/SessionPicker";
import {
  SettingRow,
  IconButton,
  OpenSettingsButton,
  Switch,
} from "../../../ui/workspace";
import { SegmentedControl } from "../../../ui/SegmentedControl";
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
  const {
    target,
    setTarget,
    profile,
    policy,
    session,
    setSession,
    mode,
    forcedChat,
    fullAccess,
    update,
    applyPreset,
    knownSessions,
  } = state;
  const risks = normalizeRisks(profile.risks),
    preset = matchPreset(risks);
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
          help={t(
            target === "proactive_default"
              ? "proactiveHint"
              : "availability.hint",
          )}
        >
          <select
            aria-label={t("scope")}
            value={target}
            onChange={(e) => setTarget(e.target.value as Target)}
          >
            {Object.entries(scopes).map(([v, k]) => (
              <option key={v} value={v}>
                {t(k)}
              </option>
            ))}
          </select>
        </SettingRow>
        {target === "session" && (
          <SettingRow label={t("session")}>
            <div className="flex min-w-0 items-center gap-1">
              <select
                className="min-w-0 flex-1"
                value={session}
                aria-label={t("session")}
                onChange={(e) => setSession(e.target.value)}
              >
                <SessionOptions ids={knownSessions} />
              </select>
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
        )}
        {target !== "proactive_default" && (
          <>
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
                onChange={(v) =>
                  update({ ...profile, mode: v } as SessionPolicy)
                }
                options={[
                  { value: "chat", label: "Chat" },
                  { value: "agent", label: "Agent" },
                ]}
              />
            </SettingRow>
            <SettingRow label={t("sandbox.label")} help={t("sandbox.help")}>
              <Switch
                label={t("sandbox.label")}
                disabled={fullAccess}
                value={
                  !fullAccess &&
                  !!(profile as SessionPolicy).shell_workspace_isolation
                }
                onChange={(v) =>
                  update({
                    ...profile,
                    shell_workspace_isolation: v,
                  } as SessionPolicy)
                }
              />
            </SettingRow>
          </>
        )}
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
      </SettingSection>
      {state.sessions.error && (
        <p role="alert">
          {t("sessionsFailed", { error: state.sessions.error.message })}
        </p>
      )}
      <section className="settings-group">
        <h2>{t("preset.label")}</h2>
        <div className="setting-options">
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
      <select
        aria-label={t("policy.shell_command.label")}
        value={current.path}
        onChange={(event) => {
          const next = options.find(
            (option) => option.path === event.target.value,
          );
          if (next)
            onChange([next.path, ...next.prefix_args, next.command_arg]);
        }}
      >
        {choices.map((option) => (
          <option key={option.path} value={option.path}>
            {option.name}
          </option>
        ))}
        {!choices.length && (
          <option value="">{t("policy.shell_command.unavailable")}</option>
        )}
      </select>
    </SettingRow>
  );
}
