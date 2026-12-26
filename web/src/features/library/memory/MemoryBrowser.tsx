import { LibraryMenu } from "../LibraryMenu";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { BookOpen, ChevronDown } from "lucide-react";
import type { ApiClient } from "../../../api/client";
import type { MemoryKind } from "../../../api/types";
import { LibraryFilters, LibraryToolbar } from "../LibraryToolbar";
import { EmptyState } from "../../../ui/EmptyState";
import { SegmentedControl } from "../../../ui/SegmentedControl";
import { PageNavigation, PAGE_SIZE } from "../../../ui/PageNavigation";
import { LoadingBar } from "../../../components/LoadingBar";
import { MemoryEvidence } from "./MemoryEvidence";
const kinds = ["all", "entity", "fact", "event", "conflict"] as const;

export function MemoryBrowser({ client }: { client: ApiClient }) {
  const { t } = useTranslation("memory");
  const [selected, setProfile] = useState("default");
  const [kind, setKind] = useState<MemoryKind | "all">("all");
  const [text, setText] = useState(""),
    [query, setQuery] = useState("");
  const [page, setPage] = useState(1),
    [open, setOpen] = useState("");
  const profiles = useQuery({
    queryKey: ["memory-profiles"],
    queryFn: () => client.memoryProfiles(),
  });
  const profile = profiles.data?.some((row) => row.id === selected)
    ? selected
    : "default";
  const filter = kind === "all" ? "" : kind;
  const listing = useQuery({
    queryKey: ["memory", profile, filter, query, page],
    queryFn: () => client.memoriesPage(filter, query, page, PAGE_SIZE, profile),
    refetchInterval: 10000,
  });
  function reset() {
    setPage(1);
    setOpen("");
  }
  return (
    <div className="library-browser">
      <LibraryToolbar
        search={{
          "aria-label": t("search.label"),
          placeholder: t("search.placeholder"),
          value: text,
          onChange: (e) => setText(e.target.value),
        }}
        onSearch={(value) => {
          reset();
          setQuery(value);
        }}
        selector={
          <LibraryMenu
            kind="memory"
            label={t("browse.store")}
            value={profile}
            options={(profiles.data?.length
              ? profiles.data
              : [{ id: "default", name: t("profiles.default") }]
            ).map(({ id, name }) => ({ value: id, label: name }))}
            onChange={(value) => {
              reset();
              setProfile(value);
            }}
          />
        }
      />
      <LibraryFilters>
        <SegmentedControl
          value={kind}
          label={t("browse.kind")}
          options={kinds.map((value) => ({
            value,
            label: t(`kinds.${value}`),
          }))}
          onChange={(next) => {
            reset();
            setKind(next);
          }}
        />
      </LibraryFilters>
      {(profiles.error || listing.error) && (
        <p role="alert">
          {t("loadFailed", {
            error: (profiles.error ?? listing.error)?.message,
          })}
        </p>
      )}
      {listing.isPending && <LoadingBar label={t("loading")} />}
      {!!listing.data?.items.length && (
        <ul className="library-results">
          {listing.data?.items.map((row) => (
            <li key={row.id} className="ui-record">
              <button
                className="library-summary"
                aria-expanded={open === row.id}
                onClick={() => setOpen(open === row.id ? "" : row.id)}
              >
                <span>
                  <strong>{row.text}</strong>
                  <small>
                    {row.id} ·{" "}
                    {t(`status.${row.status}`, { defaultValue: row.status })}
                  </small>
                </span>
                <ChevronDown size={16} />
              </button>
              {open === row.id && (
                <MemoryEvidence client={client} profile={profile} id={row.id} />
              )}
            </li>
          ))}
        </ul>
      )}
      {listing.isSuccess && !listing.data.items.length && (
        <EmptyState
          icon={BookOpen}
          text={t(query || filter ? "noMatch" : "empty")}
        />
      )}
      {listing.data && (
        <PageNavigation
          label={t("pages")}
          page={listing.data.page}
          total={listing.data.total}
          loading={listing.isFetching}
          onChange={(next) => {
            setOpen("");
            setPage(next);
          }}
        />
      )}
    </div>
  );
}
