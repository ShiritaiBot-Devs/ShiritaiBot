import { useTranslation } from "react-i18next";
import type {
  ChatContextUsage,
  ContextBreakdownKey,
  ContextUsageSnapshot,
} from "../api/types";
import "./context-usage.css";

const sections: readonly {
  id: "prefix" | "conversation";
  keys: readonly ContextBreakdownKey[];
}[] = [
  { id: "prefix", keys: ["system", "skills", "tools", "mcpTools"] },
  { id: "conversation", keys: ["memory", "messages", "toolResults"] },
];

function UsageBar({
  segments,
  total,
}: {
  segments: { key: string; count: number }[];
  total: number;
}) {
  return (
    <div className="usage-bar" aria-hidden="true">
      {segments
        .filter(({ count }) => count > 0)
        .map(({ key, count }) => (
          <i
            key={key}
            data-part={key}
            style={{
              width:
                (total > 0 ? Math.min(100, (100 * count) / total) : 0) + "%",
            }}
          />
        ))}
    </div>
  );
}

export function ContextUsageDetails({
  usage,
}: {
  usage?: ChatContextUsage | null;
}) {
  const { t } = useTranslation("composer");
  return (
    <>
      <div className="usage-columns">
        <UsageColumn label="Chat" usage={usage?.modes?.chat} />
        <UsageColumn label="Work" usage={usage?.modes?.work} />
      </div>
      {usage && !usage.modes && (
        <div className="usage-previous">
          <UsageColumn label={t("usage.previous")} usage={usage} />
        </div>
      )}
    </>
  );
}

function UsageColumn({
  label,
  usage,
}: {
  label: string;
  usage?: ContextUsageSnapshot;
}) {
  const { t, i18n } = useTranslation("composer");
  if (!usage?.limit)
    return (
      <div className="usage-details">
        <strong>{label}</strong>
        <span className="usage-caption">{t("usage.empty")}</span>
      </div>
    );
  const { used, limit } = usage;
  const isWindow = usage.limit_source === "window";
  const number = new Intl.NumberFormat(i18n.language);
  const percent = new Intl.NumberFormat(i18n.language, {
    style: "percent",
    maximumFractionDigits: 1,
  });
  const reserve = Math.min(
    usage.reserved_output ?? 0,
    Math.max(0, limit - used),
  );
  const free = Math.max(0, limit - used - reserve);

  const grouped = sections
    .map((section) => ({
      id: section.id,
      items: section.keys.flatMap((key) => {
        const count = usage.breakdown?.[key];
        return count ? [{ key, count }] : [];
      }),
    }))
    .filter((section) => section.items.length > 0);

  const allParts = grouped.flatMap((section) => section.items);
  const windowTotal = Math.max(limit, used + reserve);
  const windowSegments = allParts.length
    ? [...allParts, { key: "reserved", count: reserve }]
    : [
        { key: "used", count: used },
        { key: "reserved", count: reserve },
      ];

  function row(
    key: ContextBreakdownKey | "reserved" | "free",
    count: number,
    denominator: number,
    estimated = false,
  ) {
    return (
      <div
        key={key}
        className="usage-row"
        data-part={key}
        title={estimated ? t("usage.estimateHint") : undefined}
      >
        <i aria-hidden="true" />
        <span>{t(`usage.${key}`)}</span>
        <span>
          {estimated && "≈"}
          {number.format(count)}
        </span>
        <span>{percent.format(denominator ? count / denominator : 0)}</span>
      </div>
    );
  }

  return (
    <div className="usage-details">
      <div className="usage-heading">
        <strong>{label}</strong>
        <span title={usage.model}>{usage.model}</span>
      </div>
      <div
        className="usage-summary"
        title={t(isWindow ? "usage.tokenHint" : "usage.budgetHint")}
      >
        <strong>
          {t("usage.used", { percent: percent.format(used / limit) })}
        </strong>
        <span>
          {usage.estimated && "≈"}
          {number.format(used)} / {number.format(limit)}
        </span>
      </div>
      <UsageBar segments={windowSegments} total={windowTotal} />
      <div className="usage-caption">
        {t(isWindow ? "usage.window" : "usage.tokenBudget")}
      </div>
      {usage.cache_hit_rate != null && usage.cache && (
        <div className="usage-caption" title={t("usage.cacheHint")}>
          {t("usage.cacheHit", {
            percent: percent.format(usage.cache_hit_rate),
            cached: number.format(usage.cache.cached),
            input: number.format(usage.cache.input),
          })}
        </div>
      )}
      {allParts.length > 0 && (
        <div className="usage-structure">
          <div className="usage-structure-head">
            <span>{t("usage.structure")}</span>
            <span>
              {usage.estimated && "≈"}
              {number.format(used)}
            </span>
          </div>
          {used > 0 && <UsageBar segments={allParts} total={used} />}
          {grouped.map((section) => (
            <div key={section.id} className="usage-section">
              <div className="usage-section-label">
                {t(`usage.section.${section.id}`)}
              </div>
              {section.items.map(({ key, count }) =>
                row(key, count, used, true),
              )}
            </div>
          ))}
        </div>
      )}
      <div className="usage-capacity">
        {reserve > 0 && row("reserved", reserve, limit)}
        {row("free", free, limit)}
      </div>
    </div>
  );
}
