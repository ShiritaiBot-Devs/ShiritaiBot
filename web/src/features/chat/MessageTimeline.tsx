import {
  lazy,
  Suspense,
  useId,
  useState,
  useEffect,
  type ReactNode,
} from "react";
import { ChevronRight, Layers } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../../api/client";
import type { HistoryMessage } from "../../api/types";
import { buildTimeline, type TimelineEntry } from "../../lib/timeline";
import { Collapse } from "../../ui/Collapse";
import { ToolCallRow } from "./ToolCallRow";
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
  const [url, setUrl] = useState("");
  useEffect(() => {
    if (!image.data) return;
    const next = URL.createObjectURL(image.data);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [image.data]);
  return url ? (
    <img src={url} alt={text} loading="lazy" />
  ) : (
    <span className="whitespace-pre-wrap">{text}</span>
  );
}

export function MessageTimeline({
  client,
  history,
}: {
  client: ApiClient;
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
    const text =
      (entry.kind === "user"
        ? (message._original_content ?? message.content?.split("\n<context")[0])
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
        {elapsed &&
          (entry.kind === "assistant" && entry.steps?.length ? (
            <TimelineFold label={elapsed}>
              <div className="thread-steps">{entry.steps.map(renderEntry)}</div>
            </TimelineFold>
          ) : (
            <small>{elapsed}</small>
          ))}
        {message._turn_status === "failed" && (
          <small className="text-[var(--danger)]">{t("timeline.failed")}</small>
        )}
        {message._help_image ? (
          <HelpImage
            key={message._help_image}
            client={client}
            id={message._help_image}
            text={text}
          />
        ) : (
          <Suspense
            fallback={<span className="whitespace-pre-wrap">{text}</span>}
          >
            <MessageBody client={client} text={text} />
          </Suspense>
        )}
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
