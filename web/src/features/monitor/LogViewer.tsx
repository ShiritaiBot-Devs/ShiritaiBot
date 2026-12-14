import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import * as Popover from "@radix-ui/react-popover";
import { FileText, ListFilter, RefreshCw, Search } from "lucide-react";
import type { PageProps } from "../../pages/common";
import { formatTime } from "../../lib/utils";
import { HelpPopover, IconButton, Switch } from "../../ui/workspace";
import { EmptyState } from "../../ui/EmptyState";
import { ChoiceMenu } from "../../ui/ChoiceMenu";
import { Toolbar } from "../../ui/primitives";
import { LoadingBar } from "../../components/LoadingBar";
import { statusTone } from "./MonitorRecord";

export function LogViewer({ client, act }: PageProps) {
  const { t } = useTranslation("logs");
  const [limit, setLimit] = useState(500),
    [filter, setFilter] = useState(""),
    [level, setLevel] = useState(""),
    [source, setSource] = useState(""),
    [follow, setFollow] = useState(true);
  const viewer = useRef<HTMLDivElement>(null);
  const cache = useQueryClient();
  const logs = useQuery({
    queryKey: ["logs", limit, level, source, filter],
    queryFn: () => client.logs({ limit, level, source, query: filter }),
    refetchInterval: follow ? 2000 : false,
  });
  const record = useQuery({
    queryKey: ["log-level"],
    queryFn: () => client.logLevel(),
  });
  const entries = logs.data?.entries ?? [];
  useEffect(() => {
    if (follow && viewer.current)
      viewer.current.scrollTop = viewer.current.scrollHeight;
  }, [logs.data, follow]);
  return (
    <section className="monitor-stack" aria-label={t("runtime.title")}>
      <Toolbar>
        <label className="monitor-search">
          <Search size={15} />
          <input
            className="ui-control"
            type="search"
            aria-label={t("runtime.filter")}
            placeholder={t("filterPlaceholder")}
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
        </label>
        <div className="monitor-line">
          {(filter || level || source) && (
            <button
              type="button"
              className="ui-quiet"
              onClick={() => {
                setFilter("");
                setLevel("");
                setSource("");
              }}
            >
              {t("clearFilters")}
            </button>
          )}
          <label className="monitor-line">
            <Switch label={t("follow")} value={follow} onChange={setFollow} />
            {t("follow")}
          </label>
          <Popover.Root>
            <Popover.Trigger asChild>
              <button
                type="button"
                className="work-icon"
                aria-label={t("filter.label")}
                title={t("filter.label")}
              >
                <ListFilter size={16} />
              </button>
            </Popover.Trigger>
            <Popover.Portal>
              <Popover.Content
                align="end"
                collisionPadding={12}
                sideOffset={6}
                className="work-help monitor-filters"
                aria-label={t("filter.label")}
              >
                <label>
                  {t("filter.label")}
                  <ChoiceMenu
                    label={t("filter.label")}
                    value={level}
                    onChange={setLevel}
                    options={(["", "log", "warning", "error"] as const).map(
                      (value) => ({
                        value,
                        label: t(`filter.${value || "all"}`),
                      }),
                    )}
                  />
                </label>
                <label>
                  {t("source.label")}
                  <ChoiceMenu
                    label={t("source.label")}
                    value={source}
                    onChange={setSource}
                    options={[
                      { value: "", label: t("source.all") },
                      ...Array.from(
                        new Set(
                          [...(logs.data?.sources ?? []), source].filter(
                            Boolean,
                          ),
                        ),
                        (value) => ({ value, label: value }),
                      ),
                    ]}
                  />
                </label>
                <label>
                  {t("record.label")}
                  <ChoiceMenu
                    label={t("record.label")}
                    disabled={!record.data}
                    value={record.data?.level ?? "info"}
                    onChange={(value) => {
                      void act(async () => {
                        cache.setQueryData(
                          ["log-level"],
                          await client.setLogLevel(value),
                        );
                      }, t("record.updated"));
                    }}
                    options={(
                      ["debug", "info", "warning", "error"] as const
                    ).map((value) => ({
                      value,
                      label:
                        value === "info" || value === "debug"
                          ? t(`record.${value}`)
                          : value.toUpperCase(),
                    }))}
                  />
                </label>
                <label>
                  {t("count")}
                  <ChoiceMenu
                    label={t("count")}
                    value={String(limit)}
                    onChange={(value) => setLimit(Number(value))}
                    options={[200, 500, 1000, 2000].map((count) => ({
                      value: String(count),
                      label: t("recentEntries", { count }),
                    }))}
                  />
                </label>
              </Popover.Content>
            </Popover.Portal>
          </Popover.Root>
          <IconButton
            label={t("refresh")}
            onClick={() => void logs.refetch()}
            disabled={logs.isFetching}
          >
            <RefreshCw size={15} />
          </IconButton>
          <HelpPopover label={t("runtime.title")}>
            {t("runtime.hint")}
          </HelpPopover>
        </div>
      </Toolbar>
      {logs.isPending && <LoadingBar label={t("loading")} />}
      {logs.error && (
        <p role="alert">
          {t("runtime.failed", {
            error: logs.error.message,
          })}
        </p>
      )}
      {entries.length > 0 ? (
        <div
          className="monitor-log"
          ref={viewer}
          tabIndex={0}
          role="region"
          aria-label={t("runtime.title")}
        >
          {entries.map((entry, index) => (
            <div className="monitor-log-line" key={entry.at + "-" + index}>
              <time dateTime={entry.at}>{formatTime(entry.at)}</time>
              <b data-tone={statusTone(entry.level)}>{entry.level}</b>
              <span>
                [{entry.source}]{" "}
                {entry.tags.map((tag) => "[" + tag + "]").join(" ")}
              </span>{" "}
              {entry.message}
            </div>
          ))}
        </div>
      ) : (
        logs.data &&
        !logs.error && <EmptyState icon={FileText} text={t("runtime.empty")} />
      )}
    </section>
  );
}
