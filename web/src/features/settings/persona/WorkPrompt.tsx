import { useQuery } from "@tanstack/react-query";
import { Pencil, RotateCcw } from "lucide-react";
import { useRef } from "react";
import { useTranslation } from "react-i18next";
import { WORK_PROMPT_FIELD } from "../../../config/schema";
import type { ConfigPageProps } from "../../../pages/common";
import { SettingSection } from "../SettingsFields";

export function WorkPrompt({
  client,
  config,
  setConfig,
}: Pick<ConfigPageProps, "client" | "config" | "setConfig">) {
  const { t, i18n } = useTranslation(["settings", "fields"]);
  const input = useRef<HTMLTextAreaElement>(null);
  const defaults = useQuery({
    queryKey: ["config-defaults", i18n.language],
    queryFn: () => client.configDefaults(),
  });
  const value = config.work_prompt ?? "";
  const builtin = !value.trim();
  const template = defaults.data?.default_work_prompt;
  const label = t(WORK_PROMPT_FIELD.label);
  const update = (text: string) =>
    setConfig({ ...config, [WORK_PROMPT_FIELD.key]: text });
  return (
    <SettingSection
      title={label}
      help={t(WORK_PROMPT_FIELD.help)}
      actions={
        builtin ? (
          <button
            className="ui-quiet"
            type="button"
            disabled={!template}
            onClick={() => {
              if (template) update(template);
              input.current?.focus();
            }}
          >
            <Pencil size={15} /> {t("workPrompt.editDefault")}
          </button>
        ) : (
          <button className="ui-quiet" type="button" onClick={() => update("")}>
            <RotateCcw size={15} /> {t("workPrompt.restore")}
          </button>
        )
      }
    >
      <div className="grid gap-2 pt-4">
        {builtin && <small>{t("workPrompt.builtin")}</small>}
        <textarea
          aria-label={label}
          ref={input}
          rows={9}
          maxLength={16000}
          placeholder={template}
          value={value}
          onChange={(event) => update(event.target.value)}
        />
        {defaults.isError && <p role="alert">{t("workPrompt.loadFailed")}</p>}
      </div>
    </SettingSection>
  );
}
