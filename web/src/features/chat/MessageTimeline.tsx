import { lazy, Suspense, useId, useState, type ReactNode } from "react";
import { ChevronRight, Download, Layers } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../../api/client";
import type { ChatMedia, HistoryMessage } from "../../api/types";
import { formatBytes } from "../library/knowledge/KnowledgeDocumentRow";
import { buildTimeline, type TimelineEntry } from "../../lib/timeline";
import { formatDateTime, formatTime } from "../../lib/utils";
import { LoadingBar } from "../../components/LoadingBar";
import { Collapse } from "../../ui/Collapse";
import { ChatAttachments } from "./ChatAttachments";
import { ToolCallRow } from "./ToolCallRow";
import { useImageUrl } from "./useImageUrl";
import "./thread-messages.css";

const MessageBody = lazy(() => import("./MessageBody"));

function elapsedTime(seconds: number) {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  return [hours && `${hours}h`, minutes && `${minutes}m`, `${seconds % 60}s`]
    .filter(Boolean)
    .join(" ");
}

function TimelineFold({
  label,
  tools = false,
  children,
}: {
  label: string;
  tools?: boolean;
  children: ReactNode;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [visited, setVisited] = useState(false);
  return (
    <div className={tools ? "thread-tools" : "thread-process"}>
      <button
        className="ui-quiet thread-fold"
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => {
          setVisited(true);
          setOpen(!open);
        }}
      >
        {tools && <Layers size={15} aria-hidden="true" />}
        {label}
        <ChevronRight className="work-chevron" size={14} aria-hidden="true" />
      </button>
      <Collapse id={id} open={open}>
        {visited && children}
      </Collapse>
    </div>
  );
}

function ProactiveSteps({
  client,
  session,
  seq,
  renderEntry,
}: {
  client: ApiClient;
  session: string;
  seq: number;
  renderEntry: (entry: TimelineEntry, index: number) => ReactNode;
}) {
  const { t } = useTranslation("chat");
  const trace = useQuery({
    queryKey: ["proactive-trace", session, seq],
    queryFn: () => client.proactiveTrace(session, seq),
    staleTime: Infinity,
    retry: false,
  });
  if (trace.isPending) return <LoadingBar label={t("proactive.loading")} />;
  if (trace.isError)
    return (
      <button
        type="button"
        className="ui-quiet"
        onClick={() => void trace.refetch()}
      >
        {t("proactive.retry")}
      </button>
    );
  return (
    <div className="thread-steps">
      {trace.data.map((event, index) => (
        <section className="thread-trace" key={index}>
          <header>
            <strong>{event.title}</strong>
            <span>{event.kind || event.source}</span>
            {event.importance != null && (
              <span>
                {t("proactive.importance", { level: event.importance })}
              </span>
            )}
            {event.failed && (
              <span className="text-[var(--danger)]">
                {t("timeline.failed")}
              </span>
            )}
          </header>
          {!event.steps.length && <small>{t("proactive.unavailable")}</small>}
          {event.steps.map((step, i) => (
            <div key={i} className="thread-trace-step">
              <div>
                {step.at && (
                  <time dateTime={step.at} title={formatDateTime(step.at)}>
                    {formatTime(step.at)}
                  </time>
                )}
                <strong>
                  {t(`proactive.stages.${step.stage}`, {
                    defaultValue: step.stage,
                  })}
                </strong>
                {step.detail &&
                  step.detail !== event.title &&
                  step.detail !== event.steps[i - 1]?.detail && (
                    <span>{step.detail}</span>
                  )}
              </div>
              {step.messages?.length ? (
                <div className="thread-steps">
                  {buildTimeline(step.messages).map((entry, n) =>
                    entry.kind === "tools"
                      ? entry.items.map((item, j) => (
                          <ToolCallRow key={j} item={item} />
                        ))
                      : renderEntry(entry, n),
                  )}
                </div>
              ) : null}
            </div>
          ))}
        </section>
      ))}
    </div>
  );
}

function HelpImage({
  client,
  id,
  text,
}: {
  client: ApiClient;
  id: string;
  text: string;
}) {
  const image = useQuery({
    queryKey: ["help-menu-image", id],
    queryFn: () => client.helpMenuImage(id),
    staleTime: Infinity,
    retry: false,
  });
  const url = useImageUrl(image.data);
  return url ? (
    <img src={url} alt={text} loading="lazy" />
  ) : (
    <span className="whitespace-pre-wrap">{text}</span>
  );
}

/** A plugin's picture (shown inline) or file (downloaded on click), with its caption. */
function PluginMedia({
  client,
  media,
}: {
  client: ApiClient;
  media: ChatMedia;
}) {
  const { t } = useTranslation("chat");
  const image = useQuery({
    queryKey: ["chat-media", media.id],
    queryFn: () => client.chatMedia(media.id),
    enabled: media.kind === "image",
    staleTime: Infinity,
    retry: false,
  });
  const url = useImageUrl(image.data);
  const [failed, setFailed] = useState(false);
  async function download() {
    try {
      const href = URL.createObjectURL(await client.chatMedia(media.id));
      const link = document.createElement("a");
      link.href = href;
      link.download = media.name;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(href), 1000);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }
  const missing = failed || image.isError;
  return (
    <div className="thread-media">
      {media.caption && (
        <span className="whitespace-pre-wrap">{media.caption}</span>
      )}
      {media.kind === "image" ? (
        url && (
          <img src={url} alt={media.caption || media.name} loading="lazy" />
        )
      ) : (
        <button
          type="button"
          className="ui-control thread-media-file"
          aria-label={t("media.download", { name: media.name })}
          onClick={() => void download()}
        >
          <Download size={16} aria-hidden="true" />
          <span>{media.name}</span>
          <small>{formatBytes(media.size)}</small>
        </button>
      )}
      {missing && (
        <small role="status">
          {t("media.unavailable", { name: media.name })}
        </small>
      )}
    </div>
  );
}

export function MessageTimeline({
  client,
  session,
  history,
}: {
  client: ApiClient;
  session: string;
  history: HistoryMessage[];
}) {
  const { t } = useTranslation("chat");
  function renderEntry(entry: TimelineEntry, index: number): ReactNode {
    if (entry.kind === "tools") {
      const key = "tools-" + (entry.seq ?? entry.items[0].call.id);
      if (entry.items.length === 1)
        return <ToolCallRow key={key} item={entry.items[0]} />;
      return (
        <TimelineFold
          key={key}
          tools
          label={t("tools.count", { count: entry.items.length })}
        >
          <div className="thread-tool-list">
            {entry.items.map((item) => (
              <ToolCallRow key={item.call.id} item={item} />
            ))}
          </div>
        </TimelineFold>
      );
    }
    const message = entry.message;
    const trace = message._proactive_trace;
    const text =
      (entry.kind === "user"
        ? (message._display_content ??
          message._original_content ??
          message.content?.split("\n<context")[0])
        : message.content) ?? "";
    const elapsed =
      message._elapsed_seconds === undefined
        ? null
        : t("timeline.elapsed", {
            time: elapsedTime(message._elapsed_seconds),
          });
    return (
      <article
        key={
          message._client_ids?.[0] ??
          message._stream_id ??
          message._seq ??
          index
        }
        className="thread-message"
        data-author={entry.kind}
      >
        {entry.kind === "user" && message._attachments?.length ? (
          <ChatAttachments
            client={client}
            session={session}
            files={message._attachments}
          />
        ) : null}
        {trace && message._seq !== undefined ? (
          <TimelineFold
            label={
              trace.elapsed_seconds == null
                ? t("proactive.origin")
                : t("proactive.elapsed", {
                    time: elapsedTime(trace.elapsed_seconds),
                  })
            }
          >
            <ProactiveSteps
              client={client}
              session={session}
              seq={message._seq}
              renderEntry={renderEntry}
            />
          </TimelineFold>
        ) : (
          elapsed &&
          (entry.kind === "assistant" && entry.steps?.length ? (
            <TimelineFold label={elapsed}>
              <div className="thread-steps">{entry.steps.map(renderEntry)}</div>
            </TimelineFold>
          ) : (
            <small>{elapsed}</small>
          ))
        )}
        {message._turn_status === "failed" && (
          <small className="text-[var(--danger)]">{t("timeline.failed")}</small>
        )}
        {message._media ? (
          <PluginMedia client={client} media={message._media} />
        ) : message._help_image ? (
          <HelpImage
            key={message._help_image}
            client={client}
            id={message._help_image}
            text={text}
          />
        ) : text ? (
          <Suspense
            fallback={<span className="whitespace-pre-wrap">{text}</span>}
          >
            <MessageBody client={client} text={text} />
          </Suspense>
        ) : null}
        {"sendFailed" in message && message.sendFailed === true && (
          <small role="status">{t("timeline.sendFailed")}</small>
        )}
      </article>
    );
  }
  return (
    <div className="thread-timeline">
      {buildTimeline(history).map(renderEntry)}
    </div>
  );
}
