import { useCallback, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, type ApiClient } from "../api/client";
import type { ConfigSnapshot, Settings } from "../api/types";

export const CONFIG_SNAPSHOT_KEY = ["config", "snapshot"] as const;

/**
 * Holds an editable copy of the server configuration. Edits stay local until
 * save() is called; the query cache keeps the last saved version.
 */
export function useConfigDraft(client: ApiClient | null) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: CONFIG_SNAPSHOT_KEY,
    queryFn: () => client!.configSnapshot(),
    enabled: client !== null,
  });
  const [draft, setDraft] = useState<ConfigSnapshot | null>(null);
  const config = draft?.settings ?? query.data?.settings ?? null;

  const update = useCallback(
    (next: Settings) => {
      const saved =
        queryClient.getQueryData<ConfigSnapshot>(CONFIG_SNAPSHOT_KEY);
      setDraft((previous) =>
        JSON.stringify(next) === JSON.stringify(saved?.settings)
          ? null
          : {
              settings: next,
              revision: previous ? previous.revision : query.data?.revision,
            },
      );
    },
    [query.data?.revision, queryClient],
  );
  // Plugin installation and removal persist immediately while the settings form can hold a draft.
  const applyPluginSnapshot = (
    snapshot: ConfigSnapshot,
    before?: ConfigSnapshot,
  ) => {
    queryClient.setQueryData(CONFIG_SNAPSHOT_KEY, snapshot);
    queryClient.setQueryData(["config"], snapshot.settings);
    setDraft((current) => {
      if (!current || !before || current.revision !== before.revision)
        return current;
      const { plugins: oldPlugins, ...oldRest } = before.settings;
      const { plugins: newPlugins, ...newRest } = snapshot.settings;
      // Keep the original revision guard when another writer also changed settings.
      if (JSON.stringify(oldRest) !== JSON.stringify(newRest)) return current;
      const local = new Map(
        current.settings.plugins.map((item) => [item.id, item]),
      );
      const old = new Map(oldPlugins.map((item) => [item.id, item]));
      const plugins = newPlugins.map((remote) => {
        const edit = local.get(remote.id);
        return edit &&
          JSON.stringify(edit) !== JSON.stringify(old.get(remote.id))
          ? edit
          : remote;
      });
      if (
        newPlugins.some(
          (remote, i) =>
            old.has(remote.id) &&
            plugins[i] !== remote &&
            JSON.stringify(remote) !== JSON.stringify(old.get(remote.id)),
        )
      )
        return current;
      const ids = new Set(newPlugins.map((item) => item.id));
      plugins.push(
        ...current.settings.plugins.filter(
          (item) => !ids.has(item.id) && !old.has(item.id),
        ),
      );
      const settings = { ...current.settings, plugins };
      return JSON.stringify(settings) === JSON.stringify(snapshot.settings)
        ? null
        : { revision: snapshot.revision, settings };
    });
  };
  const discard = useCallback(() => setDraft(null), []);
  const persist = useCallback(
    async (snapshot: ConfigSnapshot) => {
      if (!client) return null;
      let result;
      try {
        result = await client.saveConfig(snapshot.settings, snapshot.revision);
      } catch (error) {
        if (error instanceof ApiError && error.status === 412) {
          // A concurrent edit can change both ID validation and the open library menu.
          await Promise.all(
            [["config"], ["memory-profiles"], ["knowledge-libraries"]].map(
              async (queryKey) => {
                await queryClient.cancelQueries({ queryKey });
                await queryClient.invalidateQueries({ queryKey });
              },
            ),
          );
        }
        throw error;
      }
      // Refresh the server copy before dropping the draft so the form never
      // flashes the previous values for one frame.
      const keys = [
        ["config"],
        ["tools"],
        ["commands"],
        ["help-menu-sections"],
        ["diagnostics"],
        ["openai-subscription"],
        ["memory-profiles"],
        ["knowledge-libraries"],
        ["knowledge"],
        ["knowledge-search"],
        ["knowledge-document"],
        ["history"],
        ["memory-detail"],
      ];
      await Promise.all(
        keys.map((queryKey) => queryClient.cancelQueries({ queryKey })),
      );
      await Promise.all(
        keys.map((queryKey) => queryClient.invalidateQueries({ queryKey })),
      );
      setDraft((current) => (current === snapshot ? null : current));
      return result;
    },
    [client, queryClient],
  );
  const save = useCallback(
    async () => (draft ? persist(draft) : null),
    [draft, persist],
  );
  const saveLibrary = async (settings: Settings) => {
    if (!query.data || draft) return null;
    return persist({ settings, revision: query.data.revision });
  };

  return {
    config,
    saved: query.data,
    loading: query.isPending,
    dirty: draft !== null,
    error: query.error instanceof Error ? query.error : null,
    update,
    applyPluginSnapshot,
    discard,
    saveLibrary,
    save,
  };
}
