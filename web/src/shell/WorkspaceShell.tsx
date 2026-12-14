import { AppearanceSettings } from "../features/settings/AppearanceSettings";
import { dirtySettings } from "../providers/dirtySettings";
import { LoadingBar } from "../components/LoadingBar";
import { lazy, useCallback, useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ApiError } from "../api/client";

import { useWorkspaceAppearance } from "../providers/ThemeProvider";
import {
  chatPath,
  workspaceRoute,
  pathForPage,
} from "../router/workspaceNavigation";
import type { PageId } from "../navigation";
import { desktop } from "../components/DesktopTitleBar";
import { SaveBar } from "./SaveBar";
const UpdateCenter = lazy(async () => ({
  default: (await import("../features/updates/UpdateCenter")).UpdateCenter,
}));
import { isNewer } from "../lib/version";
import { useHashRoute } from "../hooks/useHashRoute";
import { useNotice } from "../hooks/useNotice";

import { useAuth } from "../providers/AuthProvider";
import { useWorkspaceDraft } from "../providers/ConfigDraftProvider";
import type { Action } from "../pages/common";

const WorkspacePage = lazy(async () => ({
  default: (await import("../router/WorkspacePage")).WorkspacePage,
}));
const ModernWorkspace = lazy(async () => ({
  default: (await import("./ModernWorkspace")).ModernWorkspace,
}));
export function WorkspaceShell() {
  const { client, logout } = useAuth();
  const hash = useHashRoute();
  const route = workspaceRoute(hash);
  const { succeed, fail, warn, dismiss } = useNotice();
  const { prefs, change } = useWorkspaceAppearance();
  const page = route.page;
  function navigate(id: PageId) {
    location.hash = "/" + pathForPage(id);
  }
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [restartInstance, setRestartInstance] = useState<string | null>(null);
  const [updateOpen, setUpdateOpen] = useState(false);
  const [selectedSession, setSession] = useState("");
  const session =
    route.path === "chat" ? (route.session ?? "") : selectedSession;
  useEffect(() => {
    if (location.hash !== hash) return;
    const canonical =
      "#/" +
      (route.path === "chat" ? chatPath(session) : route.path) +
      (route.settings && (route.field || route.view)
        ? "?" + hash.split("?")[1]
        : "");
    if (hash !== canonical) {
      history.replaceState(history.state, "", canonical);
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    }
  }, [hash, route.path, session]);
  const selectSession = useCallback(
    (id: string) => {
      setSession(id);
      if (route.path === "chat") {
        location.hash = "/" + chatPath(id);
      }
    },
    [route.path],
  );
  const [drafts, setDrafts] = useState<string[]>([]);
  const queryClient = useQueryClient();

  useEffect(() => {
    if (route.path === "chat") setSession(route.session ?? "");
  }, [route.path, route.session]);

  const startConversation = useCallback(
    (id: string) => {
      setDrafts((previous) => [...previous, id]);
      selectSession(id);
    },
    [selectSession],
  );

  const draft = useWorkspaceDraft();
  const savedSettings = draft.saved?.settings;
  const { t } = useTranslation(["shell", "common", "settings"]);
  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => client.health(),
    refetchInterval: restarting ? 1000 : 10000,
    retry: restarting ? false : 3,
  });
  // Background check follows the deployment mode; failures stay silent here.
  const updateCheck = useQuery({
    queryKey: ["update", "check", health.data?.instance_id],
    queryFn: async () => {
      const status = await client.updateStatus();
      if (status.mode === "git") {
        if (!status.available) return false;
        const { commit } = await client.updatePreview();
        return Boolean(
          commit && status.current.sha && commit.sha !== status.current.sha,
        );
      }
      const latest = await client.updateReleases(1, 1, false);
      const release = latest?.items?.[0];
      return Boolean(
        release && status?.current && isNewer(release, status.current),
      );
    },
    enabled: !desktop && health.isSuccess && !restarting,
    staleTime: 30 * 60 * 1000,
    refetchInterval: 6 * 60 * 60 * 1000,
    retry: false,
  });
  const approvals = useQuery({
    queryKey: ["records", "approval"],
    queryFn: () => client.records("approval"),
    refetchInterval: 4000,
  });

  // Surface transport/auth failures instead of silently showing empty pages.
  const queryError =
    draft.error ??
    (health.error instanceof Error ? health.error : null) ??
    (client && health.isError ? new Error(t("common:errors.offline")) : null);
  useEffect(() => {
    if (!queryError || restarting) return;
    // By status, not message text: the message follows the interface language.
    if (queryError instanceof ApiError && queryError.status === 401) {
      logout();
    }
    fail(queryError.message);
  }, [queryError, restarting, fail, logout]);

  useEffect(() => {
    if (
      !restartInstance ||
      !health.data?.instance_id ||
      health.data.instance_id === restartInstance
    )
      return;
    setRestarting(false);
    setRestartInstance(null);
    succeed(t("restart.done"));
    void queryClient.invalidateQueries();
  }, [restartInstance, health.data?.instance_id, queryClient, succeed, t]);

  useEffect(() => {
    if (!restarting) return;
    const timer = setTimeout(() => {
      setRestarting(false);
      setRestartInstance(null);
      fail(t("restart.timeout"));
    }, 60000);
    return () => clearTimeout(timer);
  }, [restarting, fail, t]);

  const pending = (approvals.data ?? []).filter(
    (row) => row.status === "pending" && row.reviewer !== "model",
  ).length;

  const act: Action = useCallback(
    async (work, successText) => {
      setBusy(true);
      try {
        const result = await work();
        if (successText !== "") {
          succeed(
            successText ??
              (result &&
              typeof result === "object" &&
              "text" in result &&
              typeof (result as { text?: unknown }).text === "string"
                ? String((result as { text: string }).text).slice(0, 500)
                : t("common:done")),
          );
        }
        await queryClient.invalidateQueries();
      } catch (error) {
        fail(error instanceof Error ? error.message : String(error));
      } finally {
        setBusy(false);
      }
    },
    [queryClient, succeed, fail, t],
  );

  async function save() {
    setSaving(true);
    try {
      const result = await draft.save();
      const warnings = result?.warnings ?? [];
      if (warnings.length) {
        warn(
          t("config.savedWithWarnings", {
            warnings: warnings.join(t("common:listSeparator")),
          }),
        );
      } else {
        succeed(t("config.saved"));
      }
      await queryClient.invalidateQueries({ queryKey: ["health"] });
    } catch (error) {
      fail(error instanceof Error ? error.message : String(error));
    } finally {
      setSaving(false);
    }
  }

  async function restart() {
    if (!client || restarting || busy || saving || draft.dirty) return;
    dismiss();
    setRestarting(true);
    try {
      const result = await client.restart();
      setRestartInstance(result.instance_id);
    } catch (error) {
      setRestarting(false);
      fail(error instanceof Error ? error.message : String(error));
    }
  }

  const startUpdateRestart = useCallback(() => {
    dismiss();
    setRestarting(true);
    setRestartInstance(health.data?.instance_id ?? null);
  }, [dismiss, health.data?.instance_id]);

  if (!prefs) return <LoadingBar label={t("config.loading")} />;
  const chat = {
    client,
    act,
    session,
    onSelectSession: selectSession,
    onCreateSession: startConversation,
    onForgetSession: (id: string) =>
      setDrafts((prev) => prev.filter((item) => item !== id)),
    draftSessions: drafts,
  };
  const pageProps = {
    page,
    session: session || "web:owner",
    drafts,
    navigate,
    act,
  };
  const content = <WorkspacePage {...pageProps} route={route} />;
  const updates = updateOpen && (
    <UpdateCenter
      client={client}
      instanceId={health.data?.instance_id}
      onClose={() => setUpdateOpen(false)}
      onRestarting={startUpdateRestart}
      restarting={restarting}
      blockedReason={
        draft.dirty
          ? t("config.unsaved")
          : busy || saving
            ? t("busy.wait")
            : null
      }
    />
  );
  return (
    <>
      <ModernWorkspace
        saveBar={
          <SaveBar
            visible={draft.dirty}
            busy={saving}
            onDiscard={draft.discard}
            onSave={() => void save()}
          />
        }
        chat={chat}
        route={route}
        dirtyGroups={dirtySettings(draft.config, savedSettings)}
        theme={prefs.theme}
        onTheme={(v) => void change("theme", v)}
        online={health.isSuccess && !restarting}
        version={health.data?.version ? "v" + health.data.version : ""}
        pending={pending}
        restarting={restarting}
        updateAvailable={updateCheck.data === true}
        restartDisabled={
          busy ||
          saving ||
          draft.dirty ||
          restarting ||
          !health.isSuccess ||
          health.data?.restart_available === false
        }
        onRestart={() => void restart()}
        onUpdate={() => setUpdateOpen(true)}
        updateBusy={busy || saving || restarting}
        onLogout={logout}
        onSave={draft.dirty && !saving ? () => void save() : undefined}
      >
        {busy && <LoadingBar label={t("busy.working")} />}
        {route.path === "settings/appearance" ? (
          <AppearanceSettings />
        ) : (
          page !== "chat" && content
        )}
      </ModernWorkspace>
      {updates}
    </>
  );
}
