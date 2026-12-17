import { PageHeader } from "../ui/primitives";
import { desktop } from "../components/DesktopTitleBar";
import { accelerator, useShortcuts } from "../lib/shortcuts";
import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Menu, Settings, X } from "lucide-react";
import type { PageProps } from "../pages/common";
import { ThreadView } from "../features/chat/ThreadView";
import { useThreadDirectory } from "../features/chat/threadDirectory";
import { settingsIndex } from "../features/settings/settingsSearch";
import { tx } from "../i18n";
import { readValue, writeValue } from "../lib/composer";
import { sessionRole, sessionTitle } from "../lib/sessions";
import {
  chatPath,
  features,
  settingsGroups,
  workspaceRoute,
} from "../router/workspaceNavigation";
import { IconButton, WorkspaceActionsHost, WorkspaceUI } from "../ui/workspace";
import { SegmentedControl } from "../ui/SegmentedControl";
import { ScrollArea } from "../ui/ScrollArea";
import { CommandPalette } from "../ui/CommandPalette";
import { WorkspaceSidebar } from "./WorkspaceSidebar";
import "./studio.css";
import "../features/settings/settings.css";

const hiddenKey = "shiritaibot-hidden-threads";
function readHidden(): Set<string> {
  try {
    const ids = JSON.parse(readValue(hiddenKey) || "[]");
    if (Array.isArray(ids))
      return new Set(ids.filter((id) => typeof id === "string"));
  } catch {
    // Ignore malformed preferences.
  }
  return new Set();
}

interface ThreadProps extends PageProps {
  session: string;
  draftSessions: string[];
  onSelectSession: (id: string) => void;
  onCreateSession: (id: string) => void;
  onForgetSession: (id: string) => void;
}
interface Props {
  chat: ThreadProps;
  route: ReturnType<typeof workspaceRoute>;
  children: ReactNode;
  saveBar: ReactNode;
  dirtyGroups: ReadonlySet<string>;
  pending: number;
  onSave?: () => void;
}
function entryLabel(page: string, alias?: string) {
  if (alias) return tx("shell:workspace." + alias);
  if (page === "skills" || page === "mcp")
    return tx("shell:capabilities." + page);
  return tx("shell:pages." + page + ".label");
}
export function ModernWorkspace({
  route,
  children,
  saveBar,
  dirtyGroups,
  pending,
  chat,
  onSave,
}: Props) {
  const { t, i18n } = useTranslation(["shell", "chat", "common"]);
  const { session, client, onSelectSession, draftSessions } = chat;
  const cache = useQueryClient();
  const { bindings } = useShortcuts();
  const directory = useThreadDirectory(client, draftSessions, session);
  const { data: threads, isFetching, isError } = directory.chats;
  const [hidden, setHidden] = useState(readHidden);
  const heading = useRef<HTMLHeadingElement>(null);
  // Only explicit navigation can restore a closed thread. Directory polling cannot.
  useEffect(() => {
    const id = route.session;
    if (!id) return;
    setHidden((previous) => {
      if (!previous.has(id)) return previous;
      const next = new Set(previous);
      next.delete(id);
      return next;
    });
  }, [route.session]);
  useEffect(() => {
    writeValue(hiddenKey, hidden.size ? JSON.stringify([...hidden]) : "");
  }, [hidden]);
  function closeThread(id: string) {
    setHidden((previous) => new Set(previous).add(id));
    if (workspaceRoute(location.hash).session === id) {
      history.replaceState(history.state, "", "#/chat");
      window.dispatchEvent(new HashChangeEvent("hashchange"));
      setDrawer(false);
    }
  }
  const role = sessionRole(directory.titles.get(session)?.channel ?? session);
  const [newChatKey, setNewChatKey] = useState(0);
  const [rail, setRail] = useState(false),
    [drawer, setDrawer] = useState(false),
    [palette, setPalette] = useState(false);
  const [host, setHost] = useState<HTMLDivElement | null>(null);
  const menu = useRef<HTMLButtonElement>(null);
  const scroll = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (scroll.current) scroll.current.scrollTop = 0;
  }, [route.path]);
  useEffect(() => {
    const root = scroll.current;
    if (!root || !route.field) return;
    const label = tx(route.field);
    const reveal = () => {
      const row = Array.from(
        root.querySelectorAll<HTMLElement>(".setting-row"),
      ).find(
        (el) =>
          el.querySelector(".setting-label")?.textContent?.trim() === label,
      );
      const destination =
        row ??
        Array.from(
          root.querySelectorAll<HTMLElement>("h2,h3,button[aria-label]"),
        ).find(
          (el) =>
            (el.getAttribute("aria-label") ?? el.textContent)?.trim() === label,
        );
      if (!destination) return;
      for (
        let parent = destination.parentElement;
        parent;
        parent = parent.parentElement
      )
        if (parent instanceof HTMLDetailsElement) parent.open = true;
      destination.scrollIntoView({ block: "center" });
      destination.dataset.searchHit = "true";
      return true;
    };
    if (reveal()) return;
    const observer = new MutationObserver(() => {
      if (reveal()) observer.disconnect();
    });
    observer.observe(root, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [route.field, route.path, route.view]);
  const last = useRef(chatPath(session));
  useEffect(() => {
    if (!route.settings)
      last.current = route.path === "chat" ? chatPath(session) : route.path;
    setDrawer(false);
  }, [route.path, route.settings, session]);
  useEffect(() => {
    if (
      route.path !== "chat" ||
      !threads ||
      isFetching ||
      isError ||
      !session.startsWith("web:") ||
      draftSessions.includes(session) ||
      threads.some((row) => row.id === session)
    )
      return;
    const fallback = threads.find((row) => row.pinned) ?? threads[0];
    const next = fallback?.id ?? "";
    if (session !== next) onSelectSession(next);
  }, [
    route.path,
    threads,
    isFetching,
    isError,
    session,
    draftSessions,
    onSelectSession,
  ]);
  const go = (path: string) => {
    setPalette(false);
    setDrawer(false);
    if (route.session && path === chatPath(route.session))
      heading.current?.focus();
    location.hash = "/" + path;
  };
  function newThread() {
    setNewChatKey((key) => key + 1);
    go("chat");
  }
  const [focusNewChat, setFocusNewChat] = useState(false);
  useEffect(
    () =>
      desktop?.onPetAction?.((action, target) => {
        if (action === "approvals") {
          setFocusNewChat(false);
          go("monitor/approvals");
          return;
        }
        if (target) {
          // Even the first in-flight directory request may predate the pet's chat.
          setFocusNewChat(false);
          const directory = { queryKey: ["web-chats"] };
          void cache
            .cancelQueries(directory)
            .then(() => cache.invalidateQueries(directory));
          void cache.invalidateQueries({ queryKey: ["history", target] });
          go(chatPath(target));
          return;
        }
        // Reuse an open new-chat composer so its draft and attachments survive.
        setFocusNewChat(true);
        go("chat");
      }),
    [cache],
  );
  useEffect(() => {
    if (focusNewChat && route.path === "chat" && !session) {
      document
        .querySelector<HTMLTextAreaElement>(".thread-composer textarea")
        ?.focus();
      setFocusNewChat(false);
    }
  }, [focusNewChat, route.path, session]);
  useEffect(() => {
    function key(event: KeyboardEvent) {
      if (
        event.defaultPrevented ||
        event.isComposing ||
        event.repeat ||
        (!event.ctrlKey &&
          !event.metaKey &&
          !event.altKey &&
          !/^F\d/.test(event.key)) ||
        document.querySelector(
          'dialog[open],[role="dialog"][data-state="open"],[role="menu"][data-state="open"]',
        )
      )
        return;
      const key = accelerator(event);
      if (!key) return;
      if (key === bindings.save && onSave) {
        event.preventDefault();
        onSave();
        return;
      }
      if (
        event.target instanceof HTMLElement &&
        (event.target.isContentEditable ||
          event.target.closest("input,textarea,select"))
      )
        return;
      if (key === bindings.search) {
        event.preventDefault();
        setPalette(true);
      }
      if (key === bindings.settings) {
        event.preventDefault();
        go("settings/general");
      }
      if (key === bindings.newChat) {
        event.preventDefault();
        newThread();
      }
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  });
  const fields = useMemo(settingsIndex, [i18n.language]);
  const commands = [
    ...[...features, ...settingsGroups].flatMap((group) =>
      group.entries.map(([path, page, alias]) => ({
        path,
        label:
          tx("shell:workspace." + group.id) +
          (group.entries.length > 1 ? " · " + entryLabel(page, alias) : ""),
        keywords: path + " " + entryLabel(page, alias),
      })),
    ),
    ...fields
      .filter((row) => row.field)
      .map((row) => ({
        path:
          row.path +
          "?" +
          new URLSearchParams({
            field: row.field!,
            ...(row.tab ? { view: row.tab } : {}),
          }),
        label: tx("shell:workspace." + row.id) + " · " + row.label,
        keywords: row.keywords,
      })),
    ...directory.groups.flatMap((group) =>
      group.items.map((item) => ({
        path: chatPath(item.id),
        label: item.title,
        keywords: group.label + " " + item.id,
      })),
    ),
  ];
  const sidebar = (
    <WorkspaceSidebar
      route={route}
      directory={directory}
      hidden={hidden}
      onClose={closeThread}
      dirty={dirtyGroups}
      pending={pending}
      go={go}
      onBack={() => go(last.current)}
      onSearch={() => {
        setDrawer(false);
        setPalette(true);
      }}
      onNew={newThread}
      onDelete={async (id) => {
        await directory.remove(id);
        desktop?.forgetPetSession?.(id);
        chat.onForgetSession(id);
      }}
    />
  );
  const entries = route.group?.entries ?? [];
  const about = route.path === "settings/about";
  return (
    <WorkspaceUI>
      <div className="studio" data-rail={rail}>
        <div className="studio-docked">{sidebar}</div>
        <main className="studio-main" data-about={about || undefined}>
          <header className="studio-heading">
            <button
              type="button"
              className="work-icon"
              ref={menu}
              aria-label={t("chat:workspace.sessions")}
              onClick={() =>
                matchMedia("(max-width:859px)").matches
                  ? setDrawer(true)
                  : setRail(!rail)
              }
            >
              <Menu size={17} />
            </button>
            {!about && (
              <h1 ref={heading} tabIndex={-1}>
                {route.settings
                  ? t("pages.settings.label")
                  : route.group
                    ? tx("shell:workspace." + route.group.id)
                    : directory.titles.get(session)?.title ||
                      (session
                        ? sessionTitle(session)
                        : t("chat:workspace.newChat"))}
              </h1>
            )}
            {route.session &&
              ["private", "unresolved", "background"].includes(role) && (
                <IconButton
                  label={t("common:close")}
                  onClick={() => closeThread(session)}
                >
                  <X size={16} />
                </IconButton>
              )}
            {route.group?.id === "library" && (
              <IconButton
                label={t("workspace.storage")}
                onClick={() =>
                  go(
                    route.page === "memory"
                      ? "settings/storage"
                      : "settings/" + route.page,
                  )
                }
              >
                <Settings size={16} />
              </IconButton>
            )}
            <div className="studio-actions" ref={setHost} />
          </header>
          {route.path === "chat" ? (
            <ThreadView
              key={session || newChatKey}
              {...chat}
              groupEnabled={directory.groupEnabled}
              running={directory.running.has(session)}
              approvals={directory.pending.filter(
                (row) => row.scope === session,
              )}
              loadError={directory.chats.error?.message}
            />
          ) : (
            <ScrollArea className="studio-scroll" ref={scroll}>
              <div className="studio-page" data-settings={route.settings}>
                {route.group && !about && (
                  <PageHeader
                    title={tx("shell:workspace." + route.group.id)}
                    description={tx("shell:workspace.intro." + route.group.id)}
                  >
                    {!route.settings && entries.length > 1 && (
                      <nav className="studio-section-tabs">
                        <SegmentedControl
                          label={tx("shell:workspace." + route.group!.id)}
                          value={route.path}
                          onChange={go}
                          options={entries.map(([value, page, alias]) => ({
                            value,
                            label: entryLabel(page, alias),
                          }))}
                        />
                      </nav>
                    )}
                  </PageHeader>
                )}
                {["settings/mcp", "settings/skills"].includes(route.path) && (
                  <button
                    className="collection-back"
                    onClick={() => go("settings/capabilities")}
                  >
                    ←{" "}
                    {t("workspace.backList", {
                      title: t("workspace.capabilities"),
                    })}
                  </button>
                )}
                <WorkspaceActionsHost.Provider
                  key={[route.path, route.field, route.view].join(":")}
                  value={host}
                >
                  {children}
                </WorkspaceActionsHost.Provider>
              </div>
            </ScrollArea>
          )}
          {saveBar}
        </main>
        <Dialog.Root open={drawer} onOpenChange={setDrawer}>
          <Dialog.Portal>
            <Dialog.Overlay className="work-overlay studio-drawer-overlay" />
            <Dialog.Content
              className="studio-drawer"
              aria-describedby={undefined}
              onCloseAutoFocus={(e) => {
                e.preventDefault();
                menu.current?.focus();
              }}
            >
              <Dialog.Title className="sr-only">
                {t("chat:workspace.sessions")}
              </Dialog.Title>
              <Dialog.Close asChild>
                <button
                  className="studio-drawer-close work-icon"
                  aria-label={t("common:close")}
                >
                  <X size={16} />
                </button>
              </Dialog.Close>
              {sidebar}
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>
        <CommandPalette
          open={palette}
          commands={commands}
          go={go}
          onOpenChange={setPalette}
        />
      </div>
    </WorkspaceUI>
  );
}
