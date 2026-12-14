import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ArrowUpRight, Bot, Cable, ShieldCheck, Wrench } from "lucide-react";
import type { ApprovalGrantMode, Settings } from "../../api/types";
import type { PageProps, NavigationProps } from "../../pages/common";
import { IconButton } from "../../ui/workspace";
import { MetricStrip, SectionHeader } from "../../ui/primitives";
import { ApprovalBanner } from "../chat/ApprovalBanner";
import { useState } from "react";
import "./monitor.css";
import { UsageStatistics } from "./UsageStatistics";

export function MonitorOverview({
  client,
  act,
  onNavigate,
  config,
}: { config?: Settings } & PageProps & NavigationProps) {
  const { t } = useTranslation(["overview", "shell", "dashboard"]);
  const [busy, setBusy] = useState(false);
  async function resolve(
    id: string,
    allow: boolean,
    grant?: ApprovalGrantMode,
  ) {
    setBusy(true);
    try {
      await act(
        () => client.resolveApproval(id, allow, grant),
        t(allow ? "allowedOnce" : "deniedOnce"),
      );
    } finally {
      setBusy(false);
    }
  }
  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => client.health(),
    refetchInterval: 10000,
  });
  const approvals = useQuery({
    queryKey: ["records", "approval", "pending", 1],
    queryFn: () => client.recordsPage("approval", 1, 20, "pending"),
    refetchInterval: 4000,
  });
  const diagnostics = useQuery({
    queryKey: ["diagnostics"],
    queryFn: () => client.diagnostics(),
    staleTime: 60000,
    refetchInterval: 60000,
    retry: false,
  });
  const metrics = [
    {
      label: t("shell:workspace.channels"),
      value: health.data
        ? Object.keys(health.data.adapters ?? {}).length
        : null,
      icon: Cable,
    },
    {
      label: t("metrics.tools.label"),
      value: health.data?.tools.length,
      icon: Wrench,
    },
    {
      label: t("metrics.approvals.label"),
      value: approvals.data?.total,
      icon: ShieldCheck,
    },
    {
      label: t("metrics.subagents.label"),
      value: health.data?.subagents,
      icon: Bot,
    },
  ] as const;
  return (
    <div className="monitor-view monitor-stack">
      <section>
        <SectionHeader title={t("summary")} />
        <MetricStrip>
          {metrics.map(({ label, value, icon: Icon }) => (
            <div key={label}>
              <span>
                <Icon size={15} aria-hidden="true" />
                {label}
              </span>
              <strong>{value ?? "—"}</strong>
            </div>
          ))}
        </MetricStrip>
        {[health.error, approvals.error].map(
          (error, i) =>
            error && (
              <p key={i} role="alert">
                {error.message}
              </p>
            ),
        )}
      </section>
      {diagnostics.data?.warnings.length ? (
        <section role="alert">
          <SectionHeader title={t("dashboard:configCheck")} />
          <ul>
            {diagnostics.data.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </section>
      ) : null}
      {approvals.data?.total ? (
        <section>
          <SectionHeader
            title={t("pendingTitle", { count: approvals.data.total })}
            actions={
              <IconButton
                label={t("shell:workspace.reviews")}
                onClick={() => onNavigate("approvals")}
              >
                <ArrowUpRight size={16} />
              </IconButton>
            }
          />
          {approvals.data.items.slice(0, 3).map((row) => (
            <ApprovalBanner
              key={row.id}
              approval={row}
              busy={busy}
              onResolve={(allow, grant) => void resolve(row.id, allow, grant)}
            />
          ))}
        </section>
      ) : null}
      <UsageStatistics client={client} models={config?.models ?? []} />
    </div>
  );
}
