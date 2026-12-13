import { useQuery } from "@tanstack/react-query";
import type { ApiClient } from "../api/client";
import {
  directSessionItem,
  sessionOwner,
  type SessionItem,
} from "../lib/sessions";

export function useSessionDirectory(client: ApiClient) {
  const chats = useQuery({
    queryKey: ["web-chats"],
    queryFn: () => client.webChats(),
  });
  const users = useQuery({
    queryKey: ["dm-users"],
    queryFn: () => client.directUsers(),
  });
  const directory = new Map<string, SessionItem>();
  const names = new Map<string, string>();
  for (const { id, title } of chats.data ?? []) {
    directory.set(id, { id, title });
    names.set(id, title);
  }
  for (const user of users.data ?? []) {
    for (const session of user.sessions) {
      const item = directSessionItem(user, session);
      directory.set(item.id, item);
      names.set(item.id, `${sessionOwner(item)} · ${item.title}`);
    }
  }
  return { directory, names, error: chats.error ?? users.error };
}
