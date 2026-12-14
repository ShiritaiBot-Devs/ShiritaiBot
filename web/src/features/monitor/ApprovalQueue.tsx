import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { History, ShieldCheck } from "lucide-react";
import type { ApprovalGrantMode } from "../../api/types";
import type { PageProps } from "../../pages/common";
import { ApprovalBanner } from "../chat/ApprovalBanner";
import { PageNavigation, PAGE_SIZE } from "../../ui/PageNavigation";
import { EmptyState } from "../../ui/EmptyState";
import { Details } from "../../components/Details";
import { LoadingBar } from "../../components/LoadingBar";
import { MonitorRecord } from "./MonitorRecord";
import { SectionHeader } from "../../ui/primitives";

function ReviewList({
  client,
  act,
  filter,
}: PageProps & { filter: "pending" | "history" }) {
  const { t } = useTranslation(["approvals", "common"]);
  const [page, setPage] = useState(1),
    [busy, setBusy] = useState(false);
  const query = useQuery({
    queryKey: ["records", "approval", filter, page],
    queryFn: () => client.recordsPage("approval", page, PAGE_SIZE, filter),
    refetchInterval: 4000,
  });
  const { data } = query,
    pending = filter === "pending";
  async function resolve(
    id: string,
    allow: boolean,
    grant?: ApprovalGrantMode,
  ) {
    setBusy(true);
    try {
      await act(
        () => client.resolveApproval(id, allow, grant),
        t(allow ? "allowed" : "denied"),
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <section>
      <SectionHeader
        title={
          pending
            ? t("pendingTitle", { count: data?.total ?? 0 })
            : t("history.title")
        }
      />
      {query.isPending && <LoadingBar label={t("common:loading")} />}
      {query.error && (
        <p role="alert">
          {t(pending ? "approvalsFailed" : "historyFailed", {
            error: query.error.message,
          })}
        </p>
      )}
      {data?.items.map((row) =>
        pending ? (
          <ApprovalBanner
            key={row.id}
            approval={row}
            busy={busy}
            onResolve={(allow, grant) => void resolve(row.id, allow, grant)}
          />
        ) : (
          <MonitorRecord
            key={row.id}
            title={row.tool}
            status={row.status}
            statusLabel={t(`status.${row.status}`, {
              defaultValue: row.status,
            })}
            detail={row.reason}
          >
            <small>
              {row.scope} ·{" "}
              {t(
                row.reviewer === "model" ? "reviewer.model" : "reviewer.manual",
              )}
            </small>
            <Details summary={t("arguments")} value={row.args} />
          </MonitorRecord>
        ),
      )}
      {data?.items.length === 0 && (
        <EmptyState
          icon={pending ? ShieldCheck : History}
          text={t(pending ? "noPending" : "noHistory")}
        />
      )}
      {data && (
        <PageNavigation
          label={t(pending ? "pendingList" : "history.title")}
          page={data.page}
          total={data.total}
          loading={query.isFetching || busy}
          onChange={setPage}
        />
      )}
    </section>
  );
}
export function ApprovalQueue(props: PageProps) {
  return (
    <div className="monitor-stack">
      <ReviewList {...props} filter="pending" />
      <ReviewList {...props} filter="history" />
    </div>
  );
}
