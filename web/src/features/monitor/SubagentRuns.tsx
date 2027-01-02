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
import { ChoiceMenu } from "../../ui/ChoiceMenu";
import {
  AgentChat,
  AgentDialog,
  statusKey,
  statuses,
} from "../chat/SubagentChat";
import { PageNavigation, PAGE_SIZE } from "../../ui/PageNavigation";
import { MonitorRecord } from "./MonitorRecord";

export function SubagentRuns({ client, act }: PageProps) {
  const { t } = useTranslation(["subagents", "common"]);
  const [source, setSource] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const runs = useQuery({
    queryKey: ["records", "subagent_run", source, status, page],
    queryFn: () =>
      client.recordsPage("subagent_run", page, PAGE_SIZE, undefined, {
        mode: source,
        status,
      }),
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
  const [expanded, expand] = useState("");
  const [dialog, openDialog] = useState<string | null>(null);
  const visible = runs.data?.items;
  const choices = (
    keys: (
      "source" | "status" | "direct" | "delegated" | (typeof statuses)[number]
    )[],
  ) =>
    keys.map((key, index) => ({
      value: index ? key : "",
      label: t(`chat.${key}` as const),
    }));
  return (
    <section aria-label={t("runs.title")}>
      <SectionHeader
        title={t("runs.title")}
        actions={
          <button
            type="button"
            className="ui-control"
            onClick={() => openDialog("")}
          >
            {t("chat.new")}
          </button>
        }
      />
      <div className="work-toolbar">
        <ChoiceMenu
          label={t("chat.source")}
          value={source}
          onChange={(value) => {
            setSource(value);
            setPage(1);
          }}
          options={choices(["source", "direct", "delegated"])}
        />
        <ChoiceMenu
          label={t("chat.status")}
          value={status}
          onChange={(value) => {
            setStatus(value);
            setPage(1);
          }}
          options={choices(["status", ...statuses])}
        />
      </div>
      {dialog !== null && (
        <AgentDialog
          client={client}
          act={act}
          id={dialog}
          close={() => openDialog(null)}
        />
      )}
      {runs.isPending && <LoadingBar label={t("common:loading")} />}
      {runs.error && (
        <p role="alert">{t("runs.failed", { error: runs.error.message })}</p>
      )}
      {visible?.map((row) => (
        <MonitorRecord
          key={row.id}
          title={
            row.instance +
            " · " +
            t(row.mode === "direct" ? "chat.direct" : "chat.delegated")
          }
          statusLabel={t(statusKey(row.status))}
          status={row.status}
          detail={row.result || row.error || row.task || row.workspace}
          actions={
            <>
              <button
                className="ui-quiet"
                type="button"
                aria-expanded={expanded === row.id}
                onClick={() => expand(expanded === row.id ? "" : row.id)}
              >
                {t("chat.history")}
              </button>
              <button
                className="ui-quiet"
                type="button"
                onClick={() => openDialog(row.id)}
              >
                {t("chat.open")}
              </button>
              {["running", "queued"].includes(row.status) && (
                <IconButton
                  label={t("runs.stop")}
                  disabled={stopping !== null}
                  onClick={() => void stop(row.id)}
                >
                  <Square size={14} />
                </IconButton>
              )}
            </>
          }
        >
          {row.status === "needs_input" && row.question && (
            <p>
              <strong>{t("runs.waiting")}</strong>
              {row.question}
            </p>
          )}
          {expanded === row.id && (
            <AgentChat client={client} act={act} id={row.id} />
          )}
          <Details value={row} />
        </MonitorRecord>
      ))}
      {visible?.length === 0 && (
        <EmptyState icon={Bot} text={t("runs.empty")} />
      )}
      {runs.data && (
        <PageNavigation
          label={t("runs.title")}
          page={runs.data.page}
          total={runs.data.total}
          loading={runs.isFetching}
          onChange={setPage}
        />
      )}
    </section>
  );
}
