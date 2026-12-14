import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Images, Upload } from "lucide-react";
import type { PageProps } from "../../../pages/common";
import type { MemeCategory } from "../../../api/types";
import { ActionDialog } from "../../../ui/workspace";
import { PageNavigation } from "../../../ui/PageNavigation";
import { LibraryFilters, LibraryToolbar } from "../LibraryToolbar";
import { EmptyState } from "../../../ui/EmptyState";
import { LoadingBar } from "../../../components/LoadingBar";
import { MemeTile } from "./MemeTile";
export type GalleryProps = PageProps & { categories: MemeCategory[] };
export function MemeGallery({ client, act, categories }: GalleryProps) {
  const { t } = useTranslation("memes");
  const [category, setCategory] = useState(""),
    [text, setText] = useState(""),
    [query, setQuery] = useState(""),
    [page, setPage] = useState(1);
  const listing = useQuery({
    queryKey: ["memes", category, query, page],
    queryFn: () => client.memes(category, query, page, 24),
    refetchInterval: 15000,
  });
  const data = listing.data;
  return (
    <div className="library-browser">
      <LibraryToolbar
        selector={
          <ChoiceMenu
            label={t("library.category")}
            value={category}
            options={[
              { value: "", label: t("library.all") },
              ...categories.map(({ name }) => ({
                value: name,
                label: `${name} (${data?.counts[name] ?? 0})`,
              })),
            ]}
            onChange={(value) => {
              setCategory(value);
              setPage(1);
            }}
          />
        }
        action={
          <UploadMeme client={client} act={act} categories={categories} />
        }
        search={{
          value: text,
          onChange: (e) => setText(e.target.value),
          "aria-label": t("search.label"),
          placeholder: t("search.placeholder"),
        }}
        onSearch={(value) => {
          setQuery(value);
          setPage(1);
        }}
      />
      {listing.isPending && <LoadingBar label={t("library.title")} />}
      {listing.error && (
        <p role="alert">{t("loadFailed", { error: listing.error.message })}</p>
      )}
      {data && (
        <>
          <LibraryFilters
            summary={
              <>
                {t("library.usage", {
                  count: data.count,
                  capacity: data.capacity,
                })}{" "}
                ·{" "}
                {data.index.model
                  ? t("library.indexed", {
                      indexed: data.index.indexed,
                      pending: data.index.pending,
                    })
                  : t("library.noEmbedding")}
              </>
            }
          />
          {data.items.length ? (
            <div className="sticker-gallery">
              {data.items.map((row) => (
                <MemeTile
                  key={row.id}
                  row={row}
                  client={client}
                  act={act}
                  categories={categories}
                />
              ))}
            </div>
          ) : (
            <EmptyState
              icon={Images}
              text={t(category || query ? "noMatch" : "empty")}
            />
          )}
          <PageNavigation
            label={t("pages")}
            page={data.page}
            total={data.total}
            pageSize={24}
            loading={listing.isFetching}
            onChange={setPage}
          />
        </>
      )}
    </div>
  );
}
function UploadMeme({ client, act, categories }: GalleryProps) {
  const { t } = useTranslation(["memes", "common"]);
  const [category, setCategory] = useState("");
  const [open, setOpen] = useState(false),
    [busy, setBusy] = useState(false);
  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget),
      file = data.get("image");
    if (busy || !(file instanceof File) || !file.size) return;
    setBusy(true);
    try {
      await act(async () => {
        await client.uploadMeme(
          file,
          String(data.get("category") ?? ""),
          String(data.get("description") ?? "").trim(),
        );
        setOpen(false);
      }, t("uploaded"));
    } finally {
      setBusy(false);
    }
  }
  return (
    <ActionDialog
      open={open}
      onOpenChange={(next) => {
        if (!busy) {
          setOpen(next);
          if (next) setCategory("");
        }
      }}
      title={t("upload.title")}
      closeLabel={t("common:close")}
      trigger={
        <button
          type="button"
          className="primary library-upload"
          title={t("upload.submit")}
          aria-label={t("upload.submit")}
        >
          <Upload size={16} />
          <span>{t("upload.submit")}</span>
        </button>
      }
    >
      <form className="sticker-upload" onSubmit={submit}>
        <label>
          {t("upload.image")}
          <input
            required
            name="image"
            type="file"
            accept="image/png,image/jpeg,image/gif,image/webp"
          />
        </label>
        <label>
          {t("upload.category")}
          <ChoiceMenu
            label={t("upload.category")}
            value={category}
            onChange={setCategory}
            options={[
              { value: "", label: t("upload.auto") },
              ...categories.map(({ name }) => ({ value: name, label: name })),
            ]}
          />
          <input type="hidden" name="category" hidden value={category} />
        </label>
        <label>
          {t("upload.description")}
          <input
            name="description"
            maxLength={300}
            placeholder={t("upload.descriptionPlaceholder")}
          />
        </label>
        <button disabled={busy} className="primary">
          {t("upload.submit")}
        </button>
      </form>
    </ActionDialog>
  );
}
