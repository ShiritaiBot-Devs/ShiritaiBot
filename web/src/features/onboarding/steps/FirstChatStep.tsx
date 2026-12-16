import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { CalendarCheck, CalendarClock, Send } from "lucide-react";
import type { HistoryMessage } from "../../../api/types";
import { MessageTimeline } from "../../chat/MessageTimeline";
import { ApprovalBanner } from "../../chat/ApprovalBanner";
import { DEFAULT_SESSION as session } from "../../../lib/routineCalendar";
import { formatDateTime } from "../../../lib/utils";
import { useAuth } from "../../../providers/AuthProvider";
import type { Wizard } from "../useOnboardingController";

export function FirstChatStep({ wizard: w }: { wizard: Wizard }) {
  const { t } = useTranslation(["onboarding", "routine"]);
  const { client } = useAuth();
  const cache = useQueryClient();
  const bot = w.config.assistant_name;
  const [input, setInput] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [sent, setSent] = useState<HistoryMessage[]>([]);
  const [baseline, setBaseline] = useState<Set<string>>();
  const [attempt, setAttempt] = useState(0);
  const viewport = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let active = true;
    client
      .routines()
      .then((rows) => {
        if (active) setBaseline(new Set(rows.map((r) => r.id)));
      })
      .catch((e) => {
        if (active) setError(String(e));
      });
    return () => {
      active = false;
    };
  }, [client, attempt]);
  const history = useQuery({
    queryKey: ["history", session],
    queryFn: () => client.history(session),
    enabled: !!sent.length,
    refetchInterval: 2500,
  });
  const live = useQuery<HistoryMessage | null>({
    queryKey: ["chat-reply", session],
    enabled: false,
  }).data;
  const routines = useQuery({
    queryKey: ["records", "routine"],
    queryFn: () => client.routines(),
    enabled: !!sent.length,
    refetchInterval: 2500,
  });
  const approvals = useQuery({
    queryKey: ["records", "approval"],
    queryFn: () => client.records("approval"),
    enabled: !!sent.length,
    refetchInterval: 3000,
  });
  const created =
    sent.length &&
    baseline &&
    routines.data?.find((r) => r.scope === session && !baseline.has(r.id));
  const ids = new Set(sent.map((m) => m._client_ids![0]));
  const start =
    history.data?.findIndex((m) => m._client_ids?.some((id) => ids.has(id))) ??
    -1;
  const rows = start >= 0 ? history.data!.slice(start) : [];
  const received = new Set(rows.flatMap((m) => m._client_ids ?? []));
  const messages = [
    ...rows,
    ...sent.filter((m) => !received.has(m._client_ids![0])),
  ];
  if (
    sent.length &&
    live &&
    !rows.some((m) => m._stream_id === live._stream_id)
  )
    messages.push(live);
  useEffect(() => {
    const el = viewport.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages.length, live]);
  const value = input ?? t("prompt");
  async function send() {
    if (!baseline || !value.trim() || busy) return;
    setBusy(true);
    setError("");
    const text = value.trim();
    const id = Array.from(crypto.getRandomValues(new Uint32Array(4)), (n) =>
      n.toString(16),
    ).join("-");
    try {
      await client.sendMessage(text, session, id, undefined, true);
      setSent((prev) => [
        ...prev,
        { role: "user", content: text, _client_ids: [id] },
      ]);
      setInput("");
      void cache.invalidateQueries({ queryKey: ["web-chats"] });
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="ob-split ob-first-chat">
      <section className="ob-column">
        <h2>{t("title.firstChat", { bot })}</h2>
        <p>{t("chatHint", { bot })}</p>
        <div className="ob-routine-card" data-created={!!created} role="status">
          {created ? (
            <>
              <CalendarCheck />
              <strong>{t("created")}</strong>
              <span>{created.title}</span>
              <small>
                {t(`routine:kinds.${created.kind}`)} ·{" "}
                {created.cron || formatDateTime(created.due)}
              </small>
            </>
          ) : (
            <>
              <CalendarClock />
              <strong>{t("waiting")}</strong>
            </>
          )}
        </div>
        <button className={created ? "ob-primary" : ""} onClick={() => w.go(5)}>
          {t(created ? "next" : "skip")}
        </button>
      </section>
      <section className="ob-column ob-side">
        <div className="ob-chat">
          <strong className="ob-chat-head">{bot}</strong>
          <div className="ob-transcript" ref={viewport} role="log">
            <p>{t("opening", { owner: w.config.owner_name })}</p>
            <MessageTimeline
              client={client}
              session={session}
              history={messages}
            />
            {messages.at(-1)?.role === "user" && <small>{t("thinking")}</small>}
            {sent.length > 0 &&
              approvals.data
                ?.filter(
                  (a) =>
                    a.scope === session &&
                    a.status === "pending" &&
                    a.reviewer !== "model",
                )
                .map((a) => (
                  <ApprovalBanner
                    key={a.id}
                    approval={a}
                    busy={busy}
                    onResolve={async (allow, grant) => {
                      setBusy(true);
                      try {
                        await client.resolveApproval(a.id, allow, grant);
                        await approvals.refetch();
                      } catch (e) {
                        setError(String(e));
                      } finally {
                        setBusy(false);
                      }
                    }}
                  />
                ))}
          </div>
          <div className="ob-chat-controls">
            <div className="ob-chips">
              {(["water", "week"] as const).map((k) => (
                <button key={k} onClick={() => setInput(t(k))}>
                  {t(k)}
                </button>
              ))}
            </div>
            <textarea
              aria-label={t("stage.firstChat")}
              maxLength={32000}
              value={value}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (
                  e.key === "Enter" &&
                  !e.shiftKey &&
                  !e.nativeEvent.isComposing
                ) {
                  e.preventDefault();
                  void send();
                }
              }}
            />
            {(error || history.error || routines.error) && (
              <p role="alert">
                {t("chatError", {
                  error:
                    error || history.error?.message || routines.error?.message,
                })}
              </p>
            )}
            {!baseline && error && (
              <button
                onClick={() => {
                  setError("");
                  setAttempt((n) => n + 1);
                }}
              >
                {t("retry")}
              </button>
            )}
            <button
              className="ob-primary"
              disabled={busy || !baseline || !value.trim()}
              onClick={send}
            >
              <Send size={16} />
              {t("send")}
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
