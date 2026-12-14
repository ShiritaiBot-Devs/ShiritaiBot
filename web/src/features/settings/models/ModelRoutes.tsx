import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ArrowUp, Trash2 } from "lucide-react";
import {
  ROUTES,
  GLOBAL_ONLY_ROUTES,
  routeAccepts,
} from "../../../lib/modelConfig";
import { modelNameById } from "../../../lib/models";
import { isMainSession } from "../../../lib/sessions";
import { tx } from "../../../i18n";
import type { ConfigPageProps } from "../../../pages/common";
import { SessionPicker } from "../../../components/SessionPicker";
import { modelOptions } from "../../../components/ModelOptions";
import { SettingSection, SettingsFields } from "../SettingsFields";
import { SettingRow, Switch, IconButton } from "../../../ui/workspace";
import { VISION_FIELDS } from "../../../config/schema";
export function ModelRoutes({
  config,
  setConfig,
  client,
  initialSession,
}: ConfigPageProps & { initialSession: string }) {
  const { t } = useTranslation("models");
  const [scope, setScope] = useState("global"),
    [session, setSession] = useState(
      isMainSession(initialSession) ? initialSession : "web:owner",
    );
  const perSession = scope === "session";
  const sessions = config.session_routes ?? {};
  const overrides = sessions[session] ?? {};
  const status = useQuery({
    queryKey: ["memory-status"],
    queryFn: () => client.memoryStatus(),
    refetchInterval: 10000,
  });
  function updateOverrides(next: Record<string, string[]>) {
    const copy = { ...sessions };
    if (Object.keys(next).length) copy[session] = next;
    else delete copy[session];
    setConfig({ ...config, session_routes: copy });
  }
  function update(key: string, ids: string[]) {
    if (!perSession) {
      setConfig({ ...config, routes: { ...config.routes, [key]: ids } });
      return;
    }
    const next = { ...overrides };
    if (ids.length) next[key] = ids;
    else delete next[key];
    updateOverrides(next);
  }
  return (
    <div className="settings-stack">
      <SettingSection title={t("routeList.settings")}>
        <SettingRow
          label={t("scope")}
          description={perSession ? t("sessionHint") : t("routeList.intro")}
        >
          <ChoiceMenu
            label={t("scope")}
            value={scope}
            options={[
              { value: "global", label: t("scopeGlobal") },
              { value: "session", label: t("scopeSession") },
            ]}
            onChange={setScope}
          />
        </SettingRow>
        {perSession ? (
          <SessionPicker
            client={client}
            config={config}
            suggestions={[
              ...Object.keys(config.policy.sessions),
              ...Object.keys(sessions),
            ]}
            session={session}
            onChange={setSession}
            onReset={
              Object.keys(overrides).length
                ? () => updateOverrides({})
                : undefined
            }
          />
        ) : (
          <>
            {(["agent_split", "agent_chat_handoff"] as const).map((key, i) => {
              const name = i ? "handoff" : "split";
              return (
                <SettingRow
                  key={key}
                  label={t(`${name}.label`)}
                  description={t(`${name}.description`)}
                  help={t(`${name}.help`)}
                >
                  <Switch
                    label={t(`${name}.label`)}
                    value={!!config[key]}
                    disabled={i === 1 && !config.agent_split}
                    onChange={(v) => setConfig({ ...config, [key]: v })}
                  />
                </SettingRow>
              );
            })}
          </>
        )}
      </SettingSection>
      <SettingSection title={t("routeList.title")}>
        {ROUTES.filter(
          (r) => !perSession || !GLOBAL_ONLY_ROUTES.includes(r.key),
        ).map(({ key, label, help }) => {
          const ids = (perSession ? overrides : config.routes)[key] ?? [];
          const global = config.routes[key] ?? [];
          const usesLight =
            !global.length && ["memory", "approval"].includes(key);
          const fallback = usesLight
            ? (overrides.light ?? config.routes.light ?? [])
            : global;
          const description =
            perSession && !ids.length
              ? [
                  t(usesLight ? "inherit.light" : "inherit.global"),
                  fallback
                    .map((id) => modelNameById(config.models, id))
                    .join(" → ") || t("notConfigured"),
                ].join(" · ")
              : tx(`models:routes.${key}.description`);
          return (
            <div className="model-route" key={key}>
              <SettingRow
                label={tx(label)}
                help={tx(help)}
                description={description}
              >
                <ChoiceMenu
                  label={t("addToRoute", { route: key })}
                  value=""
                  options={[
                    {
                      value: "",
                      label:
                        "+ " +
                        t(
                          perSession && !ids.length
                            ? "addSessionModel"
                            : "addModel",
                        ),
                      disabled: true,
                    },
                    ...modelOptions(
                      config.models.filter(
                        (m) =>
                          !ids.includes(m.id) && routeAccepts(config, key, m),
                      ),
                    ),
                  ]}
                  onChange={(id) => {
                    if (id) update(key, [...ids, id]);
                  }}
                />
              </SettingRow>
              {ids.length > 0 && (
                <ol className="model-route-list" aria-label={tx(label)}>
                  {ids.map((id, i) => (
                    <li key={i}>
                      <div>
                        <span>{modelNameById(config.models, id)}</span>
                        <IconButton
                          disabled={!i}
                          label={t("moveUpLabel", { model: id })}
                          onClick={() => {
                            const next = [...ids];
                            [next[i - 1], next[i]] = [next[i], next[i - 1]];
                            update(key, next);
                          }}
                        >
                          <ArrowUp size={14} />
                        </IconButton>
                        <IconButton
                          className="work-danger"
                          label={t("removeFromRoute", { model: id })}
                          onClick={() =>
                            update(
                              key,
                              ids.filter((_, j) => j !== i),
                            )
                          }
                        >
                          <Trash2 size={14} />
                        </IconButton>
                      </div>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          );
        })}
      </SettingSection>
      {!perSession && (
        <SettingSection title={tx("models:routes.vision.label")}>
          <SettingsFields
            value={config.vision}
            fields={VISION_FIELDS}
            onChange={(vision) => setConfig({ ...config, vision })}
          />
        </SettingSection>
      )}
      {!perSession && status.data && (
        <small>
          {status.data.model
            ? t("vectors.indexed", {
                ...status.data,
                model: status.data.model.replace(":", "/"),
              })
            : t("vectors.none", { count: status.data.pending })}
        </small>
      )}
    </div>
  );
}
