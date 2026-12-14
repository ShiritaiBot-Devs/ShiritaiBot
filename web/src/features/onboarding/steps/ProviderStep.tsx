import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Download, Plus, ArrowRight } from "lucide-react";
import type { DiscoveredModel, Protocol } from "../../../api/types";
import { createProvider } from "../../../config/schema";
import { PROVIDER_PRESETS } from "../../../config/provider-presets";
import { newModel } from "../../../lib/modelConfig";
import { tx } from "../../../i18n";
import { useAuth } from "../../../providers/AuthProvider";
import { SecretControl } from "../../../ui/SecretControl";
import { firstPreset, type Wizard } from "../useOnboardingController";

const presets = [
  "openai",
  "deepseek",
  "anthropic",
  "gemini",
  "paratera",
  "openai-compatible",
].map((id) => PROVIDER_PRESETS.find((p) => p.id === id)!);
const protocols: Protocol[] = [
  "chat_completions",
  "responses",
  "anthropic",
  "gemini",
];
export function ProviderStep({ wizard: w }: { wizard: Wizard }) {
  const { t } = useTranslation("onboarding");
  const { client } = useAuth();
  const { config, provider, providerIndex } = w;
  const [rows, setRows] = useState<DiscoveredModel[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [manual, setManual] = useState("");
  const [filter, setFilter] = useState("");
  const [id, setId] = useState(provider.id);
  const request = useRef(0);
  useEffect(
    () => () => {
      ++request.current;
    },
    [],
  );
  const saved = providerIndex < w.base.settings.providers.length;
  const others = config.providers.filter((_, i) => i !== providerIndex);
  const validId =
    /^[a-zA-Z0-9_.-]{1,128}$/.test(id) && !others.some((p) => p.id === id);
  let valid = validId;
  try {
    valid &&= ["http:", "https:"].includes(new URL(provider.base_url).protocol);
  } catch {
    valid = false;
  }
  const imported = config.models.filter(
    (m) => m.enabled && m.provider === provider.id && m.kind === "text",
  );
  function importRows(items: DiscoveredModel[]) {
    w.setConfig((current) => {
      const models = [...current.models];
      for (const item of items) {
        const index = models.findIndex(
          (m) =>
            m.provider === provider.id &&
            m.model === item.id &&
            m.kind === "text",
        );
        if (index >= 0) models[index] = { ...models[index], enabled: true };
        else
          models.push(
            newModel({ ...current, models }, provider, "text", item).model,
          );
      }
      return { ...current, models };
    });
  }
  function resetDiscovery() {
    ++request.current;
    setRows([]);
    setBusy(false);
    setError("");
    setFilter("");
  }
  async function discover() {
    const ticket = ++request.current;
    setBusy(true);
    setError("");
    try {
      const result = await client.discoverModels(provider);
      if (ticket !== request.current) return;
      setRows(result);
      if (!imported.length) {
        const candidates = result.filter(
          (row) => !/embed|tts|whisper|rerank|image|audio/i.test(row.id),
        );
        importRows(candidates.slice(0, 1));
      }
    } catch (e) {
      if (ticket === request.current)
        setError(t("fetchFail", { error: String(e) }));
    } finally {
      if (ticket === request.current) setBusy(false);
    }
  }
  function addManual() {
    if (!manual.trim()) return;
    importRows([
      {
        id: manual.trim(),
        name: manual.trim(),
        pricing: null,
        max_output: 4096,
      },
    ]);
    setManual("");
  }
  const visible = [
    ...new Set([...imported.map((m) => m.model), ...rows.map((r) => r.id)]),
  ].filter((value) => value.toLowerCase().includes(filter.toLowerCase()));
  return (
    <div className="ob-split">
      <section className="ob-column">
        <h2>{t("title.provider")}</h2>
        <p>{t("providerHint")}</p>
        <div className="ob-chips">
          {config.providers.map(
            (p, i) =>
              p.enabled &&
              p.protocol !== "systemone" && (
                <button
                  key={i}
                  aria-pressed={i === providerIndex}
                  disabled={busy || !valid || (!saved && !imported.length)}
                  onClick={() => w.selectProvider(i)}
                >
                  {p.id}
                </button>
              ),
          )}
          <button
            disabled={!valid || !imported.length || busy}
            onClick={() => {
              w.setConfig({
                ...config,
                providers: [
                  ...config.providers,
                  createProvider(config.providers, firstPreset),
                ],
              });
              w.selectProvider(config.providers.length);
            }}
          >
            <Plus size={14} />
            {t("addProvider")}
          </button>
        </div>
        {!saved && (
          <div className="ob-presets">
            {presets.map((p) => (
              <button
                key={p.id}
                aria-pressed={
                  provider.protocol === p.protocol &&
                  provider.base_url === p.base_url
                }
                onClick={() => {
                  resetDiscovery();
                  const next = createProvider(others, p);
                  setId(next.id);
                  w.updateProvider(next, true);
                }}
              >
                {tx(p.label)}
              </button>
            ))}
          </div>
        )}
        <label>
          {t("identifier")}
          <input
            value={id}
            readOnly={saved}
            aria-invalid={!validId}
            onChange={(e) => {
              const next = e.target.value;
              setId(next);
              if (
                /^[a-zA-Z0-9_.-]{1,128}$/.test(next) &&
                !others.some((p) => p.id === next)
              ) {
                resetDiscovery();
                w.updateProvider({ ...provider, id: next });
              }
            }}
          />
        </label>
        <label>
          API Base URL
          <input
            value={provider.base_url}
            readOnly={provider.protocol === "openai_subscription"}
            onChange={(e) => {
              resetDiscovery();
              w.updateProvider({ ...provider, base_url: e.target.value });
            }}
          />
        </label>
        {provider.protocol !== "openai_subscription" && (
          <div className="ob-field">
            <span>API Key</span>
            <SecretControl
              label="API Key"
              value={provider.api_key}
              onChange={(api_key) => {
                resetDiscovery();
                w.updateProvider({ ...provider, api_key });
              }}
            />
          </div>
        )}
        <details>
          <summary>{t("advanced")}</summary>
          <label>
            {t("protocol")}
            <ChoiceMenu
              value={provider.protocol}
              label={t("protocol")}
              disabled={saved}
              options={[...new Set([...protocols, provider.protocol])].map(
                (value) => ({ value, label: value }),
              )}
              onChange={(protocol) => {
                resetDiscovery();
                w.updateProvider({ ...provider, protocol });
              }}
            />
          </label>
          <label>
            {t("proxy")}
            <input
              value={provider.proxy}
              onChange={(e) => {
                resetDiscovery();
                w.updateProvider({ ...provider, proxy: e.target.value });
              }}
            />
          </label>
        </details>
        {!valid && <p role="alert">{t("invalidProvider")}</p>}
        {!saved &&
          others.some((p) => p.enabled && p.protocol !== "systemone") && (
            <button
              className="ob-link"
              disabled={
                busy ||
                (w.base.forceOnboarding &&
                  config.providers.length ===
                    w.base.settings.providers.length + 1)
              }
              onClick={() => {
                w.setConfig({
                  ...config,
                  providers: others,
                  models: config.models.filter(
                    (m) => m.provider !== provider.id,
                  ),
                });
                w.selectProvider(
                  others.findIndex(
                    (p) => p.enabled && p.protocol !== "systemone",
                  ),
                );
              }}
            >
              {t("removeProvider")}
            </button>
          )}
      </section>
      <section className="ob-column ob-side">
        <h3>{t("available")}</h3>
        <button disabled={!valid || busy} onClick={discover}>
          <Download size={16} />
          {t(busy ? "fetching" : "fetch")}
        </button>
        {busy && (
          <div aria-busy="true">
            {[0, 1, 2].map((n) => (
              <div className="ob-shimmer" key={n} />
            ))}
          </div>
        )}
        {error && <p role="alert">{error}</p>}
        {!rows.length && !busy && <p>{t("empty")}</p>}
        {(rows.length > 0 || imported.length > 0) && (
          <>
            <input
              aria-label={t("search")}
              placeholder={t("search")}
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
            <div className="ob-model-list">
              {visible.map((value) => {
                const model = imported.find((m) => m.model === value);
                const row = rows.find((r) => r.id === value);
                return (
                  <label key={value}>
                    <input
                      type="checkbox"
                      checked={!!model}
                      disabled={
                        !!model &&
                        w.base.settings.models.some(
                          (m) => m.id === model.id && m.enabled,
                        )
                      }
                      onChange={() => {
                        if (model) {
                          const original = w.base.settings.models.find(
                            (m) => m.id === model.id,
                          );
                          w.setConfig({
                            ...config,
                            models: original
                              ? config.models.map((m) =>
                                  m.id === model.id ? original : m,
                                )
                              : config.models.filter((m) => m.id !== model.id),
                          });
                        } else if (row) importRows([row]);
                      }}
                    />
                    <span>{value}</span>
                  </label>
                );
              })}
              {!visible.length && <p>{t("noMatches")}</p>}
            </div>
          </>
        )}
        <form
          className="ob-inline"
          onSubmit={(e) => {
            e.preventDefault();
            addManual();
          }}
        >
          <input
            aria-label={t("manual")}
            placeholder={t("manual")}
            value={manual}
            onChange={(e) => setManual(e.target.value)}
          />
          <button disabled={!manual.trim() || !valid}>{t("add")}</button>
        </form>
        <small>{t("privacy")}</small>
        <button
          className="ob-primary"
          disabled={!valid || !imported.length || busy}
          onClick={w.assign}
        >
          {t("assign")}
          <ArrowRight size={16} />
        </button>
      </section>
    </div>
  );
}
