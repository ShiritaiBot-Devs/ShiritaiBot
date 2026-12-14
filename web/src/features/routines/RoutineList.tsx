import { Check, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { RoutineRecord } from "../../api/types";
import { isDone } from "../../lib/routineCalendar";
import { sessionTitle } from "../../lib/sessions";
import { formatDateTime } from "../../lib/utils";
import { IconButton } from "../../ui/workspace";
import type { PageProps } from "../../pages/common";

export type RoutineListProps = PageProps & {
  rows: RoutineRecord[];
  names: ReadonlyMap<string, string>;
};

export function RoutineList({ rows, names, client, act }: RoutineListProps) {
  const { t } = useTranslation("routine");
  return (
    <ul className="schedule-list">
      {rows.map((row) => {
        const when = row.due
          ? [row.due, row.end]
              .filter(Boolean)
              .map((v) => formatDateTime(v!))
              .join(" – ")
          : row.cron
            ? row.next_fire
              ? t("cronNext", {
                  cron: row.cron,
                  next: formatDateTime(row.next_fire),
                })
              : t("cron", { cron: row.cron })
            : t("noDue");
        return (
          <li key={row.id} className="ui-record" data-done={isDone(row)}>
            <div>
              <strong>{row.title}</strong>
              <small>
                {names.get(row.scope) ?? sessionTitle(row.scope)} ·{" "}
                {t(`kinds.${row.kind}`)} ·{" "}
                {t(`status.${row.status}`, { defaultValue: row.status })}
              </small>
            </div>
            <small className="schedule-time">{when}</small>
            {!isDone(row) && (
              <>
                <IconButton
                  label={t("done")}
                  onClick={() =>
                    void act(
                      () => client.setRoutineStatus(row.id, "completed"),
                      t("markedDone"),
                    )
                  }
                >
                  <Check size={16} />
                </IconButton>
                <IconButton
                  label={t("cancel")}
                  onClick={() =>
                    void act(
                      () => client.setRoutineStatus(row.id, "cancelled"),
                      t("cancelled"),
                    )
                  }
                >
                  <X size={16} />
                </IconButton>
              </>
            )}
          </li>
        );
      })}
    </ul>
  );
}
