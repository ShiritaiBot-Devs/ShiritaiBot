import { LibraryMenu } from "../LibraryMenu";
import { type ReactNode, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Files, Search } from "lucide-react";
import type { PageProps } from "../../../pages/common";
import { PageNavigation, PAGE_SIZE } from "../../../ui/PageNavigation";
import { EmptyState } from "../../../ui/EmptyState";
import { LibraryFilters, LibraryToolbar } from "../LibraryToolbar";
import { SegmentedControl } from "../../../ui/SegmentedControl";
import { KnowledgeDocumentRow, formatBytes } from "./KnowledgeDocumentRow";
import { UploadDocuments } from "./UploadDocuments";
import { LoadingBar } from "../../../components/LoadingBar";

export function KnowledgeBrowser({
  limit,
  ...props
}: PageProps & { limit: number }) {
  const { t } = useTranslation("knowledge");
  const [selected, select] = useState("default");
  const libraries = useQuery({
    queryKey: ["knowledge-libraries"],
    queryFn: () => props.client.knowledgeLibraries(),
  });
  const options = libraries.data?.length
    ? libraries.data
    : [{ id: "default", name: t("defaultLibrary") }];
  const library = options.some((row) => row.id === selected)
    ? selected
    : options[0].id;
  return (
    <div className="library-browser">
      {libraries.error && (
        <p role="alert">
          {t("libraries.loadFailed", { error: libraries.error.message })}
        </p>
      )}
      <KnowledgeResults
        key={library}
        library={library}
        selector={
          <LibraryMenu
            kind="knowledge"
            label={t("libraries.title")}
            value={library}
            options={options.map(({ id, name }) => ({
              value: id,
              label: name,
            }))}
            onChange={select}
          />
        }
        action={
          <UploadDocuments
            key={library}
            library={library}
            limit={limit}
            {...props}
          />
        }
        {...props}
      />
    </div>
  );
}
function KnowledgeResults({
  client,
  act,
  library,
  selector,
  action,
}: PageProps & { library: string; selector: ReactNode; action: ReactNode }) {
  const { t } = useTranslation("knowledge");
  const [mode, setMode] = useState<"documents" | "passages">("documents");
  const [text, setText] = useState(""),
    [query, setQuery] = useState(""),
    [page, setPage] = useState(1);
  const documents = mode === "documents";
  const listing = useQuery({
    queryKey: ["knowledge", library, query, page],
    queryFn: () => client.knowledge(query, page, PAGE_SIZE, library),
    enabled: documents,
    refetchInterval: documents ? 15000 : false,
  });
  const search = useQuery({
    queryKey: ["knowledge-search", library, query],
    queryFn: () => client.knowledgeSearch(query, library),
    enabled: !documents && !!query,
  });
  const data = listing.data;
  return (
    <>
      <LibraryToolbar
        selector={selector}
        action={action}
        search={{
          "aria-label": t(documents ? "filter.label" : "search.label"),
          placeholder: t(
            documents ? "filter.placeholder" : "search.placeholder",
          ),
          maxLength: documents ? undefined : 500,
          value: text,
          onChange: (e) => setText(e.target.value),
        }}
        onSearch={(value) => {
          setQuery(value);
          setPage(1);
        }}
      />
      <LibraryFilters
        summary={
          documents &&
          data && (
            <>
              {t("documents.summary", {
                documents: t("documents.count", { count: data.documents }),
                chunks: t("chunks", { count: data.chunks }),
                size: formatBytes(data.bytes),
              })}{" "}
              ·{" "}
              {data.index.model
                ? t("documents.indexed", {
                    indexed: data.index.indexed,
                    pending: data.index.pending,
                  })
                : t("documents.noEmbedding")}
            </>
          )
        }
      >
        <SegmentedControl
          value={mode}
          label={t("documents.title")}
          options={[
            { value: "documents", label: t("documents.title") },
            { value: "passages", label: t("search.label") },
          ]}
          onChange={(value) => {
            setMode(value);
            setPage(1);
            setQuery("");
            setText("");
          }}
        />
      </LibraryFilters>
      {documents ? (
        <>
          {listing.isPending && <LoadingBar label={t("documents.title")} />}
          {listing.error && (
            <p role="alert">
              {t("documents.loadFailed", { error: listing.error.message })}
            </p>
          )}
          {data && (
            <>
              {data.items.length ? (
                <ul className="library-results">
                  {data.items.map((row) => (
                    <KnowledgeDocumentRow
                      key={row.id}
                      row={row}
                      client={client}
                      act={act}
                      library={library}
                    />
                  ))}
                </ul>
              ) : (
                <EmptyState
                  icon={Files}
                  text={t(query ? "documents.noMatch" : "documents.empty")}
                />
              )}
              <PageNavigation
                label={t("documents.pages")}
                page={data.page}
                total={data.total}
                loading={listing.isFetching}
                onChange={setPage}
              />
            </>
          )}
        </>
      ) : (
        <>
          {search.isFetching && <LoadingBar label={t("search.label")} />}
          {search.error && (
            <p role="alert">
              {t("search.failed", { error: search.error.message })}
            </p>
          )}
          {search.data?.map((hit) => (
            <article
              className="library-passage ui-record"
              key={hit.document + "#" + hit.seq}
            >
              <strong>{hit.title}</strong>
              <small>
                {[
                  hit.label,
                  hit.document + "#" + hit.seq,
                  t(`matches.${hit.match}`),
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </small>
              <p>{hit.text}</p>
            </article>
          ))}
          {!query && (
            <EmptyState icon={Search} text={t("search.placeholder")} />
          )}
          {search.data?.length === 0 && (
            <EmptyState icon={Search} text={t("search.empty")} />
          )}
        </>
      )}
    </>
  );
}
