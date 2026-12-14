import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { SettingsCollection } from "../../../ui/SettingsCollection";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Plus, MessagesSquare } from "lucide-react";
import {
  BASIC_SETTINGS_FIELDS,
  IDENTITY_FIELDS,
  PERSONA_FIELDS,
  createPersona,
} from "../../../config/schema";
import type { ConfigPageProps } from "../../../pages/common";
import { IconButton, SettingRow } from "../../../ui/workspace";
import { SettingSection, SettingsFields } from "../SettingsFields";
import { WorkPrompt } from "./WorkPrompt";

export function Identity({
  config,
  setConfig,
  client,
}: Pick<ConfigPageProps, "client" | "config" | "setConfig">) {
  const { t } = useTranslation(["settings", "common"]);
  const [open, show] = useState(
    new URLSearchParams(location.hash.split("?")[1])
      .get("field")
      ?.startsWith("fields:persona.") ?? false,
  );
  const [selected, setSelected] = useState(0);
  const { personas, default_persona } = config;
  const index = Math.min(selected, Math.max(0, personas.length - 1));
  const item = personas[index];
  return (
    <>
      {!open && (
        <>
          <SettingSection title={t("sections.identity")}>
            <SettingsFields
              fields={IDENTITY_FIELDS}
              value={config}
              onChange={setConfig}
            />
          </SettingSection>
          <SettingSection title={t("sections.basePersona")}>
            <SettingsFields
              fields={BASIC_SETTINGS_FIELDS.filter((f) => f.key === "persona")}
              value={config}
              onChange={setConfig}
            />
            <SettingRow
              label={t("persona.default")}
              description={t("persona.defaultHint")}
            >
              <ChoiceMenu
                label={t("persona.default")}
                value={default_persona}
                options={[
                  { value: "", label: t("sections.basePersona") },
                  ...personas
                    .filter((row) => row.enabled)
                    .map((row) => ({
                      value: row.id,
                      label: row.name + " · " + row.id,
                    })),
                ]}
                onChange={(default_persona) =>
                  setConfig({ ...config, default_persona })
                }
              />
            </SettingRow>
          </SettingSection>
          <WorkPrompt client={client} config={config} setConfig={setConfig} />
        </>
      )}
      <SettingsCollection
        title={t("persona.collection")}
        icon={MessagesSquare}
        empty={t("persona.collectionHint")}
        index={index}
        onSelect={setSelected}
        open={open}
        onOpenChange={show}
        items={personas.map((p) => ({
          id: p.id,
          name: p.name,
          status: { tone: p.enabled ? "online" : "neutral", label: p.id },
        }))}
        add={
          <IconButton
            label={t("common:collection.add")}
            onClick={() => {
              setSelected(personas.length);
              setConfig({
                ...config,
                personas: [...personas, createPersona(personas)],
              });
              show(true);
            }}
          >
            <Plus size={16} />
          </IconButton>
        }
        onRemove={() => {
          setSelected(0);
          setConfig({
            ...config,
            personas: personas.filter((_, i) => i !== index),
            default_persona: item.id === default_persona ? "" : default_persona,
          });
        }}
      >
        <div className="settings-rows">
          {item ? (
            <SettingsFields
              fields={PERSONA_FIELDS}
              value={item}
              onChange={(next) =>
                setConfig({
                  ...config,
                  personas: personas.map((row, i) =>
                    i === index ? next : row,
                  ),
                  default_persona:
                    default_persona === item.id
                      ? next.enabled
                        ? next.id
                        : ""
                      : default_persona,
                })
              }
            />
          ) : (
            <p>{t("persona.collectionHint")}</p>
          )}
        </div>
      </SettingsCollection>
    </>
  );
}
