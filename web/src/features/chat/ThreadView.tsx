import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type {
  ApprovalGrantMode,
  ApprovalRecord,
  HistoryMessage,
} from "../../api/types";
import type { PageProps } from "../../pages/common";
import { LoadingBar } from "../../components/LoadingBar";
import { desktop } from "../../components/DesktopTitleBar";
import { WorkspaceWordmark } from "../../components/WorkspaceWordmark";
import { WelcomeAvatar } from "./avatar/WelcomeAvatar";
import { ScrollArea } from "../../ui/ScrollArea";
import { MessageTimeline } from "./MessageTimeline";
import { Composer } from "./Composer";
import { ReadOnlyComposer } from "./ReadOnlyComposer";
import { NewChatComposer } from "./NewChatComposer";
import { ApprovalBanner } from "./ApprovalBanner";
import { useChatOutbox } from "../../hooks/useChatOutbox";
import { ThreadPlan } from "./ThreadPlan";
import { AnimatedItems } from "../../ui/AnimatedItems";

export function ThreadView({
  client,
  act,
  session,
  groupEnabled,
  running,
  approvals,
  loadError,
  onCreateSession,
}: PageProps & {
  session: string;
  groupEnabled?: boolean;
  running: boolean;
  approvals: ApprovalRecord[];
  loadError?: string;
  onCreateSession: (id: string) => void;
}) {
  const { t } = useTranslation("chat");
  const [reviewing, setReviewing] = useState(false);
  const [changingVersion, setChangingVersion] = useState(false);
  const viewport = useRef<HTMLDivElement>(null),
    stream = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const history = useQuery({
    queryKey: ["history", session],
    queryFn: () => client.history(session),
    enabled: Boolean(session),
    refetchInterval: 2500,
  });
  useEffect(() => {
    if (!history.isSuccess || !session.startsWith("web:")) return;
    desktop?.petSession?.(session);
    return () => desktop?.petSession?.("");
  }, [session, history.isSuccess]);
  const preview = useQuery<HistoryMessage | null>({
    queryKey: ["chat-reply", session],
    enabled: false,
  }).data;
  const live =
    preview &&
    !history.data?.some((row) => row._stream_id === preview._stream_id)
      ? preview
      : null;
  const { pending, send } = useChatOutbox(client, act, session, history.data);
  const messages = [
    ...(history.data ?? []),
    ...pending,
    ...(live ? [live] : []),
  ];
  const last = history.data?.at(-1);
  const [dismissedReply, setDismissedReply] = useState<number>();
  const waiting = !live && (running || pending.some((row) => !row.sendFailed));
  useLayoutEffect(() => {
    const el = viewport.current,
      content = stream.current;
    if (!el || !content) return;
    const scroll = () => {
      if (follow.current) el.scrollTop = el.scrollHeight;
    };
    const observer = new ResizeObserver(scroll);
    observer.observe(content);
    // Wrapping attachments can shrink the viewport without changing the messages.
    observer.observe(el);
    scroll();
    return () => observer.disconnect();
  }, []);
  async function resolve(
    id: string,
    allow: boolean,
    grant?: ApprovalGrantMode,
  ) {
    setReviewing(true);
    try {
      await act(
        () => client.resolveApproval(id, allow, grant),
        t(allow ? "workspace.allowed" : "workspace.denied"),
      );
    } finally {
      setReviewing(false);
    }
  }
  return (
    <>
      <ScrollArea
        className="thread-viewport"
        ref={viewport}
        onScroll={(e) => {
          const el = e.currentTarget;
          follow.current =
            el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
      >
        <div
          className="thread-messages"
          ref={stream}
          onClickCapture={(event) => {
            // Keep the disclosure in view as the expanded history grows.
            if (
              event.target instanceof Element &&
              event.target.closest(
                '.thread-timeline button[aria-expanded="false"]',
              )
            )
              follow.current = false;
          }}
        >
          {loadError && (
            <p role="alert">
              {t("workspace.webChatsFailed", { error: loadError })}
            </p>
          )}
          {history.error && (
            <p role="alert">
              {t("workspace.historyFailed", { error: history.error.message })}
            </p>
          )}
          {session && history.isPending && !pending.length && (
            <LoadingBar label={t("workspace.loading")} />
          )}
          {(!session || history.isSuccess) &&
            !messages.length &&
            !waiting &&
            !approvals.length && (
              <div className="thread-empty">
                {session.startsWith("group:") ? (
                  <p>{t("workspace.emptyGroupHistory")}</p>
                ) : (
                  <>
                    <WelcomeAvatar />
                    <h2>
                      <WorkspaceWordmark />
                    </h2>
                    <p>{t("workspace.greeting")}</p>
                  </>
                )}
              </div>
            )}
          <MessageTimeline
            client={client}
            session={session}
            history={messages}
            busy={changingVersion || waiting || !!live || approvals.length > 0}
            onEditStart={() => setDismissedReply(last?._seq)}
            onVersionChange={async (seq, change) => {
              setDismissedReply(last?._seq);
              setChangingVersion(true);
              let accepted = false;
              try {
                await act(async () => {
                  if ("text" in change) {
                    await client.editMessage(session, seq, change.text);
                    follow.current = true;
                  } else {
                    follow.current = false;
                    await client.selectVersion(session, seq, change.target);
                  }
                  accepted = true;
                }, "");
                if (accepted && "target" in change) {
                  requestAnimationFrame(() => {
                    const current = stream.current?.querySelector<HTMLElement>(
                      `[data-seq="${change.target}"] .thread-versions [role="status"]`,
                    );
                    current?.focus({ preventScroll: true });
                    current?.scrollIntoView({ block: "nearest" });
                  });
                }
                return accepted;
              } finally {
                setChangingVersion(false);
              }
            }}
          />
          <AnimatedItems items={approvals}>
            {(row, leaving, ref) => (
              <ApprovalBanner
                rootRef={ref}
                leaving={leaving}
                approval={row}
                busy={reviewing}
                onResolve={(allow, grant) => void resolve(row.id, allow, grant)}
              />
            )}
          </AnimatedItems>
          {session && <ThreadPlan client={client} session={session} />}
          {waiting && (
            <span role="status" className="thread-waiting">
              <i aria-hidden="true" />
              <span className="sr-only">{t("workspace.waiting")}</span>
            </span>
          )}
        </div>
      </ScrollArea>
      {!session ? (
        <NewChatComposer
          client={client}
          act={act}
          onCreateSession={onCreateSession}
        />
      ) : session.startsWith("web:") ? (
        <Composer
          client={client}
          act={act}
          session={session}
          running={running}
          replySeq={
            last?.role === "assistant" && last._turn_status === "completed"
              ? last._seq
              : undefined
          }
          predictionBlocked={
            changingVersion ||
            last?._seq === dismissedReply ||
            !!live ||
            pending.length > 0 ||
            approvals.length > 0 ||
            !!history.error
          }
          onSend={(message, attachments) => {
            follow.current = true;
            send(message, attachments);
          }}
        />
      ) : (
        <ReadOnlyComposer
          key={session}
          client={client}
          session={session}
          groupEnabled={groupEnabled}
        />
      )}
    </>
  );
}
