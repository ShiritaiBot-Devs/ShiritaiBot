import { useContext, useState } from "react";
import { createPortal } from "react-dom";
import { CalendarDays, List } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { SessionOptions } from "../../components/SessionPicker";
import { useSessionDirectory } from "../../hooks/useSessionDirectory";
import { isMainSession } from "../../lib/sessions";
import { DEFAULT_SESSION, LEGACY_SCOPE } from "../../lib/routineCalendar";
import type { PageProps } from "../../pages/common";
import { IconButton, WorkspaceActionsHost } from "../../ui/workspace";
import { CalendarView } from "./CalendarView";
import { CreateRoutineDialog } from "./CreateRoutineDialog";
import { RoutineList } from "./RoutineList";
import "./routines.css";

export function RoutinesView({ client, act }: PageProps) {
  const { t } = useTranslation("routine");
  const host = useContext(WorkspaceActionsHost);
  const [list, setList] = useState(false);
  const [filter, setFilter] = useState("");
  const [session, setSession] = useState(DEFAULT_SESSION);
  const routines = useQuery({
    queryKey: ["records", "routine"],
    queryFn: () => client.routines(),
    refetchInterval: 4000,
  });
  const sessions = useQuery({
    queryKey: ["records", "session"],
    queryFn: () => client.records("session"),
    refetchInterval: 10000,
  });
  const { directory, names } = useSessionDirectory(client);
  names.set(LEGACY_SCOPE, t("legacy"));
  const all = routines.data ?? [];
  const scopes = [
    ...new Set([
      DEFAULT_SESSION,
      session,
      ...names.keys(),
      ...(sessions.data ?? []).map((s) => s.id),
      ...all.map((row) => row.scope),
    ]),
  ];
  const destinations = scopes.filter(isMainSession);
  const rows = all.filter((row) => !filter || row.scope === filter);
  const props = { client, act, names, rows };
  return (
    <div className="schedule-view">
      {host &&
        createPortal(
          <>
            <IconButton
              label={t("calendar")}
              aria-pressed={!list}
              onClick={() => setList(false)}
            >
              <CalendarDays size={16} />
            </IconButton>
            <IconButton
              label={t("list")}
              aria-pressed={list}
              onClick={() => setList(true)}
            >
              <List size={16} />
            </IconButton>
            <CreateRoutineDialog
              client={client}
              act={act}
              session={session}
              onSession={setSession}
              destinations={destinations}
              directory={directory}
              onCreated={(id) =>
                setFilter((current) =>
                  current === filter && current ? id : current,
                )
              }
            />
          </>,
          host,
        )}
      <label>
        {t("viewSession")}
        <select
          value={filter}
          onChange={(e) => {
            setFilter(e.target.value);
            if (isMainSession(e.target.value)) setSession(e.target.value);
          }}
        >
          <option value="">{t("allSessions")}</option>
          {all.some((row) => row.scope === LEGACY_SCOPE) ||
          filter === LEGACY_SCOPE ? (
            <option value={LEGACY_SCOPE}>{t("legacy")}</option>
          ) : null}
          <SessionOptions
            ids={[...scopes, filter].filter((id) => id && id !== LEGACY_SCOPE)}
            directory={directory}
          />
        </select>
      </label>
      {routines.error && (
        <p role="alert">{t("loadFailed", { error: routines.error.message })}</p>
      )}
      {list ? <RoutineList {...props} /> : <CalendarView {...props} />}
      {!rows.length && routines.isSuccess && <p>{t("empty")}</p>}
    </div>
  );
}
