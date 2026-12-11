import { useQuery, useQueryClient } from "@tanstack/react-query";
import type { ApiClient } from "../../api/client";
import type { WebChat } from "../../api/types";
import {
  sessionActivity,
  sessionGroups,
  runningSessions,
  sessionTitle,
  type SessionItem,
} from "../../lib/sessions";
import { draftKey, modelKey, writeValue } from "../../lib/composer";
import { discardQueueDraft } from "../../hooks/useChatQueue";
import i18n from "../../i18n";

export function useThreadDirectory(
  client: ApiClient,
  drafts: string[],
  selected: string,
) {
  const cache = useQueryClient();
  const chats = useQuery({
    queryKey: ["web-chats"],
    queryFn: () => client.webChats(),
    refetchInterval: 10000,
  });
  const users = useQuery({
    queryKey: ["dm-users"],
    queryFn: () => client.directUsers(),
    refetchInterval: 10000,
  });
  const sessions = useQuery({
    queryKey: ["records", "session"],
    queryFn: () => client.records("session"),
    refetchInterval: 10000,
  });
  const roster = useQuery({
    queryKey: ["onebot-groups"],
    queryFn: () => client.onebotGroups(),
    refetchInterval: 60000,
  });
  const turns = useQuery({
    queryKey: ["records", "turn"],
    queryFn: () => client.records("turn"),
    refetchInterval: 2500,
  });
  const approvals = useQuery({
    queryKey: ["records", "approval"],
    queryFn: () => client.records("approval"),
    refetchInterval: 4000,
  });
  const pending = (approvals.data ?? []).filter(
    (row) => row.status === "pending" && row.reviewer !== "model",
  );
  const titles = new Map<string, SessionItem>(
    chats.data?.map((row) => [row.id, row]),
  );
  for (const { id, name } of roster.data ?? []) {
    const title = name
      ? i18n.t("sessions:namedGroup", { name, id: id.split(":")[2] })
      : sessionTitle(id);
    titles.set(id, { id, title });
  }
  const activity = sessionActivity(turns.data ?? []);
  for (const user of users.data ?? []) {
    const label =
      user.display_name || user.identities[0]?.platform_user_id || user.id;
    for (const session of user.sessions) {
      const title =
        session.title ||
        i18n.t("adapters:dm.untitled", { number: session.number });
      titles.set(session.id, {
        id: session.id,
        title: session.active
          ? `${title} · ${i18n.t("adapters:dm.active")}`
          : title,
        user: { id: user.id, label },
        channel: session.channel_ref,
      });
      activity[session.id] = Math.max(
        activity[session.id] ?? 0,
        session.last_message_at * 1000,
      );
    }
  }
  const ids = new Set([
    ...(selected ? [selected] : []),
    ...drafts,
    ...titles.keys(),
    ...(sessions.data ?? [])
      .map((row) => row.id)
      .filter(
        (id) =>
          !id.startsWith("web:") &&
          (!users.data ||
            (!id.startsWith("sess:") && !id.startsWith("private:"))),
      ),
  ]);
  async function update(
    id: string,
    patch: Partial<Pick<WebChat, "pinned" | "title">>,
  ) {
    await client.updateWebChat(id, patch);
    await cache.invalidateQueries({ queryKey: ["web-chats"] });
  }
  async function remove(id: string) {
    await client.deleteWebChat(id);
    writeValue(draftKey(id), "");
    writeValue(modelKey(id), "");
    discardQueueDraft(id);
    for (const prefix of ["chat-outbox", "chat-queue", "history"])
      cache.removeQueries({ queryKey: [prefix, id], exact: true });
    cache.setQueryData<WebChat[]>(["web-chats"], (rows) =>
      rows?.filter((row) => row.id !== id),
    );
    await cache.invalidateQueries({ queryKey: ["records", "session"] });
  }
  return {
    chats,
    titles,
    groupEnabled: roster.data?.find((group) => group.id === selected)?.enabled,
    groups: sessionGroups([...ids], activity, titles),
    running: runningSessions(turns.data ?? []),
    pending,
    update,
    remove,
  };
}
