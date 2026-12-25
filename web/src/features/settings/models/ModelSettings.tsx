import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Bot, Server, Download, Plus } from "lucide-react";
import { type ConfigPageProps } from "../../../pages/common";
import {
  createProvider,
  PROVIDER_FIELDS,
  MODEL_FIELDS,
  EMBEDDING_MODEL_FIELDS,
} from "../../../config/schema";
import { ProviderMenu } from "./ProviderMenu";
import { SubscriptionPanel } from "../../../components/SubscriptionPanel";
import { ModelTestButton } from "../../../components/ModelTestButton";
import { SettingsCollection } from "../../../ui/SettingsCollection";
import { InstanceFields, SettingSection } from "../SettingsFields";
import { SettingRow, Switch, IconButton } from "../../../ui/workspace";
import { SegmentedControl } from "../../../ui/SegmentedControl";
import { jsonObjectError } from "../../../ui/FieldControl";
import {
  CATEGORIES,
  emptyPricing,
  mapRouteModels,
  newModel,
  type Category,
} from "../../../lib/modelConfig";
import { configuredModelName } from "../../../lib/models";
import { ModelRoutes } from "./ModelRoutes";
import { ModelPricingFields } from "./ModelPricingFields";
import type {
  DiscoveredModel,
  ProviderConfig,
  ModelConfig,
} from "../../../api/types";
import { tx } from "../../../i18n";
import { Toolbar } from "../../../ui/primitives";
import "./models.css";
const views = ["providers", "catalog", "matrix", "auth"] as const;
export function ModelSettings(
  props: ConfigPageProps & { initialSession: string },
) {
  const { config, setConfig, client, act } = props;
  const { t } = useTranslation(["models", "common", "subagents", "adapters"]);
  const queryField =
    new URLSearchParams(location.hash.split("?")[1]).get("field") ?? "";
  const [view, setView] = useState<(typeof views)[number]>(
    queryField.startsWith("fields:vision")
      ? "matrix"
      : /fields:(model|embeddingModel|price)/.test(queryField)
        ? "catalog"
        : "providers",
  );
  const [selectedProvider, setProvider] = useState(0),
    [modelIndex, setModel] = useState(0),
    [detail, show] = useState(
      Boolean(queryField) && !queryField.startsWith("fields:vision"),
    ),
    [category, setCategory] = useState<Category>("text");
  const [remote, setRemote] = useState<{
      source: string;
      rows: DiscoveredModel[];
    }>(),
    [query, setQuery] = useState(""),
    [working, setWorking] = useState(false);
  const latest = useRef(config);
  latest.current = config;
  const providers = config.providers,
    models = config.models;
  const providerIndex = Math.min(
    selectedProvider,
    Math.max(0, providers.length - 1),
  );
  const provider = providers[providerIndex],
    model = models[modelIndex],
    owner = providers.find((p) => p.id === model?.provider);
  const source = JSON.stringify(provider);
  const results = remote && remote.source === source ? remote.rows : undefined;
  const status = (enabled: boolean) => ({
    tone: enabled ? ("online" as const) : ("neutral" as const),
    label: t(enabled ? "subagents:enabled" : "adapters:disabled"),
  });
  const sub = (p?: ProviderConfig) => p?.protocol === "openai_subscription";
  function editProvider(i: number, next: ProviderConfig) {
    const id = providers[i].id;
    const changed =
      providers[i].base_url !== next.base_url ||
      providers[i].protocol !== next.protocol;
    setConfig({
      ...config,
      providers: providers.map((p, j) => (i === j ? next : p)),
      models:
        id === next.id && !changed
          ? models
          : models.map((m) =>
              m.provider === id
                ? {
                    ...m,
                    provider: next.id,
                    ...(changed && m.price_auto !== false
                      ? { ...emptyPricing, currency: m.currency }
                      : {}),
                  }
                : m,
            ),
    });
  }
  function editModel(i: number, next: ModelConfig) {
    const id = models[i].id;
    if (next.price_auto !== false && models[i].model !== next.model) {
      next = { ...next, ...emptyPricing, currency: next.currency };
    }
    setConfig({
      ...config,
      ...(next.id !== id
        ? mapRouteModels(config, (refs) =>
            refs.map((x) => (x === id ? next.id : x)),
          )
        : {}),
      models: models.map((m, j) => (i === j ? next : m)),
    });
  }
  const menu = (
    <ProviderMenu
      onSelect={(preset) => {
        const p = createProvider(providers, preset);
        setConfig({ ...config, providers: [...providers, p] });
        setProvider(providers.length);
        if (view !== "auth" || !sub(p)) {
          setView("providers");
          show(true);
        }
      }}
    />
  );
  const types = CATEGORIES.filter(
    (c) => provider && c.protocols.includes(provider.protocol),
  );
  const kind =
    types.find((c) => c.key === category)?.key ?? types[0]?.key ?? "text";
  function add(row?: DiscoveredModel) {
    if (!provider) return;
    const created = newModel(config, provider, kind, row);
    setConfig({
      ...config,
      models: [...models, created.model],
      routes: created.routes,
    });
    setModel(models.length);
    show(true);
  }
  async function discover() {
    if (!provider) return;
    setWorking(true);
    try {
      await act(async () => {
        const rows = await client.discoverModels(provider);
        setRemote({ source, rows });
        return t("modelCount", { count: rows.length });
      }, t("fetched"));
    } finally {
      setWorking(false);
    }
  }
  async function pricing() {
    if (!owner || !model) return;
    setWorking(true);
    try {
      await act(async () => {
        const rows =
          remote?.source === JSON.stringify(owner)
            ? remote.rows
            : await client.discoverModels(owner);
        const entry = rows.find((r) => r.id === model.model);
        if (!entry)
          throw Error(
            t("pricing.notListed", { model: configuredModelName(model) }),
          );
        if (!entry.pricing) throw Error(t("pricing.notPublished"));
        const current = latest.current;
        if (
          !current.models.includes(model) ||
          !current.providers.includes(owner)
        ) {
          throw Error(t("pricing.changed"));
        }
        setConfig({
          ...current,
          models: current.models.map((m) =>
            m === model
              ? {
                  ...m,
                  price_auto: false,
                  price_offpeak: null,
                  ...entry.pricing,
                }
              : m,
          ),
        });
        return t("pricing.summary", {
          input: entry.pricing.price_input,
          cached: entry.pricing.price_cached,
          output: entry.pricing.price_output,
          currency: entry.pricing.currency,
        });
      }, t("pricingFetched"));
    } finally {
      setWorking(false);
    }
  }
  const modelFields = (
    model?.kind === "embedding" ? EMBEDDING_MODEL_FIELDS : MODEL_FIELDS
  )
    .filter(
      (f) =>
        (owner?.protocol !== "systemone" || f.key !== "reasoning_effort") &&
        (f.key !== "cache_ttl" || owner?.protocol === "anthropic"),
    )
    .map((f) =>
      sub(owner) && f.key === "max_output"
        ? {
            ...f,
            label: t("subscriptionOutput.label"),
            help: t("subscriptionOutput.help"),
          }
        : sub(owner) && f.key === "extra_body"
          ? {
              ...f,
              placeholder: '{"reasoning":{"summary":"auto"}}',
              help: t("subscriptionExtra.help"),
            }
          : f,
    );
  return (
    <div className="settings-stack">
      <SegmentedControl
        label={t("models:providerList")}
        value={view}
        options={views.map((v) => ({ value: v, label: t(`views.${v}`) }))}
        onChange={(v) => {
          setView(v);
          show(false);
        }}
      />
      {view === "providers" && (
        <SettingsCollection
          title={t("providers")}
          icon={Server}
          empty={t("emptyProviders")}
          add={menu}
          open={detail}
          onOpenChange={show}
          index={providerIndex}
          onSelect={setProvider}
          items={providers.map((p) => ({
            id: p.id,
            subtitle: p.protocol + " · " + p.base_url,
            status: status(p.enabled),
          }))}
          rowActions={(i) => (
            <Switch
              label={providers[i].id}
              value={providers[i].enabled}
              onChange={(enabled) =>
                editProvider(i, { ...providers[i], enabled })
              }
            />
          )}
          onRemove={() => {
            if (!provider) return;
            const ids = new Set(
              models.filter((m) => m.provider === provider.id).map((m) => m.id),
            );
            setConfig({
              ...config,
              providers: providers.filter((_, i) => i !== providerIndex),
              models: models.filter((m) => !ids.has(m.id)),
              ...mapRouteModels(config, (refs) =>
                refs.filter((id) => !ids.has(id)),
              ),
            });
            setProvider(0);
          }}
        >
          {provider && (
            <InstanceFields
              value={provider}
              onChange={(next) => editProvider(providerIndex, next)}
              fields={PROVIDER_FIELDS.filter(
                (f) =>
                  !sub(provider) ||
                  !["id", "protocol", "base_url", "api_key"].includes(f.key),
              )}
            />
          )}
        </SettingsCollection>
      )}
      {view === "catalog" && (
        <>
          {!detail && (
            <SettingSection title={t("addModel")}>
              <SettingRow
                label={t("providers")}
                description={
                  provider &&
                  t(sub(provider) ? "subscriptionHint" : "fetchHint")
                }
              >
                <ChoiceMenu
                  label={t("providerList")}
                  value={provider ? String(providers.indexOf(provider)) : ""}
                  disabled={!providers.length}
                  options={providers.map((p, i) => ({
                    value: String(i),
                    label: p.id,
                  }))}
                  onChange={(value) => setProvider(Number(value))}
                />
              </SettingRow>
              {provider && (
                <>
                  <SettingRow label={t("categoryGroup")}>
                    <ChoiceMenu
                      label={t("categoryGroup")}
                      value={kind}
                      options={types.map((c) => ({
                        value: c.key,
                        label: tx(c.label),
                      }))}
                      onChange={setCategory}
                    />
                  </SettingRow>
                  <Toolbar className="model-add">
                    <button onClick={() => add()}>
                      <Plus size={14} />
                      {t("addManually")}
                    </button>
                    <button disabled={working} onClick={discover}>
                      <Download size={14} />
                      {t("fetchModels")}
                    </button>
                  </Toolbar>
                </>
              )}
              {results && (
                <>
                  <input
                    type="search"
                    className="ui-control"
                    aria-label={t("searchRemote")}
                    placeholder={t("searchPlaceholder")}
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                  />
                  <ul className="remote-list">
                    {results
                      .filter((r) =>
                        (r.id + " " + r.name)
                          .toLowerCase()
                          .includes(query.toLowerCase()),
                      )
                      .map((r) => (
                        <li key={r.id} className="ui-record">
                          <span>{r.id}</span>
                          <IconButton
                            label={t("addModelLabel", { model: r.id })}
                            disabled={models.some(
                              (m) =>
                                m.provider === provider?.id && m.model === r.id,
                            )}
                            onClick={() => add(r)}
                          >
                            <Plus size={14} />
                          </IconButton>
                        </li>
                      ))}
                  </ul>
                  {!results.length && <small>{t("noRemote")}</small>}
                </>
              )}
            </SettingSection>
          )}
          {!detail && (
            <SettingSection title={t("pricing.title")}>
              <SettingRow
                label={t("pricing.updates")}
                description={t("pricing.updatesHint")}
              >
                <Switch
                  label={t("pricing.updates")}
                  value={config.pricing_updates}
                  onChange={(pricing_updates) =>
                    setConfig({ ...config, pricing_updates })
                  }
                />
              </SettingRow>
            </SettingSection>
          )}
          <SettingsCollection
            title={t("modelsTitle")}
            icon={Bot}
            empty={t("common:empty")}
            items={models.map((m) => ({
              id: m.id,
              name: configuredModelName(m),
              subtitle: m.provider + " · " + m.id,
              status: status(m.enabled),
            }))}
            index={modelIndex}
            onSelect={setModel}
            open={detail}
            onOpenChange={show}
            rowActions={(i) => (
              <Switch
                label={models[i].id}
                value={models[i].enabled}
                onChange={(enabled) => editModel(i, { ...models[i], enabled })}
              />
            )}
            onRemove={() => {
              if (model)
                setConfig({
                  ...config,
                  models: models.filter((_, i) => i !== modelIndex),
                  ...mapRouteModels(config, (ids) =>
                    ids.filter((id) => id !== model.id),
                  ),
                });
            }}
          >
            {model && (
              <div className="settings-stack">
                <InstanceFields
                  fields={modelFields}
                  value={model}
                  onChange={(next) => editModel(modelIndex, next)}
                />
                {owner && !sub(owner) && (
                  <ModelPricingFields
                    key={JSON.stringify([
                      model.id,
                      model.provider,
                      model.model,
                    ])}
                    client={client}
                    provider={owner}
                    model={model}
                    onChange={(prices) =>
                      editModel(modelIndex, { ...model, ...prices })
                    }
                    onFetch={pricing}
                    working={working}
                  />
                )}
              </div>
            )}
            {model && owner && (
              <Toolbar className="model-add">
                <ModelTestButton
                  act={act}
                  test={() => client.testModel(owner, model)}
                  disabled={!!jsonObjectError(model.extra_body)}
                />
              </Toolbar>
            )}
          </SettingsCollection>
        </>
      )}
      {view === "matrix" && <ModelRoutes {...props} />}
      {view === "auth" && (
        <>
          {providers.filter(sub).map((p) => (
            <SettingSection key={p.id} title={p.id}>
              <SubscriptionPanel
                client={client}
                act={act}
                id={p.id}
                onConnectionChange={() => setRemote(undefined)}
              />
            </SettingSection>
          ))}
          {!providers.some(sub) && (
            <SettingSection title={t("views.auth")}>
              <SettingRow label={t("noSubscription")}>{menu}</SettingRow>
            </SettingSection>
          )}
        </>
      )}
    </div>
  );
}
