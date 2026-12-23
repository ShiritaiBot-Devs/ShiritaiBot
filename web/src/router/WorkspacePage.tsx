import { UserSettings } from "../features/settings/channels/UserSettings";
import { ChannelSettings } from "../features/settings/channels/ChannelSettings";
import { SubagentSettings } from "../features/settings/SubagentSettings";
import { SessionExecutionSettings } from "../features/settings/permissions/SessionExecutionSettings";
import { SessionBoundaries } from "../features/settings/permissions/CollaborationBoundary";
import { CollaborationSettings } from "../features/settings/permissions/CollaborationSettings";
import { McpSettings } from "../features/settings/McpSettings";
import { ModelSettings } from "../features/settings/models/ModelSettings";
import { PluginSettings } from "../features/settings/plugins/PluginSettings";
import { MonitorOverview } from "../features/monitor/MonitorOverview";
import { MonitorView } from "../features/monitor/MonitorView";
import { RoutinesView } from "../features/routines/RoutinesView";
import { WatchesView } from "../features/watches/WatchesView";
import { lazy } from "react";
import { MemoryBrowser } from "../features/library/memory/MemoryBrowser";
import { MemoryStorage } from "../features/settings/storage/MemoryStorage";
import { KnowledgeStorage } from "../features/settings/storage/KnowledgeStorage";
import { MemeStorage } from "../features/settings/storage/MemeStorage";
import { MemeGallery } from "../features/library/memes/MemeGallery";
import { KnowledgeBrowser } from "../features/library/knowledge/KnowledgeBrowser";
import { GeneralSettings } from "../features/settings/GeneralSettings";
import { AboutSettings } from "../features/settings/AboutSettings";
import {
  SystemSettings,
  type SystemActions,
} from "../features/settings/SystemSettings";
import { VoiceSettings } from "../features/settings/VoiceSettings";
import { SearchSettings } from "../features/settings/SearchSettings";
import { LimitSettings } from "../features/settings/LimitSettings";
import { PersonaSettings } from "../features/settings/persona/PersonaSettings";
import { SkillSettings } from "../features/settings/SkillSettings";
import type { Action } from "../pages/common";

import { useTranslation } from "react-i18next";
import { LoadingBar } from "../components/LoadingBar";

import { useAuth } from "../providers/AuthProvider";
import { useWorkspaceDraft } from "../providers/ConfigDraftProvider";
import type { workspaceRoute } from "./workspaceNavigation";
import type { PageId } from "../navigation";

const MemoryStarMap = lazy(
  () => import("../features/library/memory/MemoryStarMap"),
);

export function WorkspacePage({
  page,
  route,
  session,
  drafts,
  navigate,
  act,
  system,
}: {
  page: PageId;
  route: ReturnType<typeof workspaceRoute>;
  session: string;
  drafts: string[];
  navigate: (page: PageId) => void;
  act: Action;
  system: SystemActions;
}) {
  const { client: api, logout } = useAuth();
  const draft = useWorkspaceDraft();
  const savedSettings = draft.saved?.settings;
  const { t } = useTranslation("shell");
  if (route.path === "monitor/overview")
    return (
      <MonitorOverview
        client={api}
        act={act}
        onNavigate={navigate}
        config={savedSettings}
      />
    );
  if (route.group?.id === "monitor")
    return <MonitorView page={page} client={api} act={act} />;
  if (route.path === "library/memory") return <MemoryBrowser client={api} />;
  if (page === "starMap") return <MemoryStarMap client={api} />;
  if (page === "routine") return <RoutinesView client={api} act={act} />;
  if (page === "watches") return <WatchesView client={api} act={act} />;
  if (route.path === "settings/about")
    return <AboutSettings client={api} system={system} />;
  if (route.path === "settings/security")
    return (
      <SystemSettings {...system} client={api} act={act} onLogout={logout} />
    );
  if (!draft.config) {
    return draft.loading ? <LoadingBar label={t("config.loading")} /> : null;
  }
  const configProps = {
    client: api,
    act,
    config: draft.config,
    setConfig: draft.update,
    section: route.settings ? ("settings" as const) : ("data" as const),
  };
  if (route.path === "settings/collaboration")
    return (
      <div className="settings-stack">
        <CollaborationSettings {...configProps} />
        <SessionBoundaries {...configProps} />
      </div>
    );
  switch (page) {
    case "models":
      return <ModelSettings {...configProps} initialSession={session} />;
    case "users":
      return <UserSettings {...configProps} />;
    case "adapters":
      return <ChannelSettings {...configProps} />;
    case "subagents":
      return <SubagentSettings {...configProps} />;
    case "plugins":
      return <PluginSettings {...configProps} />;
    case "skills":
      return <SkillSettings {...configProps} />;
    case "mcp":
      return <McpSettings {...configProps} />;
    case "approvals":
      return <SessionExecutionSettings {...configProps} saved={draft.saved} />;
    case "memory":
      return (
        <MemoryStorage
          {...configProps}
          currentSession={session}
          draftSessions={drafts}
        />
      );
    case "memes":
      return route.settings ? (
        <MemeStorage {...configProps} />
      ) : (
        <MemeGallery
          client={api}
          act={act}
          categories={(savedSettings ?? draft.config).meme.categories}
        />
      );
    case "knowledge":
      return route.settings ? (
        <KnowledgeStorage
          {...configProps}
          currentSession={session}
          draftSessions={drafts}
        />
      ) : (
        <KnowledgeBrowser
          client={api}
          act={act}
          limit={(savedSettings ?? draft.config).knowledge.max_file_mb}
        />
      );
    case "settings":
      if (route.path === "settings/limits")
        return <LimitSettings {...configProps} />;
      if (route.path === "settings/persona")
        return <PersonaSettings {...configProps} />;
      if (route.path === "settings/voice")
        return <VoiceSettings {...configProps} />;
      if (route.path === "settings/search")
        return <SearchSettings {...configProps} />;
      return <GeneralSettings {...configProps} />;
    default:
      return null;
  }
}
