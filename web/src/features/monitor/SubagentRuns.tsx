import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Bot, Square } from "lucide-react";
import type { PageProps } from "../../pages/common";
import { Details } from "../../components/Details";
import { SectionHeader } from "../../ui/primitives";
import { EmptyState } from "../../ui/EmptyState";
import { LoadingBar } from "../../components/LoadingBar";
import { IconButton } from "../../ui/workspace";
import { MonitorRecord } from "./MonitorRecord";

export function SubagentRuns({ client, act }: PageProps) {
  const { t } = useTranslation(["subagents", "common"]);
  const runs = useQuery({
    queryKey: ["records", "subagent_run"],
    queryFn: () => client.records("subagent_run"),
    refetchInterval: 4000,
  });
  const [stopping, setStopping] = useState<string | null>(null);
  async function stop(id: string) {
    setStopping(id);
    try {
      await act(() => client.cancelSubagent(id), t("runs.stopRequested"));
    } finally {
      setStopping(null);
    }
  }
  return (
    <section aria-label={t("runs.title")}>
      <SectionHeader title={t("runs.title")} />
      {runs.isPending && <LoadingBar label={t("common:loading")} />}
      {runs.error && (
        <p role="alert">{t("runs.failed", { error: runs.error.message })}</p>
      )}
      {runs.data?.map((row) => (
        <MonitorRecord
          key={row.id}
          title={row.instance}
          status={row.status}
          detail={row.result || row.error || row.task || row.workspace}
          actions={
            ["running", "queued", "paused"].includes(row.status) && (
              <IconButton
                label={t("runs.stop")}
                disabled={stopping !== null}
                onClick={() => void stop(row.id)}
              >
                <Square size={14} />
              </IconButton>
            )
          }
        >
          {row.status === "needs_input" && row.question && (
            <p>
              <strong>{t("runs.waiting")}</strong>
              {row.question}
            </p>
          )}
          <Details value={row} />
        </MonitorRecord>
      ))}
      {runs.data?.length === 0 && (
        <EmptyState icon={Bot} text={t("runs.empty")} />
      )}
    </section>
  );
}
