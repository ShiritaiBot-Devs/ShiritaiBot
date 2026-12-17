import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { LoaderCircle, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../../api/client";
import type { ChatAttachmentRef } from "../../api/types";
import { IconButton } from "../../ui/workspace";
import { useImageUrl } from "./useImageUrl";
import "./chat-attachments.css";

const fileTypes = new Map([
  ["pdf", "#e1373e"],
  ["ppt", "#e1373e"],
  ["pptx", "#e1373e"],
  ["doc", "#526cfa"],
  ["docx", "#526cfa"],
  ["csv", "#38a852"],
  ["xls", "#38a852"],
  ["xlsx", "#38a852"],
  ["txt", "#f6b900"],
  ["md", "#14afa6"],
  ["json", "#fd720a"],
]);

function FileIcon({ extension }: { extension: string }) {
  const color = fileTypes.get(extension);
  return (
    <svg width="11" height="13" viewBox="0 0 11 13" aria-hidden="true">
      <path
        fill={color ?? "#9499a8"}
        d="M1.5 0H7l4 4v7.5A1.5 1.5 0 0 1 9.5 13h-8A1.5 1.5 0 0 1 0 11.5v-10A1.5 1.5 0 0 1 1.5 0Z"
      />
      <path fill="white" opacity=".48" d="M7 0v3a1 1 0 0 0 1 1h3Z" />
      <path stroke="white" opacity=".9" d="M2.5 7.5h6m-6 2h4" />
    </svg>
  );
}

function FileLabel({
  name,
  pending = false,
}: {
  name: string;
  pending?: boolean;
}) {
  const { t } = useTranslation("composer");
  const extension = /\.([a-z0-9]{1,10})$/i.exec(name);
  // Keep the version or sequence number next to the extension when the stem is clipped.
  const stem = name.slice(0, extension?.index);
  const split = Array.from(stem).slice(0, -3).join("").length;
  return (
    <span className="thread-attachment-file">
      {pending ? (
        <LoaderCircle
          className="thread-attachment-loader"
          size={12}
          role="status"
          aria-label={t("uploading")}
        />
      ) : (
        <FileIcon extension={extension?.[1].toLowerCase() ?? ""} />
      )}
      <bdi className="thread-attachment-name" dir="ltr">
        <span>{name.slice(0, split)}</span>
        <span>{name.slice(split)}</span>
      </bdi>
    </span>
  );
}

interface AttachmentSource {
  client: ApiClient;
  session: string;
}

function ImageThumbnail({
  client,
  session,
  file,
}: AttachmentSource & { file: ChatAttachmentRef }) {
  const { t } = useTranslation("common");
  const preview = useRef<HTMLSpanElement>(null);
  const [visible, setVisible] = useState(false);
  const [failed, setFailed] = useState(false);
  // Avoid decoding every picture in a long conversation when opening it at the end.
  useEffect(() => {
    if (!preview.current) return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin: "160px" },
    );
    observer.observe(preview.current);
    return () => observer.disconnect();
  }, []);
  const image = useQuery({
    queryKey: ["chat-thumbnail", session, file.id],
    queryFn: () => client.chatAttachmentThumbnail(session, file.id),
    enabled: visible,
    staleTime: Infinity,
    retry: false,
  });
  const url = useImageUrl(image.data);
  if (image.isError || failed) return <FileLabel name={file.name} />;
  return (
    <span className="thread-attachment-preview" ref={preview}>
      {url ? (
        <img src={url} alt={file.name} onError={() => setFailed(true)} />
      ) : (
        <LoaderCircle
          className="thread-attachment-loader"
          size={12}
          role="status"
          aria-label={t("loading")}
        />
      )}
    </span>
  );
}

export function ChatAttachments({
  client,
  session,
  files,
  pending = [],
  onRemove,
}: AttachmentSource & {
  files: ChatAttachmentRef[];
  pending?: File[];
  onRemove?: (id: string) => void;
}) {
  const { t } = useTranslation("composer");
  if (!files.length && !pending.length) return null;
  return (
    <ul className="thread-attachments" aria-label={t("attachments")}>
      {files.map((file, index) => (
        <li key={onRemove ? file.id : file.id + "-" + index} title={file.name}>
          {/\.(png|jpe?g|jfif|gif|webp|bmp)$/i.test(file.name) ? (
            <ImageThumbnail client={client} session={session} file={file} />
          ) : (
            <FileLabel name={file.name} />
          )}
          {onRemove && (
            <IconButton
              className="thread-attachment-remove"
              label={t("removeAttachment", { name: file.name })}
              onClick={() => onRemove(file.id)}
            >
              <X size={10} strokeWidth={2.5} aria-hidden="true" />
            </IconButton>
          )}
        </li>
      ))}
      {pending.map((file, index) => (
        <li key={"pending-" + index} title={file.name} aria-busy="true">
          <FileLabel name={file.name} pending />
        </li>
      ))}
    </ul>
  );
}
