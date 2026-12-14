import { ChoiceMenu } from "../../ui/ChoiceMenu";
import * as Dialog from "@radix-ui/react-dialog";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { RefreshCw, X } from "lucide-react";
import type { ApiClient } from "../../api/client";
import { LoadingBar } from "../../components/LoadingBar";
import { Pagination } from "../../components/Pagination";
import {
  formatDate,
  isCurrentRelease,
  isNewer,
  shortSha,
} from "../../lib/version";
import { Progress, UpdateNotes } from "./UpdateDetails";
import { UpdateConfirmation, type Target } from "./UpdateConfirmation";
import "./updates.css";

const PAGE_SIZE = 6;
export function UpdateCenter({
  client,
  instanceId,
  onClose,
  onRestarting,
  restarting,
  blockedReason,
}: {
  client: ApiClient;
  instanceId?: string;
  onClose: () => void;
  onRestarting: () => void;
  restarting: boolean;
  blockedReason: string | null;
}) {
  const { t } = useTranslation(["update", "common"]);
  const cache = useQueryClient();
  const [page, setPage] = useState(1);
  const [beta, setBeta] = useState(false);
  const [development, setDevelopment] = useState(false);
  const [choice, setChoice] = useState("");
  const [showFailure, setShowFailure] = useState(true);
  const [finished, setFinished] = useState(false);
  const restartSource = useRef<string | undefined>(undefined);
  const opener = useRef(document.activeElement);
  const status = useQuery({
    queryKey: ["update", "status", instanceId],
    queryFn: () => client.updateStatus(),
    refetchInterval: (q) =>
      restarting ||
      (q.state.data && !["idle", "failed"].includes(q.state.data.phase))
        ? 1000
        : false,
  });
  const data = status.data;
  const git = data?.mode === "git";
  const releases = useQuery({
    queryKey: ["update", "releases", page, beta],
    queryFn: () => client.updateReleases(page, PAGE_SIZE, beta),
    enabled: !!data && !git,
  });
  const withCommit = git || (development && page === 1);
  const preview = useQuery({
    queryKey: ["update", "preview", instanceId],
    queryFn: () => client.updatePreview(),
    enabled: !!data && withCommit,
  });
  const versions = releases.data?.items ?? [];
  const commit = withCommit ? preview.data?.commit : null;
  const options: Target[] = [];
  if (commit)
    options.push({
      kind: "commit",
      ref: commit.sha,
      label: shortSha(commit.sha),
    });
  if (!git)
    for (const version of versions)
      options.push({ kind: "release", ref: version.tag, label: version.tag });
  const target =
    options.find((option) => option.kind + ":" + option.ref === choice) ??
    options[0];
  const release =
    target?.kind === "release"
      ? versions.find((row) => row.tag === target.ref)
      : undefined;
  const current = data?.current;
  const installed = !!(
    target &&
    current &&
    (release
      ? isCurrentRelease(release, current)
      : target.ref === (current.sha || current.ref))
  );
  const currentLabel =
    current?.kind === "commit"
      ? shortSha(current.ref)
      : (current?.ref ?? (current && "v" + current.version));
  const apply = useMutation({
    mutationFn: (version: Target) =>
      client.applyUpdate(version.kind, version.ref),
    onSuccess: (next) => {
      setShowFailure(true);
      setFinished(false);
      cache.setQueryData(["update", "status", instanceId], next);
    },
  });
  const refresh = useMutation({
    mutationFn: async () => {
      const next = await client.updateStatus();
      cache.setQueryData(["update", "status", instanceId], next);
      await Promise.all([
        next.mode !== "git" &&
          client
            .updateReleases(page, PAGE_SIZE, beta, true)
            .then((result) =>
              cache.setQueryData(["update", "releases", page, beta], result),
            ),
        (next.mode === "git" || withCommit) &&
          client
            .updatePreview(true)
            .then((result) =>
              cache.setQueryData(["update", "preview", instanceId], result),
            ),
      ]);
      await cache.invalidateQueries({ queryKey: ["update", "check"] });
    },
  });
  useEffect(() => {
    if (data?.phase === "restarting" && instanceId && !restartSource.current) {
      restartSource.current = instanceId;
      onRestarting();
    }
  }, [data?.phase, instanceId, onRestarting]);
  useEffect(() => {
    if (
      restartSource.current &&
      instanceId &&
      instanceId !== restartSource.current
    ) {
      restartSource.current = undefined;
      setFinished(true);
    }
  }, [instanceId]);
  const phase = data?.phase ?? "idle";
  const active =
    apply.isPending || restarting || !["idle", "failed"].includes(phase);
  const progress = active || finished || (phase === "failed" && showFailure);
  const error =
    status.error ?? refresh.error ?? (git ? null : releases.error) ?? null;
  const previewError = withCommit && preview.error;
  const blocked = !!blockedReason || !data?.available || status.isError;
  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open && !active) onClose();
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="work-overlay" />
        <Dialog.Content
          className="work-dialog update-center"
          aria-describedby={undefined}
          onCloseAutoFocus={(event) => {
            if (
              opener.current instanceof HTMLElement &&
              opener.current.isConnected
            ) {
              event.preventDefault();
              opener.current.focus();
            }
          }}
        >
          <header className="work-dialog-heading">
            <Dialog.Title>{t("title")}</Dialog.Title>
            <div className="actions">
              {!progress && (
                <button
                  className="work-icon"
                  aria-label={t("recheck")}
                  title={t("recheck")}
                  disabled={refresh.isPending}
                  onClick={() => refresh.mutate()}
                >
                  <RefreshCw size={16} />
                </button>
              )}
              <Dialog.Close asChild>
                <button
                  className="work-icon"
                  disabled={active}
                  aria-label={t("common:close")}
                >
                  <X size={16} />
                </button>
              </Dialog.Close>
            </div>
          </header>
          {data && (
            <div className="update-installed">
              <span>
                {t("currentVersion")} <code>{currentLabel}</code>
                {current?.deployed_at &&
                  t("deployedAt", { date: formatDate(current.deployed_at) })}
              </span>
              <a
                href={"https://github.com/" + data.repository}
                target="_blank"
                rel="noreferrer"
              >
                {data.repository}
              </a>
            </div>
          )}
          {progress ? (
            <Progress
              phase={
                active
                  ? apply.isPending
                    ? "downloading"
                    : restarting
                      ? "restarting"
                      : phase
                  : finished
                    ? "done"
                    : phase
              }
              message={data?.message ?? ""}
              output={data?.output ?? []}
              current={currentLabel ?? ""}
              onBack={() => {
                setFinished(false);
                setShowFailure(false);
              }}
            />
          ) : (
            <>
              {error && <p role="alert">{error.message}</p>}
              {previewError && <p role="alert">{previewError.message}</p>}
              {status.isPending || refresh.isPending ? (
                <LoadingBar label={t("checkingGithub")} />
              ) : (
                data && (
                  <>
                    {!git && (
                      <div className="update-filters">
                        <label>
                          <input
                            type="checkbox"
                            checked={beta}
                            onChange={(e) => {
                              setBeta(e.target.checked);
                              setPage(1);
                            }}
                          />
                          {t("showBeta")}
                        </label>
                        <label>
                          <input
                            type="checkbox"
                            checked={development}
                            onChange={(e) => {
                              setDevelopment(e.target.checked);
                              setChoice("");
                              setPage(1);
                            }}
                          />
                          {t("showCommit")}
                        </label>
                      </div>
                    )}
                    {!git && options.length > 0 && (
                      <label className="update-select">
                        {t("picker")}
                        <ChoiceMenu
                          value={target.kind + ":" + target.ref}
                          label={t("picker")}
                          onChange={setChoice}
                          options={options.map((option) => {
                            const row = versions.find(
                              (row) => row.tag === option.ref,
                            );
                            const badge =
                              row &&
                              current &&
                              (isCurrentRelease(row, current)
                                ? t("current")
                                : row.prerelease
                                  ? t("beta")
                                  : isNewer(row, current)
                                    ? t("new")
                                    : "");
                            return {
                              value: option.kind + ":" + option.ref,
                              label:
                                (option.kind === "commit"
                                  ? t("devBuild") + " "
                                  : "") +
                                option.label +
                                (badge ? " · " + badge : ""),
                            };
                          })}
                        />
                      </label>
                    )}
                    {!git && (releases.data?.total ?? 0) > PAGE_SIZE && (
                      <Pagination
                        label={t("versionPages")}
                        page={page}
                        total={releases.data!.total}
                        pageSize={PAGE_SIZE}
                        onChange={setPage}
                      />
                    )}
                    {target ? (
                      <UpdateNotes
                        commit={target.kind === "commit" ? commit : null}
                        release={release}
                        gitMode={git}
                      />
                    ) : (!git && releases.isPending) ||
                      (withCommit && preview.isPending) ? (
                      <LoadingBar label={t("checkingGithub")} />
                    ) : (
                      !error &&
                      !previewError && (
                        <p>
                          {t(
                            git
                              ? "commitIncluded"
                              : beta
                                ? "noReleases"
                                : "noStable",
                          )}
                        </p>
                      )
                    )}
                    <footer className="update-footer">
                      {(blockedReason || data.reason) && (
                        <small>{blockedReason || data.reason}</small>
                      )}
                      {apply.error && <p role="alert">{apply.error.message}</p>}
                      {target && (
                        <UpdateConfirmation
                          key={target.kind + ":" + target.ref}
                          client={client}
                          target={target}
                          gitMode={git}
                          current={installed}
                          blocked={blocked}
                          apply={() => apply.mutate(target)}
                        />
                      )}
                    </footer>
                  </>
                )
              )}
            </>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
