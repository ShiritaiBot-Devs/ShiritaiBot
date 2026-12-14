import { useMemo, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { useTranslation } from "react-i18next";
import { SectionHeader } from "../../ui/primitives";
import type { RoutineRecord } from "../../api/types";
import { currentLocale } from "../../i18n";
import {
  dayKey,
  keyToUtc,
  monthGrid,
  routineDays,
  sortByDue,
  weekdayNames,
  utcToKey,
} from "../../lib/routineCalendar";
import { IconButton } from "../../ui/workspace";
import { RoutineList, type RoutineListProps } from "./RoutineList";

export function CalendarView({ rows, ...rest }: RoutineListProps) {
  const { t } = useTranslation("routine");
  const today = dayKey(new Date())!;
  const [selected, setSelected] = useState(today);
  const month = keyToUtc(selected);
  const year = month.getUTCFullYear(),
    index = month.getUTCMonth();
  const byDay = useMemo(() => {
    const grouped = new Map<string, RoutineRecord[]>();
    for (const row of [...rows].sort(sortByDue))
      for (const date of routineDays(row)) {
        const items = grouped.get(date);
        if (items) items.push(row);
        else grouped.set(date, [row]);
      }
    return grouped;
  }, [rows]);
  const unscheduled = rows.filter((row) => !row.due);

  const daily = byDay.get(selected) ?? [];
  const moveMonth = (step: number) =>
    setSelected(utcToKey(new Date(Date.UTC(year, index + step, 1))));
  const dateLabel = (options: Intl.DateTimeFormatOptions) =>
    new Intl.DateTimeFormat(currentLocale(), {
      ...options,
      timeZone: "UTC",
    }).format(month);
  return (
    <>
      <section>
        <SectionHeader
          title={dateLabel({ month: "long", year: "numeric" })}
          actions={
            <>
              <IconButton label={t("prevMonth")} onClick={() => moveMonth(-1)}>
                <ChevronLeft size={16} />
              </IconButton>
              <button className="ui-quiet" onClick={() => setSelected(today)}>
                {t("today")}
              </button>
              <IconButton label={t("nextMonth")} onClick={() => moveMonth(1)}>
                <ChevronRight size={16} />
              </IconButton>
            </>
          }
        />
        <div className="schedule-grid">
          {weekdayNames(currentLocale() === "zh-CN" ? "narrow" : "short").map(
            (day, i) => (
              <small key={i}>{day}</small>
            ),
          )}
          {monthGrid(year, index).map((date) => {
            const items = byDay.get(date) ?? [];
            const first =
              items.find((row) => row.kind !== "course") ?? items[0];
            return (
              <button
                key={date}
                className="schedule-date"
                data-outside={keyToUtc(date).getUTCMonth() !== index}
                aria-current={date === today ? "date" : undefined}
                aria-pressed={date === selected}
                onClick={() => setSelected(date)}
                aria-label={t("dayLabel", { day: date, count: items.length })}
              >
                <b>{Number(date.slice(-2))}</b>
                {first && (
                  <span>
                    {first.title}
                    {items.length > 1 && ` +${items.length - 1}`}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </section>
      <section>
        <SectionHeader
          title={dateLabel({ month: "long", day: "numeric" })}
          actions={
            <span aria-live="polite">
              {t("progress", {
                done: daily.filter((row) => row.status === "completed").length,
                total: daily.length,
              })}
            </span>
          }
        />
        {daily.length ? (
          <RoutineList rows={daily} {...rest} />
        ) : (
          <p className="muted">{t("dayEmpty")}</p>
        )}
      </section>
      {unscheduled.length > 0 && (
        <section>
          <SectionHeader title={t("unscheduled")} />
          <RoutineList rows={unscheduled} {...rest} />
        </section>
      )}
    </>
  );
}
