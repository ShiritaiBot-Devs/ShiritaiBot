import { useId, useState, type ReactNode } from "react";
import { Folder, FolderOpen } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { SessionGroup, SessionItem } from "../lib/sessions";
import "./session-folders.css";

interface WorkspaceDrop {
  dragging: SessionItem | null;
  onMove: (item: SessionItem, path: string) => void;
}

function SessionFolder({
  path,
  name,
  children,
  drop,
}: {
  path: string;
  name?: string;
  children: ReactNode;
  drop?: WorkspaceDrop;
}) {
  const { t } = useTranslation("composer");
  const [open, setOpen] = useState(true);
  const [over, setOver] = useState(false);
  const canDrop = drop?.dragging && (drop.dragging.workspace ?? "") !== path;
  const id = useId();
  const label =
    name ||
    path.split(/[\\/]/).filter(Boolean).at(-1) ||
    path ||
    t("defaultWorkspace");
  const Icon = open ? FolderOpen : Folder;
  return (
    <div
      className="session-folder"
      data-drop-target={(canDrop && over) || undefined}
      onDragOver={(event) => {
        if (!canDrop) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
        setOver(true);
      }}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null))
          setOver(false);
      }}
      onDrop={(event) => {
        if (!canDrop || !drop?.dragging) return;
        event.preventDefault();
        setOver(false);
        setOpen(true);
        drop.onMove(drop.dragging, path);
      }}
    >
      <button
        type="button"
        className="session-folder-toggle"
        aria-expanded={open}
        aria-controls={id}
        title={path || label}
        onClick={() => setOpen((value) => !value)}
      >
        <Icon size={15} aria-hidden="true" />
        <span>{label}</span>
      </button>
      <div id={id} className="session-folder-rows" hidden={!open}>
        {children}
      </div>
    </div>
  );
}

export function SessionGroupRows({
  group,
  children,
  drop,
}: {
  group: SessionGroup;
  children: (item: SessionItem) => ReactNode;
  drop?: WorkspaceDrop;
}) {
  if (group.key !== "local") {
    const users = new Map<string, SessionItem[]>();
    for (const item of group.items) {
      if (!item.user) continue;
      const items = users.get(item.user.id) ?? [];
      items.push(item);
      users.set(item.user.id, items);
    }
    return group.items.map((item) => {
      if (!item.user) return children(item);
      const rows = users.get(item.user.id)!;
      return rows[0] === item ? (
        <SessionFolder
          key={item.user.id}
          path={item.user.id}
          name={item.user.label}
        >
          {rows.map(children)}
        </SessionFolder>
      ) : null;
    });
  }
  const folders = new Map<string, SessionItem[]>();
  for (const item of group.items) {
    const path = item.workspace ?? "";
    const rows = folders.get(path);
    if (rows) rows.push(item);
    else folders.set(path, [item]);
  }
  return Array.from(folders, ([path, rows]) => (
    <SessionFolder key={path} path={path} drop={drop}>
      {rows.map(children)}
    </SessionFolder>
  ));
}
