import { useCallback, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { ArrowLeft, Trash2, type LucideIcon } from "lucide-react";
import { EmptyState } from "./EmptyState";
import { IconButton, OpenSettingsButton } from "./workspace";
import "./settings-collection.css";

export type InstanceStatus = {
  tone: "neutral" | "online" | "warning" | "error";
  label: string;
};
export function useInstanceDraft<T extends { id: string }>(
  items: T[],
  change: (next: T[], previous?: T, replacement?: T) => void,
) {
  const [open, setOpen] = useState(() =>
    new URLSearchParams(location.hash.split("?")[1]).has("field"),
  );
  const [selection, setSelection] = useState({ id: "", index: 0 });
  const select = useCallback((id: string, position = -1) => {
    setSelection({ id, index: position });
    setOpen(true);
  }, []);
  const found =
    items[selection.index]?.id === selection.id
      ? selection.index
      : items.findIndex((row) => row.id === selection.id);
  const index =
    found < 0
      ? Math.max(0, Math.min(selection.index, items.length - 1))
      : found;
  return {
    open,
    setOpen,
    index,
    item: items[index],
    select,
    selectIndex: (i: number) => select(items[i].id, i),
    add(next: T) {
      change([...items, next], undefined, next);
      select(next.id, items.length);
    },
    edit(next: T) {
      change(
        items.map((item, i) => (i === index ? next : item)),
        items[index],
        next,
      );
      select(next.id, index);
    },
    remove() {
      const next = items.filter((_, i) => i !== index);
      const position = Math.max(0, Math.min(index, next.length - 1));
      change(next, items[index]);
      select(next[position]?.id ?? "", position);
      setOpen(false);
    },
  };
}

export function SettingsCollection({
  open: controlled,
  onOpenChange,
  rowActions,
  title,
  items,
  index,
  onSelect,
  add,
  toolbar,
  actions,
  onRemove,
  empty,
  icon,
  children,
}: {
  open?: boolean;
  onOpenChange?: (value: boolean) => void;
  rowActions?: (index: number) => ReactNode;
  title: string;
  items: {
    id: string;
    name?: string;
    subtitle?: string;
    status: InstanceStatus;
  }[];
  index: number;
  onSelect: (index: number) => void;
  add?: ReactNode;
  toolbar?: ReactNode;
  actions?: ReactNode;
  onRemove?: () => void;
  empty: string;
  icon: LucideIcon;
  children: ReactNode;
}) {
  const { t } = useTranslation(["common", "shell"]);
  const row = items[index];
  const [local, setLocal] = useState(false);
  const setOpen = onOpenChange ?? setLocal;
  const showDetail = (controlled ?? local) && row;
  return (
    <section className="settings-collection">
      {showDetail ? (
        <section className="collection-detail">
          <header>
            <div>
              <button
                type="button"
                className="collection-back"
                onClick={() => setOpen(false)}
              >
                <ArrowLeft size={14} />
                {t("shell:workspace.backList", { title })}
              </button>
              <h3>
                <i
                  className="instance-dot"
                  data-tone={row.status.tone}
                  title={row.status.label}
                />
                {row.name || row.id || t("collection.new")}
              </h3>
            </div>
            <div className="instance-tools">
              {actions}
              {onRemove && (
                <IconButton
                  className="work-danger"
                  label={t("collection.remove")}
                  onClick={() => {
                    onRemove();
                    setOpen(false);
                  }}
                >
                  <Trash2 size={15} />
                </IconButton>
              )}
            </div>
          </header>
          <div key={index}>{children}</div>
        </section>
      ) : (
        <>
          <header>
            <h2>{title}</h2>
            {add}
          </header>
          {toolbar}
          {items.length ? (
            <ul className="collection-list" aria-label={title}>
              {items.map((item, i) => (
                <li key={i}>
                  <i
                    className="instance-dot"
                    data-tone={item.status.tone}
                    title={item.status.label}
                  />
                  <div className="collection-copy">
                    <strong>
                      {item.name || item.id || t("collection.unnamed")}
                    </strong>
                    <small>{item.subtitle || item.status.label}</small>
                  </div>
                  <div className="instance-tools">
                    {rowActions?.(i)}
                    <OpenSettingsButton
                      name={item.name || item.id || t("collection.unnamed")}
                      onClick={() => {
                        onSelect(i);
                        setOpen(true);
                      }}
                    />
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState icon={icon} text={empty} />
          )}
        </>
      )}
    </section>
  );
}
