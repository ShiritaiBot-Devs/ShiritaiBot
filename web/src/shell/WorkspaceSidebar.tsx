import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  ArrowLeft,
  ChevronRight,
  Pin,
  Plus,
  Search,
  Settings,
  X,
} from "lucide-react";
import {
  sessionTitle,
  type SessionItem,
  type SessionGroupKey,
} from "../lib/sessions";
import type { useThreadDirectory } from "../features/chat/threadDirectory";
import { ChatSessionActions } from "../components/ChatSessionActions";
import { SessionGroupRows } from "../components/SessionGroupRows";
import { BrandWordmark } from "../components/BrandWordmark";
import { Collapse } from "../ui/Collapse";
import { IconButton } from "../ui/workspace";
import {
  features,
  chatPath,
  type workspaceRoute,
} from "../router/workspaceNavigation";
import { SettingsNavigation } from "./SettingsNavigation";
import { tx } from "../i18n";

export function WorkspaceSidebar({
  route,
  directory,
  go,
  onNew,
  onSearch,
  onBack,
  hidden,
  onClose,
  onDelete,
  dirty,
  pending,
}: {
  route: ReturnType<typeof workspaceRoute>;
  directory: ReturnType<typeof useThreadDirectory>;
  go: (path: string) => void;
  onNew: () => void;
  onSearch: () => void;
  onBack: () => void;
  hidden: ReadonlySet<string>;
  onClose: (id: string) => void;
  onDelete: (id: string) => Promise<void>;
  dirty: ReadonlySet<string>;
  pending: number;
}) {
  const { t } = useTranslation(["chat", "shell", "common"]);
  const FooterIcon = route.settings ? ArrowLeft : Settings;
  const footerLabel = t(
    route.settings ? "shell:workspace.back" : "shell:pages.settings.label",
  );
  const [closed, setClosed] = useState<Set<SessionGroupKey>>(
    () =>
      new Set([
        "private",
        "group",
        "feishu-private",
        "feishu-group",
        "background",
      ]),
  );
  // A legacy deep link may have no matching row in the latest user directory.
  const dismissed = Array.from(
    hidden,
    (id): SessionItem =>
      directory.titles.get(id) ?? { id, title: sessionTitle(id) },
  );
  return (
    <aside className="studio-sidebar">
      <div className="studio-brand">
        <img src="/icon.png" alt="" width="24" height="24" />
        <BrandWordmark />
        {!route.settings && (
          <IconButton label={t("shell:workspace.find")} onClick={onSearch}>
            <Search size={16} />
          </IconButton>
        )}
      </div>
      {!route.settings && (
        <button className="studio-new" onClick={onNew} title={t("sidebar.new")}>
          <Plus size={16} />
          <span>{t("sidebar.new")}</span>
        </button>
      )}
      {route.settings ? (
        <SettingsNavigation active={route.group?.id} dirty={dirty} go={go} />
      ) : (
        <nav className="studio-pages">
          {features.map(({ id, entries, icon: Icon }) => {
            const label = tx("shell:workspace." + id);
            return (
              <button
                key={id}
                aria-label={label}
                title={label}
                aria-current={route.group?.id === id ? "page" : undefined}
                onClick={() => go(entries[0][0])}
              >
                <Icon size={16} />
                <span>{label}</span>
                {dirty.has(id) && (
                  <i
                    className="studio-dirty"
                    aria-label={t("shell:config.unsaved")}
                  />
                )}
                {id === "monitor" && pending > 0 && <small>{pending}</small>}
              </button>
            );
          })}
        </nav>
      )}
      {!route.settings && (
        <nav
          className="work-scroll-area studio-threads"
          aria-label={t("sidebar.list")}
        >
          {directory.groups.map((source) => {
            const group = {
              ...source,
              items: source.items.filter((item) => !hidden.has(item.id)),
            };
            if (!group.items.length) return null;
            const folded = closed.has(group.key);
            return (
              <section key={group.key}>
                <button
                  className="studio-group"
                  aria-expanded={!folded}
                  onClick={() =>
                    setClosed((prev) => {
                      const next = new Set(prev);
                      if (next.has(group.key)) next.delete(group.key);
                      else next.add(group.key);
                      return next;
                    })
                  }
                >
                  <ChevronRight className="work-chevron" size={14} />
                  {group.label}
                  <small>{group.items.length}</small>
                </button>
                <Collapse open={!folded}>
                  <SessionGroupRows group={group}>
                    {(item) => (
                      <div
                        className="studio-thread"
                        key={item.id}
                        data-current={route.session === item.id}
                      >
                        <button
                          title={item.title}
                          aria-current={
                            route.session === item.id ? "page" : undefined
                          }
                          onClick={() => go(chatPath(item.id))}
                        >
                          {item.pinned && <Pin size={12} />}
                          <span>{item.title}</span>
                          {directory.running.has(item.id) && (
                            <i
                              className="studio-dirty"
                              aria-label={t("sidebar.running")}
                            />
                          )}
                          {directory.pending.some(
                            (row) => row.scope === item.id,
                          ) && (
                            <small aria-label={t("sidebar.pending")}>!</small>
                          )}
                        </button>
                        {["private", "unresolved", "background"].includes(
                          group.key,
                        ) && (
                          <IconButton
                            className="chat-more"
                            label={t("common:close") + " · " + item.title}
                            onClick={() => onClose(item.id)}
                          >
                            <X size={15} />
                          </IconButton>
                        )}
                        {item.id.startsWith("web:") && (
                          <ChatSessionActions
                            item={item}
                            onDelete={onDelete}
                            onUpdate={directory.update}
                          />
                        )}
                      </div>
                    )}
                  </SessionGroupRows>
                </Collapse>
              </section>
            );
          })}
          {dismissed.length > 0 && (
            <details>
              <summary className="studio-group">
                {t("sidebar.closed")} ({dismissed.length})
              </summary>
              {dismissed.map((item) => (
                <div className="studio-thread" key={item.id}>
                  <button title={item.id} onClick={() => go(chatPath(item.id))}>
                    <span>
                      {item.user && item.user.label + " · "}
                      {item.title}
                    </span>
                  </button>
                </div>
              ))}
            </details>
          )}
        </nav>
      )}
      <button
        type="button"
        className="studio-footer"
        aria-label={footerLabel}
        title={footerLabel}
        onClick={route.settings ? onBack : () => go("settings/general")}
      >
        <FooterIcon size={16} aria-hidden="true" />
        <span>{footerLabel}</span>
      </button>
    </aside>
  );
}
