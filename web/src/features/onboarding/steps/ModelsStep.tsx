import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Activity, Bot, MessagesSquare, Wrench, Zap } from "lucide-react";
import { useAuth } from "../../../providers/AuthProvider";
import { eligible, roles, type Wizard } from "../useOnboardingController";
const icons = [MessagesSquare, Bot, Wrench, Zap];

export function ModelsStep({ wizard: w }: { wizard: Wizard }) {
  const { t } = useTranslation("onboarding");
  const { client } = useAuth();
  const { config } = w;
  const [testing, setTesting] = useState(false);
  const [results, setResults] = useState<Record<string, number | string>>({});
  const [focus, setFocus] = useState("chat");
  const ids = [...new Set(roles.map((r) => config.routes[r][0]))];
  function change(selection: readonly string[], id: string) {
    const routes = { ...config.routes };
    for (const role of selection)
      routes[role] = [id, ...routes[role].slice(1).filter((m) => m !== id)];
    w.setConfig({ ...config, routes });
  }
  async function test() {
    setTesting(true);
    setResults({});
    try {
      await Promise.all(
        ids.map(async (id) => {
          const model = config.models.find((m) => m.id === id)!;
          const provider = config.providers.find(
            (p) => p.id === model.provider,
          )!;
          const start = performance.now();
          let result: string | number;
          try {
            await client.testModel(provider, model);
            result = Math.round(performance.now() - start);
          } catch (e) {
            result = String(e);
          }
          setResults((current) => ({ ...current, [id]: result }));
        }),
      );
    } finally {
      setTesting(false);
    }
  }
  return (
    <div className="ob-split">
      <section className="ob-column">
        <h2>{t("title.models")}</h2>
        <p>{t("modelHint")}</p>
        <div className="ob-segment">
          {([false, true] as const).map((mode) => (
            <button
              key={String(mode)}
              aria-pressed={w.split === mode}
              disabled={w.busy}
              onClick={() => {
                w.setSplit(mode);
                if (!mode) change(roles, config.routes.chat[0]);
              }}
            >
              {t(mode ? "split" : "single")}
            </button>
          ))}
        </div>
        {(w.split ? roles : (["chat"] as const)).map((role) => (
          <label key={role} onFocus={() => setFocus(role)}>
            {t(w.split ? `role.${role}` : "primary")}
            <ChoiceMenu
              value={config.routes[role][0]}
              label={t(w.split ? `role.${role}` : "primary")}
              disabled={w.busy}
              options={[
                ...eligible(config, role).map((model) => ({
                  value: model.id,
                  label: `${model.provider} / ${model.model}`,
                  group: model.provider,
                })),
                { value: "", label: t("manual") + "…" },
              ]}
              onChange={(value) => {
                if (!value) {
                  w.go(2);
                  return;
                }
                change(w.split ? [role] : roles, value);
              }}
            />
          </label>
        ))}
        {w.error && <p role="alert">{w.error}</p>}
        <button className="ob-primary" disabled={w.busy} onClick={w.save}>
          {t(w.busy ? "saving" : "save")}
        </button>
      </section>
      <section className="ob-column ob-side">
        <h3>{t("roles")}</h3>
        <div className="ob-roles">
          {roles.map((role, i) => {
            const Icon = icons[i];
            return (
              <div data-focus={focus === role} key={role}>
                <Icon size={18} />
                <div>
                  <strong>{t(`role.${role}`)}</strong>
                  <small>{config.routes[role][0]}</small>
                </div>
              </div>
            );
          })}
        </div>
        {config.routes.agent[0] !== config.routes.agent_chat[0] && (
          <p>{t("different")}</p>
        )}
        <button disabled={testing || w.busy} onClick={test}>
          <Activity size={16} />
          {t(testing ? "testing" : "test")}
        </button>
        <div aria-live="polite">
          {ids.map((id) => (
            <p className="ob-result" key={id}>
              <strong>{id}</strong>
              <span>
                {typeof results[id] === "number"
                  ? t("latency", { ms: results[id] })
                  : (results[id] ?? t("untested"))}
              </span>
            </p>
          ))}
        </div>
      </section>
    </div>
  );
}
