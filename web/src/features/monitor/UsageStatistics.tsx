import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import {
  Coins,
  Layers3,
  MessagesSquare,
  Activity,
  TriangleAlert,
  Database,
  Table2,
} from "lucide-react";
import type { ApiClient } from "../../api/client";
import type { ModelUsage, Settings, ExchangeRate } from "../../api/types";
import { formatDateTime, formatNumber, ownerTimeZone } from "../../lib/utils";
import {
  convertedCost,
  totalCost,
  formatRate,
  CURRENCY_STORAGE_KEY,
  savedCurrency,
} from "../../lib/usageCosts";
import { configuredModelName, modelName } from "../../lib/models";
import { LoadingBar } from "../../components/LoadingBar";
import { ChoiceMenu } from "../../ui/ChoiceMenu";
import { sessionOptions } from "../../components/SessionPicker";
import { useSessionDirectory } from "../../hooks/useSessionDirectory";
import { SegmentedControl } from "../../ui/SegmentedControl";
import { EmptyState } from "../../ui/EmptyState";
import { HelpPopover } from "../../ui/workspace";
import { MetricStrip, SectionHeader, Toolbar } from "../../ui/primitives";
import { UsageTrends } from "./UsageTrends";

function UsageTable({
  rows,
  names,
  cost,
}: {
  rows: ModelUsage[];
  names: Map<string, string>;
  cost: (row: ModelUsage) => string;
}) {
  const { t } = useTranslation("dashboard");
  return (
    <section>
      <SectionHeader title={t("usage.title")} />
      {rows.length ? (
        <div
          className="monitor-table-wrap"
          tabIndex={0}
          role="region"
          aria-label={t("usage.title")}
        >
          <table>
            <thead>
              <tr>
                {(
                  [
                    "model",
                    "calls",
                    "input",
                    "cached",
                    "hitRate",
                    "output",
                    "cost",
                  ] as const
                ).map((col) => (
                  <th scope="col" key={col}>
                    {t(`col.${col}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.model}>
                  <th scope="row">{names.get(row.model) ?? row.model}</th>
                  {[
                    formatNumber(row.llm_calls),
                    formatNumber(row.input_tokens),
                    formatNumber(row.cached_tokens),
                    formatRate(row.cache_hit_rate),
                    formatNumber(row.output_tokens),
                    cost(row),
                  ].map((value, i) => (
                    <td key={i}>{value}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <EmptyState icon={Table2} text={t("noCalls")} />
      )}
    </section>
  );
}

function RateNote({
  exchange,
  loading,
}: {
  exchange?: ExchangeRate;
  loading: boolean;
}) {
  const { t } = useTranslation("dashboard");
  if (!exchange?.usd_cny) return <>{t(loading ? "loadingRate" : "noRate")}</>;
  return (
    <>
      <span>
        1 USD ≈ {exchange.usd_cny.toFixed(4)} CNY{" "}
        {exchange.stale && t("staleRate")}
      </span>
      {exchange.updated_at && (
        <p>
          {t("ratesUpdated", {
            time: formatDateTime(exchange.updated_at),
            zone: ownerTimeZone(),
          })}
        </p>
      )}
      <a
        target="_blank"
        rel="noreferrer"
        href="https://www.exchangerate-api.com"
      >
        ExchangeRate-API
      </a>
    </>
  );
}

export function UsageStatistics({
  client,
  models,
}: {
  client: ApiClient;
  models: Settings["models"];
}) {
  const { t } = useTranslation("dashboard");
  const [range, setRange] = useState("24"),
    [session, setSession] = useState(""),
    [currency, setCurrency] = useState(savedCurrency);
  const hours = Number(range);
  const stats = useQuery({
    queryKey: ["stats", hours, session],
    queryFn: () =>
      client.stats(
        hours,
        session === "unattributed" ? "" : session || undefined,
      ),
    refetchInterval: 30000,
  });
  const sessions = useQuery({
    queryKey: ["stats-sessions"],
    queryFn: () => client.statsSessions(),
    refetchInterval: 30000,
  });
  const { directory } = useSessionDirectory(client);
  const exchange = useQuery({
    queryKey: ["exchange-rate"],
    queryFn: () => client.exchangeRate(),
    staleTime: 300000,
    refetchInterval: 300000,
    retry: false,
  });
  const data = stats.data,
    totals = data?.totals,
    rate = exchange.data?.usd_cny ?? null;
  const names = new Map(
    models.map((model) => [model.id, configuredModelName(model)]),
  );
  for (const row of data?.models ?? []) {
    if (!names.has(row.model))
      names.set(row.model, row.model_label || modelName("", row.model));
  }
  const metrics =
    data && totals
      ? ([
          {
            id: "tokens",
            icon: Layers3,
            value: formatNumber(totals.total_tokens),
          },
          {
            id: "cacheRate",
            icon: Database,
            value: formatRate(totals.cache_hit_rate),
          },
          {
            id: "cost",
            icon: Coins,
            value: totalCost(data.costs ?? {}, currency, rate),
          },
          {
            id: "messages",
            icon: MessagesSquare,
            value: formatNumber(totals.messages),
          },
          {
            id: "llmCalls",
            icon: Activity,
            value: formatNumber(totals.llm_calls),
          },
          {
            id: "failedTurns",
            icon: TriangleAlert,
            value: formatNumber(totals.failed_turns),
          },
        ] as const)
      : [];
  return (
    <>
      <section>
        <SectionHeader
          title={
            <span className="monitor-line">
              {t("title")}
              {data && totals && (
                <HelpPopover label={t("title")}>
                  <p>
                    {t(
                      data.bucket_hours === 24
                        ? "summaryDaily"
                        : "summaryHourly",
                      { zone: ownerTimeZone() },
                    )}
                  </p>
                  <p>
                    {t("statsNote", {
                      start: formatDateTime(data.start),
                      end: formatDateTime(data.end),
                      cached: formatNumber(totals.cached_tokens),
                    })}
                  </p>
                </HelpPopover>
              )}
            </span>
          }
          actions={
            <Toolbar className="monitor-options">
              <ChoiceMenu
                value={session}
                label={t("sessionFilter")}
                onChange={setSession}
                options={[
                  { value: "", label: t("allSessions") },
                  { value: "unattributed", label: t("unattributed") },
                  ...sessionOptions({
                    ids: [
                      "web:owner",
                      ...(sessions.data ?? []),
                      ...directory.keys(),
                      ...(session && session !== "unattributed"
                        ? [session]
                        : []),
                    ],
                    directory,
                  }),
                ]}
              />
              <SegmentedControl
                label={t("range")}
                value={range}
                onChange={setRange}
                options={(
                  [
                    ["24", "h24"],
                    ["72", "d3"],
                    ["168", "d7"],
                    ["720", "d30"],
                  ] as const
                ).map(([value, key]) => ({ value, label: t(`ranges.${key}`) }))}
              />
            </Toolbar>
          }
        />
        {sessions.error && (
          <p role="alert">
            {t("sessionsFailed", { error: sessions.error.message })}
          </p>
        )}
        {stats.error && (
          <p role="alert">{t("statsFailed", { error: stats.error.message })}</p>
        )}
        {stats.isPending && <LoadingBar label={t("loadingStats")} />}
        {data && totals && (
          <MetricStrip className="monitor-metrics">
            {metrics.map(({ id, icon: Icon, value }) => (
              <div key={id}>
                <span>
                  <Icon size={15} />
                  {t(`metrics.${id}`)}
                  {id === "cost" && (
                    <HelpPopover label={t("metrics.cost")}>
                      <RateNote
                        exchange={exchange.data}
                        loading={exchange.isPending}
                      />
                    </HelpPopover>
                  )}
                </span>
                <strong>
                  {value}
                  {id === "cost" && (
                    <button
                      type="button"
                      className="monitor-currency"
                      aria-label={t(currency === "USD" ? "toCny" : "toUsd")}
                      onClick={() => {
                        const next = currency === "USD" ? "CNY" : "USD";
                        setCurrency(next);
                        try {
                          localStorage.setItem(CURRENCY_STORAGE_KEY, next);
                        } catch {
                          /* storage is optional */
                        }
                      }}
                    >
                      {currency}
                    </button>
                  )}
                </strong>
              </div>
            ))}
          </MetricStrip>
        )}
      </section>
      {data?.speech && data.speech.calls > 0 && (
        <section>
          <SectionHeader title={t("speech.title")} />
          <MetricStrip className="monitor-metrics">
            {(
              [
                ["calls", formatNumber(data.speech.calls)],
                ["failures", formatNumber(data.speech.failures)],
                ["seconds", formatNumber(Math.round(data.speech.seconds))],
                ["cost", totalCost(data.speech.costs, currency, rate)],
              ] as const
            ).map(([key, value]) => (
              <div key={key}>
                <span>{t(`speech.${key}`)}</span>
                <strong>{value}</strong>
              </div>
            ))}
          </MetricStrip>
        </section>
      )}
      {data && totals && (
        <>
          <UsageTrends stats={data} names={names} />
          <UsageTable
            rows={data.models ?? []}
            names={names}
            cost={(row) =>
              row.cost !== null && row.currency
                ? convertedCost(row.cost, row.currency, currency, rate)
                : t("noPrice")
            }
          />
        </>
      )}
    </>
  );
}
