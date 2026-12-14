import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Download, Trash2, ChevronDown } from "lucide-react";
import type { PageProps } from "../../../pages/common";
import type { KnowledgeDocument } from "../../../api/types";
import { PageNavigation, PAGE_SIZE } from "../../../ui/PageNavigation";
import { IconButton, ActionDialog } from "../../../ui/workspace";
import { currentLocale } from "../../../i18n";
import { LoadingBar } from "../../../components/LoadingBar";
export function formatBytes(bytes: number) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
  return (bytes / 1024 / 1024).toFixed(1) + " MB";
}
export function KnowledgeDocumentRow({
  client,
  act,
  row,
  library,
}: PageProps & { row: KnowledgeDocument; library: string }) {
  const { t } = useTranslation("knowledge");
  const [expanded, expand] = useState(false),
    [confirm, setConfirm] = useState(false),
    [busy, setBusy] = useState(false),
    [page, setPage] = useState(1);
  const chunks = useQuery({
    queryKey: ["knowledge-document", library, row.id, page],
    queryFn: () =>
      client.knowledgeDocument(
        row.id,
        (page - 1) * PAGE_SIZE,
        PAGE_SIZE,
        library,
      ),
    enabled: expanded,
  });
  async function download() {
    const url = URL.createObjectURL(
      await client.knowledgeFile(row.id, library),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = row.filename;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return (
    <li className="ui-record">
      <div className="library-doc-row">
        <button
          className="library-summary"
          aria-expanded={expanded}
          onClick={() => expand(!expanded)}
        >
          <span>
            <strong>{row.title}</strong>
            <small>
              {[
                row.id,
                row.filename,
                formatBytes(row.bytes),
                t("chunks", { count: row.chunks }),
                t(`sources.${row.source}`, { defaultValue: row.source }),
                new Date(row.created * 1000).toLocaleDateString(
                  currentLocale(),
                ),
              ].join(" · ")}
            </small>
          </span>
          <ChevronDown size={14} />
        </button>
        <IconButton
          label={t("download", { title: row.title })}
          onClick={() => void act(download, "")}
        >
          <Download size={16} />
        </IconButton>
        <ActionDialog
          title={t("delete", { title: row.title })}
          closeLabel={t("cancel")}
          open={confirm}
          onOpenChange={(next) => {
            if (!busy) setConfirm(next);
          }}
          trigger={
            <button
              className="work-icon"
              aria-label={t("delete", { title: row.title })}
              title={t("delete", { title: row.title })}
            >
              <Trash2 size={16} />
            </button>
          }
        >
          <button
            disabled={busy}
            className="danger"
            onClick={() => {
              setBusy(true);
              void act(async () => {
                await client.deleteKnowledge(row.id, library);
                setConfirm(false);
              }, t("deleted")).finally(() => setBusy(false));
            }}
          >
            {t("confirmDelete")}
          </button>
        </ActionDialog>
      </div>
      {expanded && (
        <div className="library-evidence">
          {chunks.isPending && (
            <LoadingBar label={t("chunks", { count: row.chunks })} />
          )}
          {chunks.error && (
            <p role="alert">
              {t("chunksFailed", { error: chunks.error.message })}
            </p>
          )}
          {chunks.data?.items.map((chunk) => (
            <article key={chunk.seq} className="library-passage ui-record">
              <small>
                #{chunk.seq} {chunk.label}
              </small>
              <p>{chunk.text}</p>
            </article>
          ))}
          <PageNavigation
            label={t("chunkPages", { id: row.id })}
            page={page}
            total={row.chunks}
            loading={chunks.isFetching}
            onChange={setPage}
          />
        </div>
      )}
    </li>
  );
}
