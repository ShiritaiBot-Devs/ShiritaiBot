import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ConfigPageProps } from "../../pages/common";
import { SegmentedControl } from "../../ui/SegmentedControl";
import { SettingSection, SettingsFields } from "./SettingsFields";
import { limitSections, limitTabs } from "./limitFields";

export function LimitSettings({ config, setConfig }: ConfigPageProps) {
  const { t } = useTranslation(["settings", "shell"]);
  const [tab, setTab] = useState(() => {
    const view = new URLSearchParams(location.hash.split("?")[1]).get("view");
    return limitTabs.find((value) => value === view) ?? "tasks";
  });
  return (
    <div className="settings-stack">
      <SegmentedControl
        label={t("shell:workspace.limits")}
        value={tab}
        options={limitTabs.map((value) => ({
          value,
          label: t(`limits.${value}`),
        }))}
        onChange={setTab}
      />
      {Object.entries(limitSections[tab]).map(([section, fields]) => (
        <SettingSection key={section} title={t(`limits.${section}` as never)}>
          {tab === "watch" ? (
            <SettingsFields
              value={config.watch}
              fields={fields}
              onChange={(watch) => setConfig({ ...config, watch })}
            />
          ) : (
            <SettingsFields
              value={config.limits}
              fields={fields}
              onChange={(limits) => setConfig({ ...config, limits })}
            />
          )}
          {["routines", "group", "memory"].includes(section) && (
            <p className="muted">{t("limits.retention")}</p>
          )}
        </SettingSection>
      ))}
    </div>
  );
}
