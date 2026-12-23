import { useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Pencil } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { HistoryMessage } from "../../api/types";
import { messageCopyText, messageText } from "../../lib/timeline";
import { IconButton } from "../../ui/workspace";
import { CopyButton } from "./CopyButton";

export interface VersionActions {
  busy?: boolean;
  onEditStart?: () => void;
  onVersionChange?: (
    seq: number,
    change: { text: string } | { target: number },
  ) => Promise<boolean>;
}

export function MessageActions({
  message,
  busy,
  onEditStart,
  onVersionChange,
}: VersionActions & { message: HistoryMessage }) {
  const { t } = useTranslation("chat");
  const [draft, setDraft] = useState<string | null>(null);
  const actions = useRef<HTMLDivElement>(null);
  const seq = message._seq;
  const versions = message._versions ?? [];
  const index = seq === undefined ? -1 : versions.indexOf(seq);
  const disabled = busy || !message._editable;
  const copy = messageCopyText(message);
  const editable =
    onVersionChange && seq !== undefined && message._editable !== undefined;

  function close() {
    setDraft(null);
    requestAnimationFrame(() =>
      actions.current
        ?.querySelector<HTMLButtonElement>(".thread-edit")
        ?.focus({ preventScroll: true }),
    );
  }

  if (draft !== null && editable) {
    const text = draft.trim();
    const command =
      text.startsWith("/") || /^(stop|cancel|停|取消)$/i.test(text); // i18n: ok
    return (
      <form
        className="thread-editor"
        onSubmit={async (event) => {
          event.preventDefault();
          if (
            !disabled &&
            text &&
            !command &&
            (await onVersionChange(seq, { text }))
          )
            close();
        }}
      >
        <textarea
          autoFocus
          aria-label={t("timeline.editMessage")}
          value={draft}
          maxLength={32000}
          rows={Math.min(12, Math.max(3, draft.split("\n").length))}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing) return;
            if (event.key === "Escape") close();
            if (event.key === "Enter" && (event.ctrlKey || event.metaKey))
              event.currentTarget.form?.requestSubmit();
          }}
        />
        {command && <small role="alert">{t("timeline.noCommands")}</small>}
        <div>
          <button type="button" className="ui-quiet" onClick={close}>
            {t("timeline.cancelEdit")}
          </button>
          <button
            type="submit"
            className="ui-control"
            disabled={disabled || !text || command}
          >
            {t("timeline.sendEdit")}
          </button>
        </div>
      </form>
    );
  }

  return (
    <div ref={actions} className="thread-actions">
      <div className="thread-hover-actions">
        {copy && <CopyButton text={copy} label={t("timeline.copyMessage")} />}
        {editable && (
          <IconButton
            className="thread-edit"
            label={t("timeline.editMessage")}
            disabled={disabled}
            onClick={() => {
              onEditStart?.();
              setDraft(messageText(message));
            }}
          >
            <Pencil size={14} />
          </IconButton>
        )}
      </div>
      {editable && index >= 0 && versions.length > 1 && (
        <div className="thread-versions">
          <IconButton
            disabled={disabled || index === 0}
            label={t("timeline.previousVersion")}
            onClick={() =>
              void onVersionChange(seq, { target: versions[index - 1] })
            }
          >
            <ChevronLeft size={16} />
          </IconButton>
          <span
            role="status"
            tabIndex={-1}
            aria-label={t("timeline.version", {
              current: index + 1,
              total: versions.length,
            })}
          >
            <strong aria-current="true">{index + 1}</strong> / {versions.length}
          </span>
          <IconButton
            disabled={disabled || index === versions.length - 1}
            label={t("timeline.nextVersion")}
            onClick={() =>
              void onVersionChange(seq, { target: versions[index + 1] })
            }
          >
            <ChevronRight size={16} />
          </IconButton>
        </div>
      )}
    </div>
  );
}
