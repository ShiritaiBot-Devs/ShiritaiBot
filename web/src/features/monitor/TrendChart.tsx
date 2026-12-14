import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ChartLine, ChartNoAxesCombined } from "lucide-react";
import { useTranslation } from "react-i18next";
import { formatBucketTime, formatNumber, dateFormat } from "../../lib/utils";
import { smoothLine } from "../../lib/charts";
import { EmptyState } from "../../ui/EmptyState";
import { SectionHeader } from "../../ui/primitives";
import { HelpPopover, IconButton } from "../../ui/workspace";
import type { TokenBucket } from "../../api/types";

export interface Trend {
  key: string;
  label: string;
  color: string;
  sample: (row: TokenBucket) => number | null;
}

function runs(
  values: (number | null)[],
  x: (i: number) => number,
  y: (v: number) => number,
) {
  const segments: { x: number; y: number }[][] = [];
  values.forEach((value, index) => {
    if (value === null) return;
    if (index === 0 || values[index - 1] === null) segments.push([]);
    segments[segments.length - 1].push({ x: x(index), y: y(value) });
  });
  return segments;
}

export function TrendChart({
  title,
  help,
  empty,
  rows,
  series,
  daily,
  unit = "",
  controls,
}: {
  title: string;
  help: string;
  empty: string;
  rows: TokenBucket[];
  series: Trend[];
  daily: boolean;
  unit?: string;
  controls?: ReactNode;
}) {
  const { t } = useTranslation(["charts", "dashboard"]);
  const plot = useRef<HTMLDivElement>(null);
  const gradientId = useId();
  const [width, setWidth] = useState(640);
  const [index, setIndex] = useState<number | null>(null);
  const [focused, setFocused] = useState<string | null>(null);
  const [log, setLog] = useState(false);
  const selected = series.some((line) => line.key === focused) ? focused : null;
  const lines = series.map((line) => ({
    ...line,
    values: rows.map(line.sample),
  }));
  const hasSamples = lines.some((line) => line.values.some((v) => v !== null));
  useEffect(() => {
    const node = plot.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) =>
      setWidth(Math.max(1, entry.contentRect.width)),
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [hasSamples]);
  const max = lines.reduce(
    (peak, line) =>
      line.values.reduce<number>((n, v) => Math.max(n, v ?? 0), peak),
    1,
  );
  const left = 44,
    right = Math.max(left + 1, width - 8),
    top = 12,
    bottom = width < 440 ? 148 : 188;
  const x = (i: number) =>
    rows.length === 1
      ? (left + right) / 2
      : left + (i * (right - left)) / (rows.length - 1);
  const y = (v: number) =>
    bottom - (bottom - top) * (log ? Math.log1p(v) / Math.log1p(max) : v / max);
  const active = index !== null && rows[index] ? index : null;
  const labelWidth = !daily && rows.length > 48 ? 100 : 60;
  const count = Math.min(
    rows.length,
    Math.max(2, Math.min(6, Math.floor((right - left) / labelWidth))),
  );
  const ticks = Array.from({ length: count }, (_, i) =>
    Math.round((i * (rows.length - 1)) / Math.max(1, count - 1)),
  );
  const formatTick = dateFormat(
    daily || rows.length > 48
      ? {
          month: "2-digit",
          day: "2-digit",
          ...(daily ? {} : { hour: "2-digit", hourCycle: "h23" as const }),
        }
      : { hour: "2-digit", minute: "2-digit", hourCycle: "h23" },
  );
  return (
    <section className="monitor-chart">
      <SectionHeader
        title={
          <span className="monitor-line">
            {title}
            <HelpPopover label={title}>{help}</HelpPopover>
          </span>
        }
        actions={
          <div className="monitor-line">
            {controls}
            {hasSamples && (
              <IconButton
                label={t(log ? "dashboard:toLinear" : "dashboard:toLog")}
                aria-pressed={log}
                onClick={() => setLog(!log)}
              >
                <ChartNoAxesCombined size={16} />
              </IconButton>
            )}
          </div>
        }
      />
      {hasSamples ? (
        <>
          <div className="monitor-legend">
            {series.map((line) => (
              <button
                type="button"
                key={line.key}
                aria-pressed={selected === line.key}
                data-dim={selected !== null && selected !== line.key}
                onClick={() =>
                  setFocused(selected === line.key ? null : line.key)
                }
              >
                <i style={{ background: line.color }} />
                {line.label}
              </button>
            ))}
          </div>
          <div className="monitor-plot" ref={plot}>
            <svg
              width="100%"
              height={bottom + 32}
              viewBox={`0 0 ${width} ${bottom + 32}`}
              tabIndex={0}
              role="group"
              aria-label={t(daily ? "trendDaily" : "trendHourly", { title })}
              onFocus={() => setIndex(rows.length - 1)}
              onBlur={() => setIndex(null)}
              onPointerLeave={() => setIndex(null)}
              onPointerMove={(e) =>
                setIndex(
                  Math.max(
                    0,
                    Math.min(
                      rows.length - 1,
                      Math.round(
                        ((e.clientX -
                          e.currentTarget.getBoundingClientRect().left -
                          left) /
                          (right - left)) *
                          (rows.length - 1),
                      ),
                    ),
                  ),
                )
              }
              onKeyDown={(e) => {
                if (e.key === "Escape") setIndex(null);
                if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
                  e.preventDefault();
                  setIndex(
                    Math.max(
                      0,
                      Math.min(
                        rows.length - 1,
                        (active ?? rows.length - 1) +
                          (e.key === "ArrowLeft" ? -1 : 1),
                      ),
                    ),
                  );
                }
              }}
            >
              {[0, 0.25, 0.5, 0.75, 1].map((f) => {
                const v = log ? Math.expm1(Math.log1p(max) * f) : f * max;
                return (
                  <g key={f}>
                    <line
                      x1={left}
                      x2={right}
                      y1={y(v)}
                      y2={y(v)}
                      className="monitor-gridline"
                    />
                    <text x={left - 6} y={y(v) + 4} textAnchor="end">
                      {formatNumber(v, {
                        notation: "compact",
                        maximumFractionDigits: 1,
                      })}
                    </text>
                  </g>
                );
              })}
              {ticks.map((i, pos) => (
                <text
                  key={i}
                  x={x(i)}
                  y={bottom + 22}
                  textAnchor={
                    ticks.length === 1
                      ? "middle"
                      : pos === 0
                        ? "start"
                        : pos === ticks.length - 1
                          ? "end"
                          : "middle"
                  }
                >
                  {formatTick.format(new Date(rows[i].hour))}
                </text>
              ))}
              {active !== null && (
                <line
                  x1={x(active)}
                  x2={x(active)}
                  y1={top}
                  y2={bottom}
                  className="monitor-cursor"
                />
              )}
              {lines.map((line, lineIndex) => {
                const shade = selected
                  ? selected === line.key
                  : lines.length <= 2 || lineIndex === 0;
                const value = active === null ? null : line.values[active];
                return (
                  <g
                    key={line.key}
                    opacity={selected && selected !== line.key ? 0.2 : 1}
                  >
                    {shade && (
                      <defs>
                        <linearGradient
                          id={`${gradientId}-${lineIndex}`}
                          gradientUnits="userSpaceOnUse"
                          x1="0"
                          x2="0"
                          y1={top}
                          y2={bottom}
                        >
                          <stop stopColor={line.color} stopOpacity=".16" />
                          <stop
                            offset="1"
                            stopColor={line.color}
                            stopOpacity="0"
                          />
                        </linearGradient>
                      </defs>
                    )}
                    {runs(line.values, x, y).map((group) => {
                      if (group.length === 1)
                        return (
                          <circle
                            key={group[0].x}
                            cx={group[0].x}
                            cy={group[0].y}
                            r={3}
                            fill={line.color}
                          />
                        );
                      const path = smoothLine(group);
                      return (
                        <g key={group[0].x}>
                          {shade && (
                            <path
                              d={`${path} L ${group[group.length - 1].x},${bottom} L ${group[0].x},${bottom} Z`}
                              fill={`url(#${gradientId}-${lineIndex})`}
                            />
                          )}
                          <path
                            d={path}
                            fill="none"
                            stroke={line.color}
                            strokeWidth={2}
                          />
                        </g>
                      );
                    })}
                    {active !== null &&
                      value !== null &&
                      (!selected || selected === line.key) && (
                        <circle
                          cx={x(active)}
                          cy={y(value)}
                          r={3.5}
                          fill="var(--bg)"
                          stroke={line.color}
                          strokeWidth={2}
                        />
                      )}
                  </g>
                );
              })}
            </svg>
            {active !== null && (
              <div
                className="monitor-chart-tip"
                role="status"
                data-side={x(active) > width / 2 ? "left" : "right"}
              >
                <strong>{formatBucketTime(rows[active].hour, daily)}</strong>
                {lines
                  .filter((line) => !selected || selected === line.key)
                  .map((line) => (
                    <span key={line.key}>
                      <i style={{ background: line.color }} />
                      {line.label}
                      <b>
                        {line.values[active] === null
                          ? "—"
                          : formatNumber(line.values[active]!, {
                              maximumFractionDigits: 2,
                            }) + unit}
                      </b>
                    </span>
                  ))}
              </div>
            )}
          </div>
        </>
      ) : (
        <EmptyState icon={ChartLine} text={empty} />
      )}
    </section>
  );
}
