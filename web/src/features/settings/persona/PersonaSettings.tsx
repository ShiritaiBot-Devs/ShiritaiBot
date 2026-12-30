import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ConfigPageProps } from "../../../pages/common";
import { useWorkspaceDraft } from "../../../providers/ConfigDraftProvider";
import {
  EMOTION_FIELDS,
  GROUP_CONTEXT_FIELDS,
  HEARTFLOW_FIELDS,
  HEARTFLOW_ADVANCED_FIELDS,
  INTERJECT_LIMIT_FIELD,
  PROACTIVE_FIELDS,
  SIMPLE_INTERJECT_FIELDS,
} from "../../../config/schema";
import { SegmentedControl } from "../../../ui/SegmentedControl";
import { SettingSection, SettingsFields } from "../SettingsFields";
import { Identity } from "./Identity";
import { Conversation } from "./Conversation";

const tabs = ["identity", "context", "groups", "proactive"] as const;
export function PersonaSettings(props: ConfigPageProps) {
  const { config, setConfig } = props;
  const { saved } = useWorkspaceDraft();
  const { t } = useTranslation("settings");
  const [tab, setTab] = useState<(typeof tabs)[number]>(
    () =>
      tabs.find(
        (tab) =>
          tab === new URLSearchParams(location.hash.split("?")[1]).get("view"),
      ) ?? "identity",
  );
  const group = config.group_context;
  const updateGroup = (group_context: typeof group) =>
    setConfig({ ...config, group_context });
  const updateHeartflow = (heartflow: typeof group.heartflow) =>
    updateGroup({ ...group, heartflow });
  const updateProactive = (proactive: typeof config.proactive) => {
    const previous = saved?.settings.proactive;
    if (!proactive.quiet_enabled && previous) {
      // A cleared or partially entered time can't be corrected once the field is disabled.
      for (const key of ["quiet_start", "quiet_end"] as const) {
        if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(proactive[key])) {
          proactive = { ...proactive, [key]: previous[key] };
        }
      }
    }
    setConfig({ ...config, proactive });
  };
  return (
    <div className="settings-stack">
      <SegmentedControl
        label={t("tabs.persona")}
        value={tab}
        options={tabs.map((value) => ({
          value,
          label: t(`personaTabs.${value}`),
        }))}
        onChange={setTab}
      />
      {tab === "identity" && <Identity {...props} />}
      {tab === "context" && <Conversation {...props} />}
      {tab === "groups" && (
        <SettingSection title={t("sections.groupContext")}>
          <SettingsFields
            value={group}
            fields={[
              ...GROUP_CONTEXT_FIELDS,
              ...(group.interject_mode === "simple"
                ? SIMPLE_INTERJECT_FIELDS
                : []),
              ...(group.interject_mode === "off"
                ? []
                : [INTERJECT_LIMIT_FIELD]),
            ]}
            onChange={updateGroup}
          />
          {group.interject_mode === "heartflow" && (
            <>
              <SettingsFields
                value={group.heartflow}
                fields={HEARTFLOW_FIELDS}
                onChange={updateHeartflow}
              />
              <details className="ui-details">
                <summary>{t("sections.heartflowAdvanced")}</summary>
                <SettingsFields
                  value={group.heartflow}
                  fields={HEARTFLOW_ADVANCED_FIELDS}
                  onChange={updateHeartflow}
                />
              </details>
            </>
          )}
        </SettingSection>
      )}
      {tab === "proactive" && (
        <>
          <SettingSection title={t("sections.emotion")}>
            <SettingsFields
              fields={EMOTION_FIELDS}
              value={config.emotion}
              onChange={(emotion) => setConfig({ ...config, emotion })}
            />
          </SettingSection>
          <SettingSection title={t("sections.proactive")}>
            <SettingsFields
              fields={PROACTIVE_FIELDS}
              value={config.proactive}
              onChange={updateProactive}
            />
          </SettingSection>
        </>
      )}
    </div>
  );
}
