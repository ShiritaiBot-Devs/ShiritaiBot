import { ChoiceMenu } from "../../ui/ChoiceMenu";
import { useState } from "react";
import { CalendarDays, List } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { sessionOptions } from "../../components/SessionPicker";
import { useSessionDirectory } from "../../hooks/useSessionDirectory";
import { isMainSession } from "../../lib/sessions";
import { DEFAULT_SESSION, LEGACY_SCOPE } from "../../lib/routineCalendar";
import type { PageProps } from "../../pages/common";
import { SectionHeader, Toolbar } from "../../ui/primitives";
import { SegmentedControl } from "../../ui/SegmentedControl";
import { LoadingBar } from "../../components/LoadingBar";
import { CalendarView } from "./CalendarView";
import { CreateRoutineDialog } from "./CreateRoutineDialog";
import { RoutineList } from "./RoutineList";
import "./routines.css";

export function RoutinesView({ client, act }: PageProps) {
  const { t } = useTranslation(["routine", "common"]);
  const [view, setView] = useState<"calendar" | "list">("calendar");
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
      <Toolbar className="schedule-toolbar">
        <SegmentedControl
          label={t("view")}
          value={view}
          onChange={setView}
          options={[
            {
              value: "calendar",
              label: t("calendar"),
              icon: <CalendarDays size={15} />,
            },
            { value: "list", label: t("list"), icon: <List size={15} /> },
          ]}
        />
        <ChoiceMenu
          label={t("viewSession")}
          value={filter}
          options={[
            { value: "", label: t("allSessions") },
            ...(all.some((row) => row.scope === LEGACY_SCOPE) ||
            filter === LEGACY_SCOPE
              ? [{ value: LEGACY_SCOPE, label: t("legacy") }]
              : []),
            ...sessionOptions({
              ids: [...new Set([...scopes, filter])].filter(
                (id) => id && id !== LEGACY_SCOPE,
              ),
              directory,
            }),
          ]}
          onChange={(value) => {
            setFilter(value);
            if (isMainSession(value)) setSession(value);
          }}
        />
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
      </Toolbar>
      {routines.isPending && <LoadingBar label={t("common:loading")} />}
      {routines.error && (
        <p role="alert">{t("loadFailed", { error: routines.error.message })}</p>
      )}
      {routines.data &&
        (view === "list" ? (
          <section>
            <SectionHeader
              title={t("list")}
              actions={<span>{rows.length}</span>}
            />
            {rows.length ? (
              <RoutineList {...props} />
            ) : (
              <p className="muted">{t("empty")}</p>
            )}
          </section>
        ) : (
          <CalendarView {...props} />
        ))}
    </div>
  );
}
