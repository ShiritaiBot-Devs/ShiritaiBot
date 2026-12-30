import { useCallback, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useRealtime, type RealtimeEvent } from "../hooks/useRealtime";
import type { HistoryMessage } from "../api/types";
import { useAuth } from "./AuthProvider";
export function RealtimeProvider({ children }: { children: ReactNode }) {
  const { token } = useAuth();
  const queryClient = useQueryClient();
  const onRealtime = useCallback(
    (event: RealtimeEvent) => {
      if (event.kind === "stt_status") {
        void queryClient.invalidateQueries({ queryKey: ["stt-status"] });
        return;
      }
      if (event.kind === "pricing_changed") {
        for (const key of ["provider-pricing", "stats", "config"]) {
          void queryClient.invalidateQueries({ queryKey: [key] });
        }
        return;
      }
      if (event.kind === "subagent_progress" || event.kind === "subagent_run") {
        void queryClient.invalidateQueries(
          { queryKey: ["agent-messages", event.id] },
          { cancelRefetch: event.kind === "subagent_run" },
        );
        if (event.kind === "subagent_progress") return;
      }
      if (event.kind === "subagent_round") return;
      if (event.kind === "onebot_group_enabled") {
        void queryClient.invalidateQueries({ queryKey: ["config"] });
        void queryClient.invalidateQueries({ queryKey: ["onebot-groups"] });
        return;
      }
      if (event.kind === "web_chat_title") {
        void queryClient.invalidateQueries({ queryKey: ["web-chats"] });
        return;
      }
      if (event.kind === "web_workspace" && event.id) {
        void queryClient.invalidateQueries({
          queryKey: ["chat-workspace", event.id],
        });
      }
      if (event.kind === "chat_queue" && event.session) {
        void queryClient.invalidateQueries({
          queryKey: ["chat-queue", event.session],
        });
        return;
      }
      if (event.kind === "task_plan" && event.session) {
        void queryClient.invalidateQueries({
          queryKey: ["task-plan", event.session],
        });
        return;
      }
      if (event.kind === "chat_history") {
        if (event.session)
          void queryClient.invalidateQueries({
            queryKey: ["history", event.session],
          });
        return;
      }
      if (event.kind === "chat_reply" || event.kind === "chat_reply_end") {
        if (!event.session || !event.id) return;
        const key = ["chat-reply", event.session];
        if (event.kind === "chat_reply" && typeof event.text === "string") {
          queryClient.setQueryData(key, {
            role: "assistant",
            content: event.text,
            _stream_id: event.id,
          });
        } else if (event.kind === "chat_reply_end") {
          const clear = () =>
            queryClient.setQueryData<HistoryMessage | null>(key, (preview) =>
              preview?._stream_id === event.id ? null : preview,
            );
          if (event.committed) {
            void queryClient.invalidateQueries({
              queryKey: ["records", "routine"],
            });
            void queryClient
              .invalidateQueries({ queryKey: ["history", event.session] })
              .then(clear);
          } else {
            clear();
          }
        }
        return;
      }
      void queryClient.invalidateQueries({ queryKey: ["health"] });
      void queryClient.invalidateQueries({ queryKey: ["records"] });
      if (event.kind === "web_context") {
        void queryClient.invalidateQueries({
          queryKey: ["chat-context", event.id],
        });
      }
      if (event.kind === "turn" || event.kind === "reply") {
        void queryClient.invalidateQueries({ queryKey: ["history"] });
      }
    },
    [queryClient],
  );
  const onRealtimeDisconnect = useCallback(() => {
    queryClient.setQueriesData({ queryKey: ["chat-reply"] }, null);
  }, [queryClient]);
  useRealtime(token, onRealtime, onRealtimeDisconnect);

  return <>{children}</>;
}
