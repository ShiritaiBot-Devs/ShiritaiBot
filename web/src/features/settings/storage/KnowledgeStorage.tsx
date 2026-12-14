import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { SettingsCollection } from "../../../ui/SettingsCollection";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Database, Plus, Trash2 } from "lucide-react";
import type { SessionConfigPageProps } from "../../../pages/common";
import { ActionDialog, IconButton, SettingRow } from "../../../ui/workspace";
import { SettingSection, SettingsFields } from "../SettingsFields";
import { SessionPicker } from "../../../components/SessionPicker";
import { useSessionDirectory } from "../../../hooks/useSessionDirectory";
import { KNOWLEDGE_FIELDS } from "../../../config/schema";
import { isMainSession, sessionTitle } from "../../../lib/sessions";

export function KnowledgeStorage({
  client,
  config,
  setConfig,
  currentSession,
  draftSessions,
}: SessionConfigPageProps) {
  const { t } = useTranslation(["knowledge", "common"]);
  const { names: sessionNames } = useSessionDirectory(client);
  const [id, setId] = useState(""),
    [name, setName] = useState(""),
    [open, setOpen] = useState(false);
  const [session, setSession] = useState(() =>
    isMainSession(currentSession) ? currentSession : "web:owner",
  );
  const knowledge = config.knowledge,
    libraries = knowledge.libraries ?? {},
    bindings = knowledge.sessions ?? {};
  const validId =
    /^[a-z][a-z0-9_-]{0,63}$/.test(id) &&
    id !== "default" &&
    id !== "disabled" &&
    !Object.hasOwn(libraries, id);
  const update = (next: Partial<typeof knowledge>) =>
    setConfig({ ...config, knowledge: { ...knowledge, ...next } });
  const names: Record<string, string> = {
    ...Object.fromEntries(
      Object.entries(libraries).map(([key, row]) => [key, row.name]),
    ),
    disabled: t("libraries.disable"),
    default: t("defaultLibrary"),
  };
  const bound = bindings[session] ?? "";
  const [view, setView] = useState<"list" | "profile" | "binding">("list");
  const [selected, select] = useState(0);
  const rows = Object.entries(libraries);
  const sessionIds = Array.from(new Set([...Object.keys(bindings), session]));
  return (
    <div className="settings-stack">
      {view === "list" && (
        <SettingSection title={t("settings.title")}>
          <SettingsFields
            fields={KNOWLEDGE_FIELDS}
            value={knowledge}
            onChange={(next) => setConfig({ ...config, knowledge: next })}
          />
        </SettingSection>
      )}
      {view !== "binding" && (
        <SettingsCollection
          title={t("libraries.settings")}
          icon={Database}
          index={selected}
          onSelect={select}
          open={view === "profile"}
          onOpenChange={(open) => setView(open ? "profile" : "list")}
          empty={t("common:empty")}
          items={rows.map(([id, row]) => ({
            id,
            name: row.name,
            status: { tone: "neutral", label: id },
          }))}
          add={
            <ActionDialog
              open={open}
              onOpenChange={setOpen}
              title={t("libraries.add")}
              closeLabel={t("common:close")}
              trigger={
                <button
                  className="work-icon"
                  title={t("libraries.add")}
                  aria-label={t("libraries.add")}
                >
                  <Plus size={16} />
                </button>
              }
            >
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!validId || !name.trim()) return;
                  update({
                    libraries: { ...libraries, [id]: { name: name.trim() } },
                  });
                  setId("");
                  setName("");
                  setOpen(false);
                }}
              >
                <label>
                  {t("libraries.idLabel")}
                  <input
                    value={id}
                    maxLength={64}
                    required
                    onChange={(e) => setId(e.target.value)}
                    placeholder={t("libraries.idPlaceholder")}
                  />
                </label>
                {id && !validId && <small>{t("libraries.idHint")}</small>}
                <label>
                  {t("libraries.nameLabel")}
                  <input
                    value={name}
                    maxLength={80}
                    required
                    onChange={(e) => setName(e.target.value)}
                  />
                </label>
                <button className="primary" disabled={!validId || !name.trim()}>
                  {t("libraries.add")}
                </button>
              </form>
            </ActionDialog>
          }
        >
          <div className="settings-rows">
            {rows.slice(selected, selected + 1).map(([key, row]) => (
              <SettingRow
                key={key}
                label={key}
                description={t("libraries.removeHint")}
              >
                <div className="profile-toolbar">
                  <input
                    value={row.name}
                    aria-label={t("libraries.displayNameOf", { key })}
                    maxLength={80}
                    onChange={(e) =>
                      update({
                        libraries: {
                          ...libraries,
                          [key]: { ...row, name: e.target.value },
                        },
                      })
                    }
                  />
                  <IconButton
                    className="work-danger"
                    label={t("libraries.remove")}
                    disabled={Object.values(bindings).includes(key)}
                    onClick={() => {
                      const next = { ...libraries };
                      delete next[key];
                      setView("list");
                      update({ libraries: next });
                    }}
                  >
                    <Trash2 size={16} />
                  </IconButton>
                </div>
              </SettingRow>
            ))}
          </div>
        </SettingsCollection>
      )}
      {view !== "profile" && (
        <SettingsCollection
          title={t("bindings.title")}
          index={sessionIds.indexOf(session)}
          onSelect={(i) => setSession(sessionIds[i])}
          open={view === "binding"}
          onOpenChange={(open) => setView(open ? "binding" : "list")}
          empty={t("common:empty")}
          icon={Database}
          items={sessionIds.map((key) => ({
            id: key,
            name: sessionNames.get(key) ?? sessionTitle(key),
            subtitle:
              names[bindings[key]] ?? bindings[key] ?? t("bindings.default"),
            status: { tone: "neutral", label: key },
          }))}
        >
          <div className="settings-rows">
            <SessionPicker
              client={client}
              config={config}
              suggestions={[
                currentSession,
                ...draftSessions,
                ...Object.keys(bindings),
              ]}
              session={session}
              onChange={setSession}
            />
            <SettingRow
              label={t("bindings.library")}
              description={t("bindings.hint")}
            >
              <ChoiceMenu
                label={t("bindings.library")}
                value={bound}
                disabled={!isMainSession(session)}
                options={[
                  { value: "", label: t("bindings.default") },
                  ...(bound && !Object.hasOwn(names, bound)
                    ? [{ value: bound, label: bound, disabled: true }]
                    : []),
                  ...Object.entries(names).map(([value, label]) => ({
                    value,
                    label,
                  })),
                ]}
                onChange={(value) => {
                  const sessions = { ...bindings };
                  if (value) sessions[session] = value;
                  else delete sessions[session];
                  update({ sessions });
                }}
              />
            </SettingRow>
          </div>
        </SettingsCollection>
      )}
    </div>
  );
}
