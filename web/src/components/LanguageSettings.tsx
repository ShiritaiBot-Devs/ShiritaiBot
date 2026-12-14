import { ChoiceMenu } from "../ui/ChoiceMenu";
import { IconButton, SettingRow, useModernWorkspace } from "../ui/workspace";
import { SettingSection } from "../features/settings/SettingsFields";
import { RotateCcw } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { LOCALES, LOCALE_NAMES, currentLocale, setUiLocale } from "../i18n";

import { sessionTitle } from "../lib/sessions";
import type { Action } from "../pages/common";
import { QueryErrorNotice } from "./QueryErrorNotice";

/** Per-browser interface language; separate from the bot language in config. */
export function UiLanguageSelect({ compact = false }: { compact?: boolean }) {
  const { t, i18n } = useTranslation(["common", "settings"]);
  const select = (
    <ChoiceMenu
      label={t("language.switch")}
      title={compact ? t("language.label") : undefined}
      className={compact ? "console-language" : undefined}
      value={currentLocale()}
      onChange={setUiLocale}
      key={i18n.language}
      options={LOCALES.map((value) => ({
        value,
        label: LOCALE_NAMES[value],
        lang: value,
      }))}
    />
  );
  if (compact) return select;
  return (
    <div className="field">
      <span className="field-name">{t("language.label")}</span>
      <small className="field-help">{t("settings:language.uiHelp")}</small>
      {select}
    </div>
  );
}

/** Sessions that chose their own language with /lang, each clearable. */
export function SessionLocaleList({
  client,
  act,
}: {
  client: ApiClient;
  act: Action;
}) {
  const { t } = useTranslation("settings");
  const query = useQuery({
    queryKey: ["session-locales"],
    queryFn: () => client.sessionLocales(),
  });
  const modern = useModernWorkspace();
  const rows = query.data ?? [];
  if (modern)
    return (
      <SettingSection
        title={t("language.overridesTitle")}
        help={t("language.overridesHelp")}
      >
        {query.error ? (
          <p role="alert">{t("language.loadFailed")}</p>
        ) : rows.length ? (
          rows.map((row) => (
            <SettingRow
              key={row.session}
              label={sessionTitle(row.session)}
              help={row.session}
            >
              <span>{LOCALE_NAMES[row.locale]}</span>
              <IconButton
                label={t("language.useDefault")}
                onClick={() =>
                  void act(
                    () => client.clearSessionLocale(row.session),
                    t("language.cleared", {
                      session: sessionTitle(row.session),
                    }),
                  )
                }
              >
                <RotateCcw size={14} />
              </IconButton>
            </SettingRow>
          ))
        ) : (
          <p className="token-note">{t("language.overridesEmpty")}</p>
        )}
      </SettingSection>
    );
  return (
    <div className="field full">
      <span className="field-name">{t("language.overridesTitle")}</span>
      <small className="field-help">{t("language.overridesHelp")}</small>
      {query.error ? (
        <>
          <QueryErrorNotice message={t("language.loadFailed")} />
          <p className="muted">{t("language.loadFailed")}</p>
        </>
      ) : rows.length === 0 ? (
        <p className="muted">{t("language.overridesEmpty")}</p>
      ) : (
        <div className="table-scroll">
          <table className="usage-table">
            <thead>
              <tr>
                <th scope="col">{t("language.session")}</th>
                <th scope="col">{t("language.locale")}</th>
                <th scope="col">
                  <span className="sr-only">{t("language.useDefault")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.session}>
                  <td title={row.session}>{sessionTitle(row.session)}</td>
                  <td lang={row.locale}>{LOCALE_NAMES[row.locale]}</td>
                  <td>
                    <button
                      type="button"
                      onClick={() =>
                        void act(
                          () => client.clearSessionLocale(row.session),
                          t("language.cleared", {
                            session: sessionTitle(row.session),
                          }),
                        )
                      }
                    >
                      {t("language.useDefault")}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
