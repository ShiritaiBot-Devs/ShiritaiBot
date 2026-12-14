import { useTranslation } from "react-i18next";
import { ConfigTransfer } from "../../components/ConfigTransfer";
import { DesktopSettings } from "../../components/DesktopSettings";
import { SessionLocaleList } from "../../components/LanguageSettings";
import { BASIC_SETTINGS_FIELDS, LANGUAGE_FIELDS } from "../../config/schema";
import { currentLocale, setUiLocale, LOCALES, LOCALE_NAMES } from "../../i18n";
import type { ConfigPageProps } from "../../pages/common";
import { EnumControl } from "../../ui/SegmentedControl";
import { OpenOnboardingButton } from "../onboarding/OnboardingProvider";
import { SettingRow } from "../../ui/workspace";
import { SettingSection, SettingsFields } from "./SettingsFields";

export function GeneralSettings({
  config,
  setConfig,
  client,
  act,
}: ConfigPageProps) {
  const { t } = useTranslation(["settings", "common", "shell", "onboarding"]);
  return (
    <div className="settings-stack">
      <SettingSection title={t("language.title")}>
        <SettingRow
          label={t("common:language.label")}
          description={t("language.uiHelp")}
        >
          <EnumControl
            label={t("common:language.switch")}
            value={currentLocale()}
            options={LOCALES.map((value) => ({
              value,
              label: LOCALE_NAMES[value],
            }))}
            onChange={setUiLocale}
          />
        </SettingRow>
        <SettingsFields
          value={config}
          fields={LANGUAGE_FIELDS}
          onChange={setConfig}
        />
      </SettingSection>
      <SessionLocaleList client={client} act={act} />
      <DesktopSettings act={act} />
      <SettingSection title={t("sections.runtime")}>
        <SettingsFields
          value={config}
          fields={BASIC_SETTINGS_FIELDS.filter((f) => f.key !== "persona")}
          onChange={setConfig}
        />
        <SettingRow label={t("onboarding:name")}>
          <OpenOnboardingButton />
        </SettingRow>
      </SettingSection>
    </div>
  );
}

export function SecuritySettings({
  client,
  act,
  dirty,
  revision,
}: Pick<ConfigPageProps, "client" | "act"> & {
  dirty: boolean;
  revision?: string;
}) {
  return (
    <div className="settings-stack">
      <ConfigTransfer
        client={client}
        act={act}
        dirty={dirty}
        revision={revision}
      />
    </div>
  );
}
