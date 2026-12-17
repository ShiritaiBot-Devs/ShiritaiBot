import * as Popover from "@radix-ui/react-popover";
import { useQuery } from "@tanstack/react-query";
import {
  Check,
  ChevronDown,
  Folder,
  FolderOpen,
  Plus,
  Search,
  X,
} from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../../api/client";
import { LoadingBar } from "../../components/LoadingBar";
import "./workspace-picker.css";

function nameOf(path: string) {
  return path.split(/[\\/]/).filter(Boolean).at(-1) || path;
}

interface PickerProps {
  client: ApiClient;
  session: string;
  current: string;
  disabled: boolean;
  onSelect: (path: string) => void;
  onAdd: () => void;
}

export function WorkspacePicker({
  client,
  session,
  current,
  disabled,
  onSelect,
  onAdd,
}: PickerProps) {
  const { t } = useTranslation("composer");
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (disabled) setOpen(false);
  }, [disabled]);
  return (
    <Popover.Root open={open && !disabled} onOpenChange={setOpen}>
      <Popover.Trigger
        type="button"
        className="thread-chip"
        aria-label={t("workspace")}
        title={current || t("defaultWorkspace")}
        disabled={disabled}
      >
        <FolderOpen size={15} />
        <span>{current ? nameOf(current) : t("defaultWorkspace")}</span>
        <ChevronDown size={12} aria-hidden="true" />
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          className="thread-menu workspace-picker"
          aria-label={t("changeWorkspace")}
          side="top"
          align="start"
          sideOffset={6}
          collisionPadding={10}
        >
          <WorkspaceSearch
            client={client}
            session={session}
            current={current}
            onSelect={(path) => {
              setOpen(false);
              if (path !== current) onSelect(path);
            }}
            onAdd={() => {
              setOpen(false);
              onAdd();
            }}
          />
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

function WorkspaceSearch({
  client,
  session,
  current,
  onSelect,
  onAdd,
}: Omit<PickerProps, "disabled">) {
  const { t } = useTranslation(["composer", "chat"]);
  const [term, setTerm] = useState("");
  const [index, setIndex] = useState(0);
  const list = useRef<HTMLDivElement>(null);
  const id = useId();
  const { data, isPending, error } = useQuery({
    queryKey: ["web-workspaces", session],
    queryFn: () => client.webWorkspaces(session),
    retry: false,
  });
  const paths = Array.from(new Set([...(data ?? []), current].filter(Boolean)));
  const names = paths.map(nameOf);
  const query = term.trim().toLocaleLowerCase();
  const matches = paths.filter((path) =>
    path.toLocaleLowerCase().includes(query),
  );
  const active = Math.min(index, matches.length - 1);
  useEffect(() => {
    list.current?.children[active]?.scrollIntoView({ block: "nearest" });
  }, [active, term]);

  return (
    <>
      <div className="workspace-search">
        <Search size={15} aria-hidden="true" />
        <input
          role="combobox"
          autoComplete="off"
          aria-autocomplete="list"
          aria-expanded
          aria-controls={id}
          aria-activedescendant={active < 0 ? undefined : id + active}
          aria-label={t("searchWorkspace")}
          placeholder={t("searchWorkspace")}
          value={term}
          onChange={(event) => {
            setTerm(event.target.value);
            setIndex(0);
          }}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing) return;
            if (event.key === "Enter") {
              event.preventDefault();
              if (active >= 0) onSelect(matches[active]);
            }
            if (
              matches.length &&
              (event.key === "ArrowDown" || event.key === "ArrowUp")
            ) {
              event.preventDefault();
              setIndex(
                (active +
                  (event.key === "ArrowDown" ? 1 : -1) +
                  matches.length) %
                  matches.length,
              );
            }
          }}
        />
      </div>
      <div
        className="workspace-results"
        role="listbox"
        id={id}
        ref={list}
        aria-label={t("workspace")}
      >
        {matches.map((path, i) => {
          const name = nameOf(path);
          const duplicate = names.indexOf(name) !== names.lastIndexOf(name);
          return (
            <button
              key={path}
              type="button"
              tabIndex={-1}
              id={id + i}
              role="option"
              aria-selected={path === current}
              data-active={active === i}
              title={path}
              onPointerMove={(event) => {
                if (event.pointerType === "mouse") setIndex(i);
              }}
              onClick={() => onSelect(path)}
            >
              <Folder size={16} />
              <span>
                {name}
                {duplicate && (
                  <small dir="rtl">
                    <bdi dir="ltr">{path}</bdi>
                  </small>
                )}
              </span>
              {path === current && <Check size={16} />}
            </button>
          );
        })}
      </div>
      {isPending ? (
        <LoadingBar label={t("chat:workspace.loading")} />
      ) : error ? (
        <small role="alert">{error.message}</small>
      ) : (
        !matches.length && (
          <small role="status">
            {t(term ? "workspaceNoMatch" : "noWorkspaces")}
          </small>
        )
      )}
      <div className="workspace-picker-actions">
        <button type="button" onClick={onAdd}>
          <Plus size={16} />
          {t("addWorkspace")}
        </button>
        <button
          type="button"
          aria-pressed={!current}
          onClick={() => onSelect("")}
        >
          <X size={16} />
          <span>{t("resetWorkspace")}</span>
          {!current && <Check size={16} />}
        </button>
      </div>
    </>
  );
}
