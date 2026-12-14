import type { ReactNode } from "react";
import { StatusDot } from "../../ui/primitives";

export function statusTone(status: string) {
  const parts = status.toLowerCase().split(/[._ -]+/);
  if (
    parts.some((part) =>
      [
        "failed",
        "failure",
        "error",
        "critical",
        "denied",
        "offline",
        "disconnected",
      ].includes(part),
    )
  )
    return "danger";
  if (
    parts.some((part) =>
      [
        "warning",
        "warn",
        "pending",
        "waiting",
        "queued",
        "retry",
        "expired",
        "needs",
      ].includes(part),
    )
  )
    return "warning";
  if (
    parts.some((part) =>
      [
        "success",
        "succeeded",
        "completed",
        "approved",
        "connected",
        "online",
        "ready",
        "ok",
      ].includes(part),
    )
  )
    return "success";
  return "muted";
}

export function MonitorRecord({
  title,
  status,
  statusLabel = status,
  detail,
  actions,
  children,
}: {
  title: string;
  status: string;
  statusLabel?: string;
  detail?: string;
  actions?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <article className="ui-record monitor-record">
      <header>
        <strong>{title}</strong>
        <div className="monitor-line">
          <StatusDot tone={statusTone(status)}>{statusLabel}</StatusDot>
          {actions}
        </div>
      </header>
      {detail && <p>{detail}</p>}
      {children}
    </article>
  );
}
