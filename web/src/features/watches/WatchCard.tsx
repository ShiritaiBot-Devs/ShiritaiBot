import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  AlertTriangle,
  Bot,
  Check,
  ChevronDown,
  Clock,
  Copy,
  KeyRound,
  MessageSquare,
  Pause,
  Play,
  Radio,
  RefreshCw,
  Trash2,
  User,
  Users,
  Zap,
} from "lucide-react";
import type { WatchRecord } from "../../api/client";
import { formatDateTime } from "../../lib/utils";
import { Collapse } from "../../ui/Collapse";
import { IconButton } from "../../ui/workspace";
import { StatusDot } from "../../ui/primitives";
import { useNotice } from "../../hooks/useNotice";
import { copyText } from "../../lib/clipboard";
import {
  formatNotification,
  formatPolicy,
  formatProbeParams,
  formatProbeSummary,
  formatProbeType,
  formatSchedule,
  formatWatchScope,
  watchStatusTone,
} from "./watchFormat";

interface WatchCardProps {
  row: WatchRecord;
  names: ReadonlyMap<string, string>;
  busy: boolean;
  webhookUrl: string | null;
  onAction: (id: string, action: string) => void;
  onDismissWebhook: () => void;
}

function ScopeIcon({
  kind,
}: {
  kind: ReturnType<typeof formatWatchScope>["kind"];
}) {
  switch (kind) {
    case "group":
      return <Users size={13} aria-hidden="true" />;
    case "private":
      return <User size={13} aria-hidden="true" />;
    case "web":
      return <MessageSquare size={13} aria-hidden="true" />;
    case "background":
      return <Bot size={13} aria-hidden="true" />;
    default:
      return <Radio size={13} aria-hidden="true" />;
  }
}

export function WatchCard({
  row,
  names,
  busy,
  webhookUrl,
  onAction,
  onDismissWebhook,
}: WatchCardProps) {
  const { t } = useTranslation("watches");
  const { fail } = useNotice();
  const [expanded, setExpanded] = useState(false);
  const [copied, setCopied] = useState(false);

  const live =
    row.status === "active" ||
    row.status === "paused" ||
    row.status === "error";
  const isSnapshot = !["event", "webhook"].includes(row.probe.type);
  const supportsToken =
    row.probe.type === "webhook" || row.probe.type.startsWith("plugin:");
  const tone = watchStatusTone(row.status);
  const scope = formatWatchScope(row.scope, names, t);
  const probeLabel = formatProbeType(row.probe.type, t);
  const probeSummary = formatProbeSummary(row.probe);
  const probeParams = formatProbeParams(row.probe, t);

  const checkStatusText =
    row.needs_baseline && live
      ? t("waitingBaseline")
      : row.last_result
        ? t(`checkResult.${row.last_result}`)
        : null;

  async function copyUrl() {
    if (!webhookUrl) return;
    try {
      await copyText(webhookUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      fail(t("copyFailed"));
    }
  }

  return (
    <article className="ui-record watch-card" data-status={row.status}>
      <div className="watch-card-head">
        <button
          type="button"
          className="watch-card-title-group"
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
        >
          <strong className="watch-card-title">{row.title}</strong>
          <span className="watch-probe-tag">{probeLabel}</span>
        </button>
        <StatusDot tone={tone}>{t(`status.${row.status}`)}</StatusDot>
        <div className="watch-card-actions">
          {live && (
            <>
              {row.status === "active" ? (
                <IconButton
                  label={t("actions.pause")}
                  disabled={busy}
                  onClick={() => onAction(row.id, "pause")}
                >
                  <Pause size={15} />
                </IconButton>
              ) : (
                <IconButton
                  label={t("actions.resume")}
                  disabled={busy}
                  onClick={() => onAction(row.id, "resume")}
                >
                  <Play size={15} />
                </IconButton>
              )}
              {row.status === "active" && isSnapshot && (
                <IconButton
                  label={t("actions.check")}
                  disabled={busy}
                  onClick={() => onAction(row.id, "check")}
                >
                  <RefreshCw size={15} />
                </IconButton>
              )}
              {supportsToken && (
                <IconButton
                  label={t("actions.resetToken")}
                  disabled={busy}
                  onClick={() => {
                    if (
                      window.confirm(
                        t("actions.confirmReset", { title: row.title }),
                      )
                    ) {
                      onAction(row.id, "reset-token");
                    }
                  }}
                >
                  <KeyRound size={15} />
                </IconButton>
              )}
              <IconButton
                className="watch-action-danger"
                label={t("actions.cancel")}
                disabled={busy}
                onClick={() => {
                  if (
                    window.confirm(
                      t("actions.confirmCancel", { title: row.title }),
                    )
                  ) {
                    onAction(row.id, "delete");
                  }
                }}
              >
                <Trash2 size={15} />
              </IconButton>
            </>
          )}
          <IconButton
            className="watch-expand-btn"
            label={expanded ? t("actions.collapse") : t("actions.expand")}
            aria-expanded={expanded}
            onClick={() => setExpanded((prev) => !prev)}
          >
            <ChevronDown size={16} />
          </IconButton>
        </div>
      </div>

      <div className="watch-card-meta">
        <span className="watch-scope-chip" title={row.scope}>
          <ScopeIcon kind={scope.kind} />
          <span>{scope.full}</span>
        </span>
        {probeSummary && (
          <span className="watch-meta-target" title={probeSummary}>
            {probeSummary}
          </span>
        )}
        <span className="watch-meta-item">
          <Clock size={12} aria-hidden="true" />
          {row.last_checked_at
            ? t("summary.lastChecked", {
                time: formatDateTime(row.last_checked_at),
              })
            : t("summary.neverChecked")}
          {checkStatusText ? ` · ${checkStatusText}` : ""}
        </span>
        {!!row.pending_semantic && (
          <StatusDot tone="warning">
            {t("summary.pending", { count: row.pending_semantic })}
          </StatusDot>
        )}
        <span className="watch-meta-item">
          <Zap size={12} aria-hidden="true" />
          {t("summary.fires", { count: row.fires })}
          {row.last_fired_at
            ? ` · ${t("summary.lastFired", { time: formatDateTime(row.last_fired_at) })}`
            : ""}
        </span>
      </div>

      {!!row.probe_errors && (
        <div className="watch-error-banner" role="alert">
          <AlertTriangle size={14} aria-hidden="true" />
          <span>
            {t("summary.probeErrors", {
              count: row.probe_errors,
              error: row.last_probe_error,
            })}
          </span>
        </div>
      )}
      {row.last_error && row.last_error !== row.last_probe_error && (
        <div className="watch-error-banner" role="alert">
          <AlertTriangle size={14} aria-hidden="true" />
          <span>{row.last_error}</span>
        </div>
      )}

      {webhookUrl && (
        <div className="watch-webhook-banner">
          <strong>{t("webhook.newUrl")}</strong>
          <div className="watch-webhook-row">
            <input
              readOnly
              className="ui-control"
              aria-label={t("webhook.newUrl")}
              value={webhookUrl}
              onFocus={(event) => event.target.select()}
            />
            <button type="button" onClick={() => void copyUrl()}>
              {copied ? <Check size={14} /> : <Copy size={14} />}
              <span>{copied ? t("actions.copied") : t("actions.copy")}</span>
            </button>
            <button
              type="button"
              className="ui-quiet"
              onClick={onDismissWebhook}
            >
              {t("actions.hide")}
            </button>
          </div>
        </div>
      )}

      <Collapse open={expanded}>
        <div className="watch-details">
          {row.instructions && (
            <div className="watch-instructions">
              <h4>{t("details.instructions")}</h4>
              <p>{row.instructions}</p>
            </div>
          )}

          <dl className="watch-kv-grid">
            <div>
              <dt>{t("details.targetSession")}</dt>
              <dd title={row.scope}>{scope.full}</dd>
            </div>

            <div>
              <dt>{t("details.schedule")}</dt>
              <dd>{formatSchedule(row, t)}</dd>
            </div>

            <div>
              <dt>{t("details.policy")}</dt>
              <dd>{formatPolicy(row, t)}</dd>
            </div>

            <div>
              <dt>{t("details.notification")}</dt>
              <dd>{formatNotification(row, t)}</dd>
            </div>

            {probeParams.length > 0 && (
              <div className="watch-kv-wide">
                <dt>{t("details.probeParams")}</dt>
                <dd>
                  <ul className="watch-param-list">
                    {probeParams.map((item) => (
                      <li key={item.label}>
                        <span>{item.label}</span>
                        <code>{item.value}</code>
                      </li>
                    ))}
                  </ul>
                </dd>
              </div>
            )}

            {row.semantic && (
              <div className="watch-kv-wide">
                <dt>{t("details.semantic")}</dt>
                <dd>
                  {row.semantic.condition}
                  <small className="watch-kv-sub">
                    {t("details.minConfidence", {
                      percent: Math.round(row.semantic.min_confidence * 100),
                    })}
                  </small>
                </dd>
              </div>
            )}

            {row.script && (
              <div className="watch-kv-wide">
                <dt>{t("details.script")}</dt>
                <dd>
                  <pre className="watch-code">{row.script}</pre>
                </dd>
              </div>
            )}

            {row.last_checked_at && (
              <div>
                <dt>{t("details.lastChecked")}</dt>
                <dd>{formatDateTime(row.last_checked_at)}</dd>
              </div>
            )}

            {row.next_check && row.status === "active" && (
              <div>
                <dt>{t("details.nextCheck")}</dt>
                <dd>{formatDateTime(row.next_check)}</dd>
              </div>
            )}

            <div>
              <dt>{t("details.lastProbeOk")}</dt>
              <dd>{formatDateTime(row.last_probe_ok_at)}</dd>
            </div>
            <div>
              <dt>{t("details.lastOk")}</dt>
              <dd>{formatDateTime(row.last_ok_at)}</dd>
            </div>

            {row.baseline_at && (
              <div>
                <dt>{t("details.baselineAt")}</dt>
                <dd>{formatDateTime(row.baseline_at)}</dd>
              </div>
            )}

            {row.last_fired_at && (
              <div>
                <dt>{t("details.lastFired")}</dt>
                <dd>{formatDateTime(row.last_fired_at)}</dd>
              </div>
            )}

            {row.expires_at && (
              <div>
                <dt>{t("details.expiresAt")}</dt>
                <dd>{formatDateTime(row.expires_at)}</dd>
              </div>
            )}

            {typeof row.errors === "number" && row.errors > 0 && (
              <div>
                <dt>{t("details.errors")}</dt>
                <dd className="watch-danger-text">{row.errors}</dd>
              </div>
            )}

            {row.actor && (
              <div>
                <dt>{t("details.actor")}</dt>
                <dd>{row.actor}</dd>
              </div>
            )}

            <div>
              <dt>{t("details.id")}</dt>
              <dd>
                <code className="watch-id">{row.id}</code>
              </dd>
            </div>
            {!!row.timeline?.length && (
              <div className="watch-kv-wide">
                <dt>{t("details.timeline")}</dt>
                <dd>
                  <ol className="watch-timeline">
                    {row.timeline.map((entry, index) => (
                      <li key={`${entry.at}:${index}`}>
                        <time dateTime={entry.at}>
                          {formatDateTime(entry.at)}
                        </time>
                        {" · "}
                        {t(`checkResult.${entry.result}`)}
                        {entry.sampled_at &&
                          ` · ${t("details.sampledAt", { time: formatDateTime(entry.sampled_at) })}`}
                        {entry.reason && ` · ${entry.reason}`}
                        {entry.sample && <code>{entry.sample}</code>}
                      </li>
                    ))}
                  </ol>
                </dd>
              </div>
            )}
          </dl>
        </div>
      </Collapse>
    </article>
  );
}
