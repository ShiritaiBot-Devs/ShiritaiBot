import { useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import {
  ChevronLeft,
  ChevronRight,
  Crosshair,
  Minus,
  Orbit,
  Plus,
  RefreshCw,
  Scan,
  X,
} from "lucide-react";
import type { ApiClient } from "../../../api/client";
import { LoadingBar } from "../../../components/LoadingBar";
import { LibraryMenu } from "../LibraryMenu";
import { EmptyState } from "../../../ui/EmptyState";
import { SectionHeader, StatusDot, Toolbar } from "../../../ui/primitives";
import { IconButton, Switch } from "../../../ui/workspace";
import { LibraryToolbar } from "../LibraryToolbar";
import { MemoryEvidence } from "./MemoryEvidence";
import { StarCanvas, type CameraControls } from "./StarCanvas";
import { colors, layout, lines } from "./starField";
import "./starMap.css";

export default function MemoryStarMap({ client }: { client: ApiClient }) {
  const { t, i18n } = useTranslation("memory");
  const [profile, setProfile] = useState("default");
  const [search, setSearch] = useState("");
  const [effects, setEffects] = useState(
    () => !matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  const controls = useRef<CameraControls>(null);
  const profiles = useQuery({
    queryKey: ["memory-profiles"],
    queryFn: () => client.memoryProfiles(),
  });
  const graph = useQuery({
    queryKey: ["memory-graph", profile],
    queryFn: () => client.memoryGraph(profile),
    refetchOnWindowFocus: false,
  });
  const [selection, select] = useState("");
  const [until, setUntil] = useState<number>();
  const data = graph.data;
  const times = useMemo(
    () =>
      [...new Set(data?.nodes.map((node) => node.time))].sort(
        (first, second) => first - second,
      ),
    [data],
  );
  const nodes = useMemo(
    () =>
      data?.nodes.filter((node) => until === undefined || node.time <= until) ??
      [],
    [data, until],
  );
  const query = search.trim().toLowerCase();
  const results = useMemo(
    () =>
      query
        ? nodes.filter((node) =>
            (node.id + " " + node.text).toLowerCase().includes(query),
          )
        : nodes,
    [nodes, query],
  );
  const matches = useMemo(
    () => (query ? new Set(results.map((node) => node.id)) : null),
    [results, query],
  );
  const selected = nodes.find((node) => node.id === selection);
  const positions = useMemo(
    () => (data?.nodes.length ? layout(data) : new Map()),
    [data],
  );
  function cycle(step: number) {
    if (!results.length) return;
    const current = results.findIndex((node) => node.id === selection);
    const index =
      current < 0
        ? step > 0
          ? 0
          : results.length - 1
        : (current + step + results.length) % results.length;
    select(results[index].id);
    controls.current?.focusStar(results[index].id);
  }
  function reset() {
    select("");
    setSearch("");
    setUntil(undefined);
    controls.current?.reset();
  }
  return (
    <div className="library-browser star-map">
      <LibraryToolbar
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
        search={{
          "aria-label": t("search.label"),
          value: search,
          placeholder: t("graph.search"),
          onChange: (event) => {
            setSearch(event.target.value);
            select("");
          },
        }}
        onSearch={(value) => {
          if (value) cycle(1);
        }}
        action={
          <>
            <IconButton
              label={t("graph.refresh")}
              disabled={graph.isFetching}
              onClick={() => {
                reset();
                void graph.refetch();
              }}
            >
              <RefreshCw size={16} />
            </IconButton>
            <span className="star-effects">
              {t("graph.effects")}
              <Switch
                label={t("graph.effects")}
                value={effects}
                onChange={setEffects}
              />
            </span>
          </>
        }
      />
      {(profiles.error || graph.error) && (
        <p role="alert">
          {t("loadFailed", { error: (profiles.error ?? graph.error)?.message })}
        </p>
      )}
      {graph.isPending && <LoadingBar label={t("loading")} />}
      {data &&
        (!data.nodes.length ? (
          <EmptyState icon={Orbit} text={t("empty")} />
        ) : (
          <>
            <Toolbar className="star-tools">
              <span className="star-result" aria-live="polite">
                {query && !results.length
                  ? t("noMatch")
                  : t(query ? "graph.matches" : "graph.stars", {
                      total: results.length,
                    })}
              </span>
              <IconButton
                label={t("graph.previous")}
                disabled={!results.length}
                onClick={() => cycle(-1)}
              >
                <ChevronLeft size={16} />
              </IconButton>
              <IconButton
                label={t("graph.next")}
                disabled={!results.length}
                onClick={() => cycle(1)}
              >
                <ChevronRight size={16} />
              </IconButton>
              <div className="star-camera">
                <IconButton
                  label={t("graph.out")}
                  onClick={() => controls.current?.zoom(0.8)}
                >
                  <Minus size={16} />
                </IconButton>
                <IconButton
                  label={t("graph.in")}
                  onClick={() => controls.current?.zoom(1.25)}
                >
                  <Plus size={16} />
                </IconButton>
                <IconButton
                  label={t("graph.reset")}
                  onClick={() => controls.current?.reset()}
                >
                  <Scan size={16} />
                </IconButton>
              </div>
            </Toolbar>
            <div className="star-field" data-effects={effects}>
              <StarCanvas
                key={profile}
                client={client}
                profile={profile}
                positions={positions}
                nodes={nodes}
                edges={data.edges}
                effects={effects}
                matches={matches}
                selected={selected?.id ?? ""}
                onSelect={select}
                controls={controls}
              />
              <div className="star-legend">
                {Object.entries(colors).map(([kind, color]) => (
                  <span key={kind}>
                    <i style={{ background: color }} />
                    {t(`kinds.${kind as keyof typeof colors}`)}
                  </span>
                ))}
              </div>
            </div>
            <Timeline
              times={times}
              until={until}
              onChange={(value) => {
                select("");
                setUntil(value);
                controls.current?.reset();
              }}
            />
            <Toolbar className="star-links">
              {Object.entries(lines).map(([kind, color]) => (
                <span key={kind}>
                  <i style={{ background: color }} />
                  {t(`graph.${kind as keyof typeof lines}`)}
                </span>
              ))}
              {data.truncated && (
                <StatusDot tone="warning">{t("graph.limited")}</StatusDot>
              )}
            </Toolbar>
            {selected && (
              <section className="star-detail" aria-live="polite">
                <SectionHeader
                  title={
                    <>
                      {t(`kinds.${selected.type}`)} · {selected.id}{" "}
                      <StatusDot>
                        {t(`status.${selected.status}`, {
                          defaultValue: selected.status,
                        })}
                      </StatusDot>
                    </>
                  }
                  actions={
                    <>
                      <IconButton
                        label={t("graph.focus")}
                        onClick={() => controls.current?.focusStar(selected.id)}
                      >
                        <Crosshair size={16} />
                      </IconButton>
                      <IconButton
                        label={t("collapse")}
                        onClick={() => select("")}
                      >
                        <X size={16} />
                      </IconButton>
                    </>
                  }
                />
                <div className="ui-record">
                  <strong>{selected.text}</strong>
                  <small>
                    {new Date(selected.time * 1000).toLocaleString(
                      i18n.language,
                    )}{" "}
                    ·{" "}
                    {t(
                      selected.type === "entity"
                        ? "graph.seen"
                        : "graph.evidence",
                      { total: selected.weight },
                    )}
                  </small>
                  <MemoryEvidence
                    client={client}
                    profile={profile}
                    id={selected.id}
                  />
                </div>
              </section>
            )}
          </>
        ))}
    </div>
  );
}

function Timeline({
  times,
  until,
  onChange,
}: {
  times: number[];
  until?: number;
  onChange: (value?: number) => void;
}) {
  const { t, i18n } = useTranslation("memory");
  const index =
    until === undefined ? times.length - 1 : Math.max(0, times.indexOf(until));
  const date = (stamp: number) =>
    new Date(stamp * 1000).toLocaleDateString(i18n.language);
  const text = t("graph.until", {
    date: new Date(times[index] * 1000).toLocaleString(i18n.language, {
      dateStyle: "short",
      timeStyle: "short",
    }),
  });
  return (
    <div className="star-timeline">
      <span>{date(times[0])}</span>
      <input
        type="range"
        min={0}
        max={times.length - 1}
        disabled={times.length === 1}
        value={index}
        aria-label={t("graph.cutoff")}
        aria-valuetext={text}
        onChange={(event) => {
          const next = event.currentTarget.valueAsNumber;
          onChange(next === times.length - 1 ? undefined : times[next]);
        }}
      />
      <span>{text}</span>
    </div>
  );
}
