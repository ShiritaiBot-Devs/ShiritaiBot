import {
  Sun,
  Mic,
  Globe,
  Smile,
  MonitorCog,
  Info,
  Keyboard,
  Brain,
  Network,
  Orbit,
  Activity,
  BookOpen,
  Bot,
  CalendarDays,
  Cable,
  Database,
  MessagesSquare,
  Puzzle,
  Radio,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
  Workflow,
  Wrench,
  Users,
} from "lucide-react";
import { pageFromHash, type PageId } from "../navigation";
import type { LucideIcon } from "lucide-react";

export function chatPath(session: string) {
  return session ? "chat/" + encodeURIComponent(session) : "chat";
}

export function usersPath(adapter: string, view: "private" | "group") {
  return "settings/users?" + new URLSearchParams({ view, adapter });
}

type Destination = [path: string, page: PageId, label?: string];
export interface WorkspaceGroup {
  id: string;
  icon: LucideIcon;
  entries: Destination[];
}
export const features: WorkspaceGroup[] = [
  { id: "routines", icon: CalendarDays, entries: [["routines", "routine"]] },
  { id: "watches", icon: Radio, entries: [["watches", "watches"]] },
  {
    id: "library",
    icon: BookOpen,
    entries: [
      ["library/memory", "memory"],
      ["library/knowledge", "knowledge"],
      ["library/memes", "memes"],
    ],
  },
  { id: "starMap", icon: Orbit, entries: [["memory-star-map", "starMap"]] },
  {
    id: "monitor",
    icon: Activity,
    entries: [
      ["monitor/overview", "overview"],
      ["monitor/approvals", "approvals", "reviews"],
      ["monitor/logs", "logs", "logs"],
      ["monitor/subagents", "subagents"],
    ],
  },
];
export const settingsSections = [
  {
    id: "application",
    pages: ["general", "appearance", "shortcuts", "persona", "limits"],
  },
  {
    id: "abilities",
    pages: [
      "models",
      "channels",
      "users",
      "capabilities",
      "collaboration",
      "tooling",
      "agents",
      "plugins",
      "search",
      "voice",
    ],
  },
  { id: "data", pages: ["memory", "knowledge", "memes", "security", "about"] },
];
export const settingsGroups: WorkspaceGroup[] = [
  {
    id: "general",
    icon: Settings,
    entries: [["settings/general", "settings"]],
  },
  {
    id: "appearance",
    icon: Sun,
    entries: [["settings/appearance", "settings"]],
  },
  {
    id: "shortcuts",
    icon: Keyboard,
    entries: [["settings/shortcuts", "settings"]],
  },
  {
    id: "persona",
    icon: MessagesSquare,
    entries: [["settings/persona", "settings"]],
  },
  { id: "models", icon: Bot, entries: [["settings/models", "models"]] },
  {
    id: "limits",
    icon: SlidersHorizontal,
    entries: [["settings/limits", "settings"]],
  },
  { id: "users", icon: Users, entries: [["settings/users", "users"]] },
  { id: "channels", icon: Cable, entries: [["settings/channels", "adapters"]] },
  {
    id: "collaboration",
    icon: Workflow,
    entries: [["settings/collaboration", "settings", "collaboration"]],
  },
  {
    id: "capabilities",
    icon: ShieldCheck,
    entries: [["settings/capabilities", "approvals"]],
  },
  {
    id: "tooling",
    icon: Wrench,
    entries: [
      ["settings/mcp", "mcp"],
      ["settings/skills", "skills"],
    ],
  },
  { id: "agents", icon: Network, entries: [["settings/agents", "subagents"]] },
  { id: "plugins", icon: Puzzle, entries: [["settings/plugins", "plugins"]] },
  { id: "voice", icon: Mic, entries: [["settings/voice", "settings"]] },
  { id: "search", icon: Globe, entries: [["settings/search", "settings"]] },
  {
    id: "memory",
    icon: Brain,
    entries: [["settings/storage/memory", "memory"]],
  },
  {
    id: "knowledge",
    icon: Database,
    entries: [["settings/storage/knowledge", "knowledge"]],
  },
  { id: "memes", icon: Smile, entries: [["settings/storage/memes", "memes"]] },
  {
    id: "security",
    icon: MonitorCog,
    entries: [["settings/security", "settings"]],
  },
  { id: "about", icon: Info, entries: [["settings/about", "settings"]] },
];
const aliases: Record<string, string> = {
  events: "monitor/overview",
  "monitor/events": "monitor/overview",
  subagents: "settings/agents",
  "settings/storage": "settings/storage/memory",
  "settings/knowledge": "settings/storage/knowledge",
  "settings/memes": "settings/storage/memes",
};
const groups = [...features, ...settingsGroups];
export function pathForPage(page: PageId) {
  if (page === "subagents") return "settings/agents";
  return (
    groups
      .flatMap((group) => group.entries)
      .find((entry) => entry[1] === page)?.[0] ?? "chat"
  );
}
export function workspaceRoute(hash: string) {
  const [pathname, query] = hash.replace(/^#\/?/, "").split("?", 2);
  const tab = new URLSearchParams(query).get("tab");
  const path =
    ["subagents", "settings", "settings/agents"].includes(pathname) &&
    tab === "plugins"
      ? "settings/plugins"
      : ["approvals", "settings", "settings/capabilities"].includes(pathname) &&
          (tab === "skills" || tab === "mcp")
        ? "settings/" + tab
        : (aliases[pathname] ?? pathname);
  const sessionPart = /^chat\/([^/]+)$/.exec(path)?.[1];
  let session: string | undefined;
  if (sessionPart) {
    try {
      session = decodeURIComponent(sessionPart);
    } catch {
      /* Invalid link encoding. */
    }
  }
  const canonical =
    !path || path.startsWith("token=") || path.startsWith("chat/")
      ? "chat"
      : groups.some((g) => g.entries.some((e) => e[0] === path))
        ? path
        : pathForPage(pageFromHash(hash));
  const group = groups.find((g) => g.entries.some((e) => e[0] === canonical));
  const entry = group?.entries.find((e) => e[0] === canonical);
  return {
    path: canonical,
    field: new URLSearchParams(query).get("field"),
    view: new URLSearchParams(query).get("view"),
    session,
    page: entry?.[1] ?? ("chat" as PageId),
    group,
    settings: canonical.startsWith("settings/"),
  };
}
