import { ChoiceMenu } from "../ui/ChoiceMenu";
import {
  SettingsFields,
  SettingSection,
} from "../features/settings/SettingsFields";
import {
  OpenSettingsButton,
  SettingRow,
  Switch,
  useModernWorkspace,
} from "../ui/workspace";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, Folder } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { Action } from "../pages/common";
import { desktop, type DesktopPreferences } from "./DesktopTitleBar";

export function DesktopSettings({ act }: { act: Action }) {
  const { t } = useTranslation(["settings", "shell"]);
  const modern = useModernWorkspace();
  const cache = useQueryClient();
  const key = ["desktop-preferences"];
  const query = useQuery({
    queryKey: key,
    queryFn: () => desktop!.preferences(),
    enabled: Boolean(desktop),
  });
  const preferences = query.data;
  if (!desktop || !preferences) return null;
  const mac = desktop.platform === "darwin";

  function save<
    K extends
      | "closeBehavior"
      | "notifications"
      | "launchAtLogin"
      | "petEnabled"
      | "petShortcut",
  >(keyName: K, value: DesktopPreferences[K]) {
    void act(async () => {
      cache.setQueryData(key, await desktop!.savePreference(keyName, value));
    }, "");
  }
  if (modern)
    return (
      <SettingSection title={t("desktop.title")}>
        <SettingsFields
          value={preferences}
          fields={[
            {
              key: "closeBehavior",
              label: t("desktop.closeBehavior"),
              kind: "select",
              options: ["ask", "quit", "tray"],
              optionLabels: {
                ask: t("desktop.ask"),
                quit: t("desktop.quit"),
                tray: t("desktop.tray"),
              },
            },
          ]}
          onChange={(next) => save("closeBehavior", next.closeBehavior)}
        />
        <SettingRow label={t("desktop.notifications")}>
          <Switch
            label={t("desktop.notifications")}
            value={preferences.notifications}
            onChange={(v) => save("notifications", v)}
          />
        </SettingRow>
        <SettingRow label={t("desktop.pet")} description={t("desktop.petHint")}>
          <Switch
            label={t("desktop.pet")}
            value={preferences.petEnabled}
            onChange={(v) => save("petEnabled", v)}
          />
        </SettingRow>
        {preferences.petEnabled && (
          <SettingRow
            label={t("desktop.petShortcut")}
            error={
              preferences.petShortcut && !preferences.petShortcutActive
                ? t("desktop.petShortcutUnavailable")
                : undefined
            }
          >
            <ChoiceMenu
              label={t("desktop.petShortcut")}
              value={preferences.petShortcut}
              onChange={(value) => save("petShortcut", value)}
              options={[
                { value: "", label: t("desktop.petShortcutOff") },
                ...[
                  "CommandOrControl+Shift+Space",
                  "CommandOrControl+Shift+J",
                  "Alt+Shift+Space",
                ].map((value) => ({
                  value,
                  label: value
                    .replace("CommandOrControl", mac ? "Cmd" : "Ctrl")
                    .replace("Alt", mac ? "Option" : "Alt"),
                })),
              ]}
            />
          </SettingRow>
        )}
        {typeof preferences.launchAtLogin === "boolean" && (
          <SettingRow label={t("desktop.launchAtLogin")}>
            <Switch
              label={t("desktop.launchAtLogin")}
              value={preferences.launchAtLogin}
              onChange={(v) => save("launchAtLogin", v)}
            />
          </SettingRow>
        )}
        {desktop.platform === "win32" && (
          <SettingRow label={t("desktop.windowsNotifications")}>
            <OpenSettingsButton
              name={t("desktop.windowsNotifications")}
              onClick={() => desktop?.action("notification-settings")}
            />
          </SettingRow>
        )}
        <SettingRow
          label={t("desktop.dataDirectory")}
          help={preferences.dataDirectory}
        >
          <button
            onClick={() =>
              void act(async () => {
                const selected = await desktop?.selectDataFolder(
                  preferences.dataDirectory,
                );
                if (selected) cache.setQueryData(key, selected);
              }, "")
            }
          >
            <Folder size={14} />
            {t("desktop.chooseFolder")}
          </button>
        </SettingRow>
        {preferences.activeDirectory !== preferences.dataDirectory && (
          <SettingRow label={t("desktop.restartHint")}>
            <button onClick={() => desktop?.action("relaunch")}>
              {t("desktop.relaunch")}
            </button>
          </SettingRow>
        )}
      </SettingSection>
    );
  return (
    <section className="settings-group">
      <h2>{t("desktop.title")}</h2>
      <div className="field-grid">
        <label>
          <span>{t("desktop.closeBehavior")}</span>
          <ChoiceMenu
            label={t("desktop.closeBehavior")}
            value={preferences.closeBehavior}
            onChange={(value) => save("closeBehavior", value)}
            options={[
              { value: "ask", label: t("desktop.ask") },
              { value: "quit", label: t("desktop.quit") },
              { value: "tray", label: t("desktop.tray") },
            ]}
          />
        </label>
        <div className="desktop-notification-setting">
          <label className="field field-toggle desktop-notification-toggle">
            <span className="field-name">{t("desktop.notifications")}</span>
            <input
              type="checkbox"
              checked={preferences.notifications}
              onChange={(event) => save("notifications", event.target.checked)}
            />
          </label>
          {desktop.platform === "win32" && (
            <button
              type="button"
              onClick={() => desktop?.action("notification-settings")}
            >
              <Bell size={15} />
              {t("desktop.windowsNotifications")}
            </button>
          )}
        </div>
        <div className="desktop-data-setting">
          <strong>{t("desktop.dataDirectory")}</strong>
          <code className="workspace-path">{preferences.dataDirectory}</code>
          <div className="inline">
            <button
              type="button"
              onClick={() =>
                void act(async () => {
                  const selected = await desktop?.selectDataFolder(
                    preferences.dataDirectory,
                  );
                  if (selected) cache.setQueryData(key, selected);
                }, "")
              }
            >
              <Folder size={15} />
              {t("desktop.chooseFolder")}
            </button>
            {preferences.dataDirectory !== preferences.activeDirectory && (
              <button type="button" onClick={() => desktop?.action("relaunch")}>
                {t("desktop.relaunch")}
              </button>
            )}
          </div>
          {preferences.dataDirectory !== preferences.activeDirectory && (
            <small className="muted">{t("desktop.restartHint")}</small>
          )}
        </div>
      </div>
    </section>
  );
}
