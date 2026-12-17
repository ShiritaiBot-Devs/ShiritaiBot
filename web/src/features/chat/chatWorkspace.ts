import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { ApiClient } from "../../api/client";
import type { WebChat } from "../../api/types";

interface WorkspaceChange {
  session: string;
  path: string;
  create?: boolean;
}

export function useWorkspaceChange(client: ApiClient) {
  const cache = useQueryClient();
  return useMutation({
    mutationKey: ["set-chat-workspace"],
    scope: { id: "set-chat-workspace" },
    mutationFn: ({ session, path, create }: WorkspaceChange) =>
      client.setChatWorkspace(session, path, create),
    async onSuccess(result, { session }) {
      if ("missing" in result) return;
      const key = ["chat-workspace", session];
      // A directory poll or a previously opened composer may still have the old path.
      await Promise.all([
        cache.cancelQueries({ queryKey: key }),
        cache.cancelQueries({ queryKey: ["web-chats"] }),
      ]);
      cache.setQueryData(key, result);
      cache.setQueryData<WebChat[]>(["web-chats"], (rows) =>
        rows?.map((row) =>
          row.id === session
            ? { ...row, workspace: result.custom ? result.path : null }
            : row,
        ),
      );
      void cache.invalidateQueries({ queryKey: ["web-chats"] });
      void cache.invalidateQueries({ queryKey: ["web-workspaces"] });
    },
  });
}
