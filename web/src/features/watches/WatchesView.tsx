import { ChoiceMenu } from "../../ui/ChoiceMenu";
import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import {
  AlertTriangle,
  PauseCircle,
  Radio,
  RefreshCw,
  CheckCircle2,
} from "lucide-react";
import type { WatchRecord } from "../../api/client";
import type { PageProps } from "../../pages/common";
import { EmptyState } from "../../ui/EmptyState";
import { SegmentedControl } from "../../ui/SegmentedControl";
import { MetricStrip, SectionHeader, Toolbar } from "../../ui/primitives";
import { IconButton } from "../../ui/workspace";
import { LoadingBar } from "../../components/LoadingBar";
import i18n from "../../i18n";
import { WatchCredentialsPanel } from "./WatchCredentialsPanel";
import { WatchCard } from "./WatchCard";
import { formatWatchScope } from "./watchFormat";
import "./watches.css";

type StatusFilter = "all" | "live" | "paused" | "ended";

const STATUS_RANK: Record<WatchRecord["status"], number> = {
  error: 0,
  active: 1,
  paused: 2,
  fired: 3,
  expired: 4,
  cancelled: 5,
};

function matchesStatus(row: WatchRecord, filter: StatusFilter): boolean {
  if (filter === "all") return true;
  if (filter === "live")
    return row.status === "active" || row.status === "error";
  if (filter === "paused") return row.status === "paused";
  return (
    row.status === "fired" ||
    row.status === "expired" ||
    row.status === "cancelled"
  );
}

export function WatchesView({ client, act }: PageProps) {
  const { t } = useTranslation("watches");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [scopeFilter, setScopeFilter] = useState("");
  const [secret, setSecret] = useState<{ id: string; url: string } | null>(
    null,
  );

  const watches = useQuery({
    queryKey: ["watches"],
    queryFn: () => client.watches(),
    refetchInterval: 4000,
  });

  const chats = useQuery({
    queryKey: ["web-chats"],
    queryFn: () => client.webChats(),
  });

  const roster = useQuery({
    queryKey: ["onebot-groups"],
    queryFn: () => client.onebotGroups(),
    refetchInterval: 60000,
  });

  const names = useMemo(() => {
    const map = new Map<string, string>();
    for (const chat of chats.data ?? []) {
      if (chat.title) map.set(chat.id, chat.title);
    }
    for (const group of roster.data ?? []) {
      if (group.name) {
        const groupId = group.id.split(":")[2] ?? group.id;
        map.set(
          group.id,
          i18n.t("sessions:namedGroup", { name: group.name, id: groupId }),
        );
      }
    }
    return map;
  }, [chats.data, roster.data]);

  const mutation = useMutation({
    mutationFn: ({ id, name }: { id: string; name: string }) =>
      client.watchAction(id, name),
    onSuccess: async (result, { id }) => {
      if (result?.webhook_url) {
        setSecret({
          id,
          url: new URL(result.webhook_url, location.origin).href,
        });
      }
      await watches.refetch();
    },
  });

  function handleAction(id: string, name: string) {
    const noticeKey =
      name === "pause"
        ? "actions.pausedNotice"
        : name === "resume"
          ? "actions.resumedNotice"
          : name === "check"
            ? "actions.checkedNotice"
            : name === "delete"
              ? "actions.cancelledNotice"
              : name === "reset-token"
                ? "actions.resetNotice"
                : null;
    void act(
      () => mutation.mutateAsync({ id, name }),
      noticeKey ? t(noticeKey) : undefined,
    );
  }

  const all = watches.data ?? [];
  const counts = useMemo(() => {
    let active = 0;
    let paused = 0;
    let error = 0;
    for (const row of all) {
      if (row.status === "active") active++;
      else if (row.status === "paused") paused++;
      else if (row.status === "error") error++;
    }
    return { total: all.length, active, paused, error };
  }, [all]);

  const scopes = useMemo(() => {
    const seen = new Set<string>();
    const list: { id: string; label: string }[] = [];
    for (const row of all) {
      if (seen.has(row.scope)) continue;
      seen.add(row.scope);
      list.push({
        id: row.scope,
        label: formatWatchScope(row.scope, names, t).full,
      });
    }
    return list;
  }, [all, names, t]);

  const filtered = useMemo(() => {
    return all
      .filter(
        (row) =>
          matchesStatus(row, statusFilter) &&
          (!scopeFilter || row.scope === scopeFilter),
      )
      .sort((a, b) => {
        const rankDiff = STATUS_RANK[a.status] - STATUS_RANK[b.status];
        if (rankDiff !== 0) return rankDiff;
        const timeA = Date.parse(a.last_checked_at || a.last_ok_at || "") || 0;
        const timeB = Date.parse(b.last_checked_at || b.last_ok_at || "") || 0;
        return timeB - timeA;
      });
  }, [all, statusFilter, scopeFilter]);

  return (
    <div className="watch-view">
      <section>
        <SectionHeader
          title={t("overview")}
          actions={
            <>
              <WatchCredentialsPanel client={client} act={act} watches={all} />
              <IconButton
                label={t("refresh")}
                disabled={watches.isFetching}
                onClick={() => void watches.refetch()}
              >
                <RefreshCw
                  size={16}
                  className={watches.isFetching ? "spinner" : undefined}
                />
              </IconButton>
            </>
          }
        />
        {watches.data && (
          <MetricStrip>
            <div>
              <span>
                <Radio size={15} aria-hidden="true" />
                {t("stats.total")}
              </span>
              <strong>{counts.total}</strong>
            </div>
            <div>
              <span>
                <CheckCircle2 size={15} aria-hidden="true" />
                {t("stats.active")}
              </span>
              <strong>{counts.active}</strong>
            </div>
            <div>
              <span>
                <PauseCircle size={15} aria-hidden="true" />
                {t("stats.paused")}
              </span>
              <strong>{counts.paused}</strong>
            </div>
            <div>
              <span>
                <AlertTriangle size={15} aria-hidden="true" />
                {t("stats.error")}
              </span>
              <strong
                className={counts.error ? "watch-danger-text" : undefined}
              >
                {counts.error}
              </strong>
            </div>
          </MetricStrip>
        )}
      </section>
      {all.length > 0 && (
        <SectionHeader
          title={t("list")}
          actions={
            <Toolbar className="watch-toolbar">
              <SegmentedControl
                label={t("filters.status")}
                value={statusFilter}
                onChange={setStatusFilter}
                options={[
                  { value: "all", label: t("filters.all") },
                  { value: "live", label: t("filters.live") },
                  { value: "paused", label: t("filters.paused") },
                  { value: "ended", label: t("filters.ended") },
                ]}
              />
              {(scopes.length > 1 || scopeFilter) && (
                <ChoiceMenu
                  className="watch-scope-filter"
                  label={t("filters.session")}
                  value={scopeFilter}
                  options={[
                    { value: "", label: t("filters.allSessions") },
                    ...scopes.map(({ id, label }) => ({ value: id, label })),
                  ]}
                  onChange={setScopeFilter}
                />
              )}
            </Toolbar>
          }
        />
      )}

      {watches.isPending && <LoadingBar label={t("loading")} />}

      {watches.error && (
        <p className="watch-error-banner" role="alert">
          {t("loadFailed", { error: watches.error.message })}
        </p>
      )}

      {watches.isSuccess && all.length === 0 && (
        <EmptyState icon={Radio} text={t("empty")} />
      )}

      {watches.isSuccess && all.length > 0 && filtered.length === 0 && (
        <div className="watch-empty">
          <EmptyState icon={Radio} text={t("emptyFiltered")} />
          <button
            type="button"
            className="ui-quiet"
            onClick={() => {
              setStatusFilter("all");
              setScopeFilter("");
            }}
          >
            {t("filters.clear")}
          </button>
        </div>
      )}

      {filtered.length > 0 && (
        <section className="watch-list" aria-label={t("title")}>
          {filtered.map((row) => (
            <WatchCard
              key={row.id}
              row={row}
              names={names}
              busy={mutation.isPending}
              webhookUrl={secret?.id === row.id ? secret.url : null}
              onAction={handleAction}
              onDismissWebhook={() => setSecret(null)}
            />
          ))}
        </section>
      )}
    </div>
  );
}
