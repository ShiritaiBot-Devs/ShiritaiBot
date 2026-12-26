import { LibraryCreateDialog } from "../../library/LibraryCreateDialog";
import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { SettingsCollection } from "../../../ui/SettingsCollection";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Database, Trash2 } from "lucide-react";
import type { SessionConfigPageProps } from "../../../pages/common";
import type { MemoryProfileConfig } from "../../../api/types";
import {
  adapterSessionId,
  isMainSession,
  sessionTitle,
} from "../../../lib/sessions";
import { SessionPicker } from "../../../components/SessionPicker";
import { useSessionDirectory } from "../../../hooks/useSessionDirectory";
import { MEMORY_FIELDS } from "../../../config/schema";
import { SettingsFields, SettingSection } from "../SettingsFields";
import { IconButton, SettingRow } from "../../../ui/workspace";

export function MemoryStorage({
  config,
  setConfig,
  currentSession,
  draftSessions,
  client,
}: SessionConfigPageProps) {
  const { t } = useTranslation(["memory", "settings", "common"]);
  const { names: sessionNames } = useSessionDirectory(client);
  const [session, setSession] = useState(() =>
    isMainSession(currentSession) ? currentSession : "web:owner",
  );
  const memory = config.memory,
    custom = memory.profiles ?? {},
    bindings = memory.sessions ?? {};
  const profiles: Record<string, MemoryProfileConfig> = {
    default: { name: t("profiles.default"), audience: "personal" },
    feishu: { name: t("profiles.feishu"), audience: "personal" },
    ...custom,
  };
  const personal =
    session.startsWith("web:") ||
    config.adapters.some(
      (a) =>
        a.owner_id && adapterSessionId(a, "private", a.owner_id) === session,
    );
  const eligible = Object.entries(profiles).filter(
    ([, p]) => p.audience === (personal ? "personal" : "shared"),
  );
  const bound = bindings[session] ?? "";
  function update(next: typeof memory) {
    setConfig({ ...config, memory: next });
  }
  const [view, setView] = useState<"list" | "profile" | "binding">("list");
  const [selected, select] = useState(0);
  const rows = Object.entries(custom);
  const sessionIds = Array.from(new Set([...Object.keys(bindings), session]));
  return (
    <div className="settings-stack">
      {view === "list" && (
        <SettingSection title={t("settings:sections.memory")}>
          <SettingsFields
            value={memory}
            fields={MEMORY_FIELDS}
            onChange={update}
          />
        </SettingSection>
      )}
      {view !== "binding" && (
        <SettingsCollection
          title={t("custom.title")}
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
            <LibraryCreateDialog
              kind="memory"
              config={config}
              onCreate={setConfig}
            />
          }
        >
          <div className="settings-rows">
            {rows.slice(selected, selected + 1).map(([key, profile]) => {
              const count = Object.values(bindings).filter(
                (value) => value === key,
              ).length;
              return (
                <SettingRow
                  key={key}
                  label={key}
                  description={[
                    t(
                      profile.audience === "shared"
                        ? "audience.session"
                        : "audience.personal",
                    ),
                    t("sessionCount", { count }),
                    t("custom.removeHint"),
                  ].join(" · ")}
                >
                  <div className="profile-toolbar">
                    <input
                      aria-label={t("custom.displayNameOf", { key })}
                      maxLength={80}
                      value={profile.name}
                      onChange={(e) =>
                        update({
                          ...memory,
                          profiles: {
                            ...custom,
                            [key]: { ...profile, name: e.target.value },
                          },
                        })
                      }
                    />
                    <IconButton
                      className="work-danger"
                      label={t("custom.remove")}
                      disabled={
                        count > 0 ||
                        config.adapters.some(
                          (a) =>
                            a.type === "feishu" && a.memory_profile === key,
                        )
                      }
                      onClick={() => {
                        const next = { ...custom };
                        delete next[key];
                        setView("list");
                        update({ ...memory, profiles: next });
                      }}
                    >
                      <Trash2 size={16} />
                    </IconButton>
                  </div>
                </SettingRow>
              );
            })}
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
              profiles[bindings[key]]?.name ??
              bindings[key] ??
              t("profiles.default"),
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
            <SettingRow label={t("bindings.store")}>
              <ChoiceMenu
                label={t("bindings.store")}
                value={bound}
                disabled={!isMainSession(session)}
                options={[
                  {
                    value: "",
                    label: t(
                      personal ? "bindings.useDefault" : "bindings.none",
                    ),
                  },
                  ...(bound && !eligible.some(([key]) => key === bound)
                    ? [
                        {
                          value: bound,
                          label: t("bindings.invalid", { store: bound }),
                          disabled: true,
                        },
                      ]
                    : []),
                  ...eligible.map(([key, p]) => ({
                    value: key,
                    label: p.name,
                  })),
                ]}
                onChange={(value) => {
                  const sessions = { ...bindings };
                  if (value) sessions[session] = value;
                  else delete sessions[session];
                  update({ ...memory, sessions });
                }}
              />
            </SettingRow>
          </div>
        </SettingsCollection>
      )}
    </div>
  );
}
