import { useQuery } from "@tanstack/react-query";
import { BadgeDollarSign, Pencil, RotateCcw } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../../../api/client";
import type {
  ModelConfig,
  ModelPricing,
  ProviderConfig,
  TokenPrices,
} from "../../../api/types";
import { PRICE_FIELDS } from "../../../config/schema";
import { emptyPricing } from "../../../lib/modelConfig";
import { dateFormat, formatNumber } from "../../../lib/utils";
import { Control } from "../../../ui/FieldControl";
import { SettingRow, Switch } from "../../../ui/workspace";
import { SettingSection, SettingsFields } from "../SettingsFields";

const [currencyField, ...tokenFields] = PRICE_FIELDS;

function PeriodPrices({
  label,
  value,
  onChange,
}: {
  label: string;
  value: TokenPrices;
  onChange: (value: TokenPrices) => void;
}) {
  const { t } = useTranslation("models");
  const description = value.price_cached
    ? undefined
    : value.price_input || value.price_output
      ? t("pricing.cacheFallback", { price: value.price_input })
      : t("pricing.unpricedPeriod");
  return (
    <SettingRow label={label} description={description}>
      <div className="model-period-prices">
        {tokenFields.map((field) => {
          const key = field.key as keyof TokenPrices;
          const name = t(`pricing.${key}`);
          return (
            <label key={key}>
              {name}
              <Control
                spec={{ ...field, label: `${label} · ${name}` }}
                value={value[key]}
                onChange={(price) => onChange({ ...value, [key]: price })}
              />
            </label>
          );
        })}
      </div>
    </SettingRow>
  );
}

export function ModelPricingFields({
  client,
  provider,
  model,
  onChange,
  onFetch,
  working,
}: {
  client: ApiClient;
  provider: ProviderConfig;
  model: ModelConfig;
  onChange: (prices: ModelPricing) => void;
  onFetch: () => void;
  working: boolean;
}) {
  const { t } = useTranslation("models");
  // One local catalog per endpoint. Typing a model ID never sends it to a provider.
  const { data: catalog } = useQuery({
    queryKey: [
      "provider-pricing",
      provider.preset,
      provider.base_url,
      provider.protocol,
    ],
    enabled: !!provider.preset,
    queryFn: () => client.providerPricing(provider),
    staleTime: 60 * 60 * 1000,
  });
  const id = model.model.trim();
  const key =
    provider.preset === "zai"
      ? id.toLowerCase()
      : provider.preset === "gemini" || provider.preset === "gemini-completions"
        ? id.replace(/^models\//, "")
        : id;
  const preset =
    catalog && Object.hasOwn(catalog, key) ? catalog[key] : undefined;
  const official =
    model.currency === "CNY" && preset?.cny ? preset.cny : preset?.default;
  const automatic = model.price_auto !== false;
  const prices =
    automatic && catalog
      ? (official ?? { ...emptyPricing, currency: model.currency })
      : model;
  const [disabledPeriod, setDisabledPeriod] = useState<ModelPricing>();
  const offpeak = prices.price_offpeak;
  const period = disabledPeriod?.price_offpeak ?? official?.price_offpeak;
  const tier = automatic && preset?.long_context;
  const manual = (next: ModelPricing) => {
    const changed = next.currency !== prices.currency;
    if (changed) setDisabledPeriod(undefined);
    if (!changed || !automatic) {
      onChange({ ...next, price_auto: false });
    } else if (preset?.cny) {
      onChange(next.currency === "CNY" ? preset.cny : preset.default);
    } else {
      // Never relabel a published dollar amount as yuan.
      onChange({
        ...emptyPricing,
        currency: next.currency,
        price_auto: !preset,
      });
    }
  };
  const togglePeriod = (enabled: boolean) => {
    if (!enabled) {
      setDisabledPeriod(prices);
      manual({ ...prices, price_offpeak: null });
      return;
    }
    setDisabledPeriod(undefined);
    if (
      disabledPeriod?.price_auto &&
      official &&
      tokenFields.every(
        ({ key }) =>
          prices[key as keyof TokenPrices] ===
          official[key as keyof TokenPrices],
      )
    ) {
      onChange(official);
    } else {
      manual({ ...prices, price_offpeak: period });
    }
  };
  const source =
    preset &&
    (automatic
      ? t("pricing.official", {
          date: dateFormat({ dateStyle: "medium" }).format(
            preset.checked_at * 1000,
          ),
        })
      : t("pricing.custom"));
  const currency = {
    ...currencyField,
    description: tier
      ? [
          source,
          t("pricing.longContext", {
            threshold: formatNumber(tier[0]),
            input: tier[1],
            cached: tier[2] || tier[1],
            output: tier[3],
          }),
        ].join(" ")
      : source,
    help: preset
      ? automatic && preset.writes
        ? t(
            preset.writes === "5m/1h"
              ? "pricing.claudeWrites"
              : "pricing.openaiWrites",
          )
        : undefined
      : currencyField.help,
  };
  return (
    <SettingSection
      title={t(offpeak ? "pricing.perMillion" : "pricing.title")}
      actions={
        official ? (
          <button
            className="ui-quiet"
            onClick={() => {
              setDisabledPeriod(undefined);
              onChange({ ...official, price_auto: !automatic });
            }}
          >
            {automatic ? <Pencil size={14} /> : <RotateCcw size={14} />}
            {t(automatic ? "pricing.pin" : "pricing.restore")}
          </button>
        ) : (
          <button
            className="ui-quiet"
            disabled={working || !model.model}
            onClick={onFetch}
          >
            <BadgeDollarSign size={14} />
            {t("fetchPricing")}
          </button>
        )
      }
    >
      <SettingsFields value={prices} fields={[currency]} onChange={manual} />
      {(period || offpeak) && (
        <SettingRow
          label={t("pricing.timeOfUse")}
          description={
            offpeak
              ? [t("pricing.hours"), t("pricing.zeroRule")].join(" ")
              : t("pricing.hours")
          }
        >
          <Switch
            label={t("pricing.timeOfUse")}
            value={!!offpeak}
            onChange={togglePeriod}
          />
        </SettingRow>
      )}
      {offpeak ? (
        <>
          <PeriodPrices
            label={t("pricing.peak")}
            value={prices}
            onChange={(next) => manual({ ...prices, ...next })}
          />
          <PeriodPrices
            label={t("pricing.offpeak")}
            value={offpeak}
            onChange={(next) => manual({ ...prices, price_offpeak: next })}
          />
        </>
      ) : (
        <SettingsFields value={prices} fields={tokenFields} onChange={manual} />
      )}
    </SettingSection>
  );
}
