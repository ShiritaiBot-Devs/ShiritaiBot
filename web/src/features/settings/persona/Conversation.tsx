import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { useTranslation } from "react-i18next";
import type { ConfigPageProps } from "../../../pages/common";
import {
  CONTEXT_FIELDS,
  MESSAGE_MERGE_FIELDS,
  OUTBOUND_MESSAGE_FIELDS,
} from "../../../config/schema";
import { SettingRow } from "../../../ui/workspace";
import { SettingSection, SettingsFields } from "../SettingsFields";
import { modelOptions } from "../../../components/ModelOptions";
import { HelpMenuSections } from "../../../components/HelpMenuSections";

export function Conversation({ config, setConfig, client }: ConfigPageProps) {
  const { t } = useTranslation("settings");
  const activeProviders = new Set(
    config.providers.filter((p) => p.enabled).map((p) => p.id),
  );
  return (
    <>
      <SettingSection title={t("sections.messageMerge")}>
        <SettingsFields
          value={config.policy}
          fields={MESSAGE_MERGE_FIELDS}
          onChange={(policy) => setConfig({ ...config, policy })}
        />
      </SettingSection>
      <SettingSection title={t("sections.outbound")}>
        <SettingsFields
          value={config}
          fields={OUTBOUND_MESSAGE_FIELDS}
          onChange={setConfig}
        />
      </SettingSection>
      <HelpMenuSections
        client={client}
        value={config.help_menu_sections}
        onChange={(help_menu_sections) =>
          setConfig({ ...config, help_menu_sections })
        }
      />
      <SettingSection title={t("sections.context")}>
        <SettingsFields
          value={config.context}
          fields={[
            {
              key: "strategy",
              kind: "select",
              label: "settings:context.strategy",
              options: ["discard", "compress"],
              optionLabels: {
                discard: "settings:context.discard",
                compress: "settings:context.compress",
              },
            },
          ]}
          onChange={(context) => setConfig({ ...config, context })}
        />
        <SettingRow label={t("context.model")}>
          <ChoiceMenu
            label={t("context.model")}
            value={config.context.compression_model}
            options={[
              { value: "", label: t("context.useLight") },
              ...modelOptions(
                config.models.filter(
                  (m) => m.enabled && activeProviders.has(m.provider),
                ),
              ),
            ]}
            onChange={(compression_model) =>
              setConfig({
                ...config,
                context: { ...config.context, compression_model },
              })
            }
          />
        </SettingRow>
        <SettingsFields
          value={config.context}
          fields={CONTEXT_FIELDS}
          onChange={(context) => setConfig({ ...config, context })}
        />
        <SettingsFields
          value={config.policy}
          fields={[
            {
              key: "max_context_tokens",
              kind: "number",
              label: "settings:context.maxTokens",
              min: 2000,
              max: 1000000,
            },
          ]}
          onChange={(policy) => setConfig({ ...config, policy })}
        />
      </SettingSection>
    </>
  );
}
