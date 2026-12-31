import { useState, useRef, useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ArrowUp, Square } from "lucide-react";
import type { PageProps } from "../../pages/common";
import type { AgentRound } from "../../api/types";
import { ChoiceMenu } from "../../ui/ChoiceMenu";
import { ActionDialog } from "../../ui/workspace";
import { WorkspaceChip } from "./WorkspaceChip";
import { MessageTimeline } from "./MessageTimeline";
import "./subagent-chat.css";

export const statuses = [
  "queued",
  "running",
  "needs_input",
  "completed",
  "failed",
  "cancelled",
  "interrupted",
] as const;
export function statusKey(status: string) {
  const value = statuses.find((s) => s === status);
  return value ? (`chat.${value}` as const) : "chat.unknown";
}

function useInstances(client: PageProps["client"]) {
  return useQuery({
    queryKey: ["agent-instances"],
    queryFn: () => client.agentInstances(),
  });
}

export function AgentTarget({
  client,
  act,
  session,
}: PageProps & { session: string }) {
  const { t } = useTranslation("subagents");
  const agents = useInstances(client);
  const [choice, setChoice] = useState("");
  const cache = useQueryClient();
  if (!agents.data?.length) return null;
  return (
    <div>
      <ChoiceMenu
        label={t("chat.target")}
        value={choice}
        options={[
          { value: "", label: t("chat.main") },
          ...agents.data.map((a) => ({
            value: a.id,
            label: a.id + " · " + a.kind,
          })),
        ]}
        onChange={setChoice}
      />
      {choice && (
        <AgentDialog
          client={client}
          act={act}
          instance={choice}
          initialPath={cache.getQueryData<{ custom: boolean; path: string }>([
            "chat-workspace",
            session,
          ])}
          close={() => setChoice("")}
        />
      )}
    </div>
  );
}

type ChatProps = PageProps & {
  id?: string;
  instance?: string;
  initialPath?: { custom: boolean; path: string };
};

export function AgentDialog({
  close,
  ...props
}: ChatProps & { close: () => void }) {
  const { t } = useTranslation(["subagents", "common"]);
  return (
    <ActionDialog
      title={t(props.id ? "chat.open" : "chat.new")}
      open
      closeLabel={t("common:close")}
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <AgentChat {...props} />
    </ActionDialog>
  );
}

function Turn({
  client,
  turn,
  id,
}: Pick<PageProps, "client"> & { turn: AgentRound; id: string }) {
  const { t } = useTranslation("subagents");
  const output = turn.result || turn.error || turn.question;
  return (
    <section className="agent-turn">
      <MessageTimeline
        client={client}
        session={id}
        history={[{ role: "user", content: turn.prompt }]}
      />
      {!!(
        turn.events?.length ||
        turn.stderr ||
        turn.denied?.length ||
        turn.elapsed_ms != null
      ) && (
        <details className="ui-details" open={!output}>
          <summary>
            {t("chat.details")} · {t(statusKey(turn.status))}{" "}
            {turn.exit_code != null &&
              " · " + t("chat.exit") + " " + turn.exit_code}{" "}
            {turn.elapsed_ms != null &&
              " · " + t("chat.duration") + " " + turn.elapsed_ms + " ms"}
          </summary>
          {turn.events_truncated && <small>{t("chat.clipped")}</small>}
          {turn.events?.map((event, index) => (
            <div key={index}>
              {event.kind === "tool" ? "⚙ " : ""}
              {event.text}
            </div>
          ))}
          {turn.denied?.map((text, index) => (
            <div key={index}>⛔ {text}</div>
          ))}
          {turn.stderr && <pre>stderr · {turn.stderr}</pre>}
        </details>
      )}
      {turn.truncated && <small>{t("chat.outputClipped")}</small>}
      {output && (
        <MessageTimeline
          client={client}
          session={id}
          history={[{ role: "assistant", content: output }]}
        />
      )}
      {turn.question && !output?.includes(turn.question) && (
        <p>{turn.question}</p>
      )}
    </section>
  );
}

export function AgentChat({
  client,
  act,
  id,
  instance,
  initialPath,
}: ChatProps) {
  const { t } = useTranslation(["subagents", "composer", "common"]);
  const agents = useInstances(client);
  const [runId, setRunId] = useState(id || "");
  const [selected, select] = useState(instance || "");
  const [path, setPath] = useState(initialPath?.custom ? initialPath.path : "");
  const [text, edit] = useState("");
  const [busy, setBusy] = useState(false);
  const cache = useQueryClient();
  const history = useQuery({
    queryKey: ["agent-messages", runId],
    queryFn: async ({ queryKey }) => {
      // Completed rounds are immutable. Refresh the active round and any later turns.
      const previous =
        cache.getQueryData<Awaited<ReturnType<typeof client.agentMessages>>>(
          queryKey,
        );
      const last = previous?.rounds.at(-1);
      const start = last
        ? last.round + (["queued", "running"].includes(last.status) ? 0 : 1)
        : 0;
      const next = await client.agentMessages(runId, start);
      if (!previous || !start) return next;
      return {
        ...next,
        rounds: [
          ...previous.rounds.filter((turn) => turn.round < start),
          ...next.rounds,
        ],
      };
    },
    enabled: !!runId,
    refetchInterval: (query) =>
      ["running", "queued"].includes(query.state.data?.run.status ?? "")
        ? 4000
        : false,
  });
  const run = history.data?.run;
  const agent = agents.data?.find(
    (a) => a.id === (run?.instance || selected || agents.data?.[0]?.id),
  );
  const running = run && ["queued", "running"].includes(run.status);
  const cannotResume =
    run && !running && (run.kind === "generic" || !run.native_session_id);
  const viewport = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  useEffect(() => {
    const el = viewport.current;
    if (el && follow.current) el.scrollTop = el.scrollHeight;
  }, [history.data]);
  async function submit() {
    if (busy || (!runId && !agent)) return;
    setBusy(true);
    try {
      await act(async () => {
        if (running) await client.cancelSubagent(runId);
        else {
          const next = runId
            ? await client.sendAgent(runId, text)
            : await client.startAgent(agent!.id, text, path);
          edit("");
          setRunId(next.id);
          follow.current = true;
        }
        if (runId) await history.refetch();
      }, "");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="agent-chat">
      {!runId && agents.data?.length ? (
        <ChoiceMenu
          label={t("chat.target")}
          value={agent?.id || ""}
          options={agents.data.map((a) => ({
            value: a.id,
            label: a.id + " · " + a.kind,
          }))}
          onChange={select}
          disabled={busy}
        />
      ) : null}
      {run && (
        <strong>
          {run.instance} · {run.kind} · {t(statusKey(run.status))}
        </strong>
      )}
      <div className="agent-metadata" tabIndex={0}>
        {agent && (
          <small>
            {Object.entries(agent.permissions)
              .map(([key, value]) => key + " = " + JSON.stringify(value))
              .join(" · ")}
          </small>
        )}
        {(run?.workspace || path) && <code>{run?.workspace || path}</code>}
      </div>
      {agents.error && <p role="alert">{agents.error.message}</p>}
      {!agent && agents.isSuccess && !run?.instance && (
        <p>{t("chat.missing")}</p>
      )}
      {history.error && <p role="alert">{history.error.message}</p>}
      {runId && history.isPending && <p role="status">{t("common:loading")}</p>}
      {run && (
        <div
          className="agent-history"
          tabIndex={0}
          ref={viewport}
          onScroll={(e) => {
            const el = e.currentTarget;
            follow.current =
              el.scrollHeight - el.scrollTop - el.clientHeight < 48;
          }}
        >
          {history.data?.rounds.map((turn) => (
            <Turn key={turn.round} client={client} turn={turn} id={runId} />
          ))}
        </div>
      )}
      {cannotResume ? (
        <div>
          {t("chat.noResume")}{" "}
          <button
            className="ui-control"
            type="button"
            onClick={() => {
              select(run.instance);
              setPath(
                run.mode === "direct" && run.custom_workspace
                  ? run.workspace
                  : "",
              );
              setRunId("");
              edit(run.task || "");
            }}
          >
            {t("chat.restart")}
          </button>
        </div>
      ) : (
        <form
          className="thread-composer"
          onSubmit={(e) => {
            e.preventDefault();
            e.stopPropagation();
            if (!running && text.trim()) void submit();
          }}
        >
          <textarea
            rows={1}
            disabled={
              busy || !!running || (!runId && !agent) || (!!runId && !run)
            }
            maxLength={runId ? 4000 : 16000}
            aria-label={t("composer:message")}
            placeholder={t("chat.placeholder")}
            value={text}
            onChange={(e) => edit(e.target.value)}
          />
          <div className="thread-composer-bar">
            {!runId && (
              <WorkspaceChip
                client={client}
                act={act}
                session="web:owner"
                disabled={busy}
                data={{ path, custom: !!path }}
                onPick={setPath}
              />
            )}
            <button
              type={running ? "button" : "submit"}
              className="thread-send"
              aria-label={t(running ? "composer:stop" : "composer:send")}
              disabled={
                busy ||
                (!running &&
                  (!text.trim() || (!agent && !run) || (!!runId && !run)))
              }
              onClick={running ? () => void submit() : undefined}
            >
              {running ? (
                <Square size={14} fill="currentColor" />
              ) : (
                <ArrowUp size={18} />
              )}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
