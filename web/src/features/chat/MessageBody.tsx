import { memo, useState, type ComponentProps } from "react";
import { Download } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import ReactMarkdown, { type ExtraProps } from "react-markdown";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../../api/client";
import { chatMarkupPlugins } from "../../lib/chatMarkup";
import { MemeImage } from "../../components/MemeImage";
import type { ChatMedia, HistoryMessage } from "../../api/types";
import { messageText } from "../../lib/timeline";
import { formatBytes } from "../library/knowledge/KnowledgeDocumentRow";
import { useImageUrl } from "./useImageUrl";
import { CopyButton } from "./CopyButton";
import { DiffCode } from "./DiffCode";
import { HighlightedCode } from "./HighlightedCode";

function MarkdownCodeBlock({
  node,
  children,
}: ComponentProps<"pre"> & ExtraProps) {
  const { t } = useTranslation("chat");
  const code = node?.children[0];
  if (code?.type !== "element" || code.tagName !== "code")
    return <pre>{children}</pre>;
  const text = code.children
    .map((part) => (part.type === "text" ? part.value : ""))
    .join("")
    .replace(/\n$/, "");
  const classes = code.properties.className;
  const language = Array.isArray(classes)
    ? classes.find((value) => String(value).startsWith("language-"))
    : undefined;
  const label = language ? String(language).slice(9) : "";
  return (
    <div className="thread-code">
      <div className="thread-code-head">
        <span>{label || t("timeline.code")}</span>
        <CopyButton text={text} label={t("timeline.copyCode")} />
      </div>
      {/^(diff|patch)$/i.test(label) ? (
        <DiffCode patch={text} />
      ) : (
        <pre tabIndex={0}>
          <HighlightedCode source={text} label={label} />
        </pre>
      )}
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

export default memo(function MessageBody({
  client,
  message,
}: {
  client: ApiClient;
  message: HistoryMessage;
}) {
  const text = messageText(message);
  const { t } = useTranslation(["chat", "common"]);
  if (message._media)
    return <PluginMedia client={client} media={message._media} />;
  if (message._help_image)
    return (
      <HelpImage
        key={message._help_image}
        client={client}
        id={message._help_image}
        text={text}
      />
    );
  return (
    <div className="thread-prose">
      <ReactMarkdown
        remarkPlugins={chatMarkupPlugins}
        components={{
          a: ({ children, href }) => (
            <a href={href} target="_blank" rel="noreferrer">
              {children}
            </a>
          ),
          img: ({ src, alt }) => {
            const id =
              typeof src === "string" &&
              /^\/api\/memes\/(\w{1,40})\/image$/.exec(src)?.[1];
            return id ? (
              <MemeImage client={client} id={id} />
            ) : (
              <img
                src={src}
                alt={alt || t("common:image")}
                loading="lazy"
                referrerPolicy="no-referrer"
              />
            );
          },
          table: ({ children }) => (
            <div className="overflow-x-auto">
              <table>{children}</table>
            </div>
          ),
          pre: MarkdownCodeBlock,
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
});
