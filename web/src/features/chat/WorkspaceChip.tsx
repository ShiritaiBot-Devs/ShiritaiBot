import * as Menu from "@radix-ui/react-dropdown-menu";
import type { ChatWorkspaceInfo } from "../../api/types";
import { FolderOpen, RotateCcw } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { desktop } from "../../components/DesktopTitleBar";
import type { PageProps } from "../../pages/common";
import { ActionDialog } from "../../ui/workspace";
import { ComposerMenu } from "./ComposerMenu";
import { useWorkspaceChange } from "./chatWorkspace";

export function WorkspaceChip({
  client,
  act,
  session,
  disabled,
  data,
}: PageProps & {
  session: string;
  disabled: boolean;
  data?: ChatWorkspaceInfo;
}) {
  const { t } = useTranslation(["composer", "common"]);
  const { mutateAsync, isPending: saving } = useWorkspaceChange(client);
  const [open, setOpen] = useState(false);
  const [path, setPath] = useState("");
  const [suggestions, setSuggestions] = useState<string[] | null>(null);
  const display = data?.custom
    ? data.path.split(/[\\/]/).filter(Boolean).at(-1) || data.path
    : t("defaultWorkspace");

  async function save(value: string, create = false) {
    if (saving) return;
    await act(async () => {
      const result = await mutateAsync({ session, path: value, create });
      if ("missing" in result) {
        setPath(result.path);
        setSuggestions(result.suggestions);
        setOpen(true);
      } else {
        setOpen(false);
      }
    }, "");
  }

  async function choose() {
    setSuggestions(null);
    if (desktop) {
      const folder = await desktop.selectFolder(data?.path);
      if (folder) await save(folder);
    } else {
      setPath(data?.custom ? data.path : "");
      setOpen(true);
    }
  }

  return (
    <>
      <ComposerMenu
        label={t("workspace")}
        display={display}
        icon={<FolderOpen size={15} />}
        disabled={disabled || saving}
      >
        <Menu.Item onSelect={() => void choose()}>
          <FolderOpen size={15} />
          {t("changeWorkspace")}
        </Menu.Item>
        <Menu.Item disabled={!data?.custom} onSelect={() => void save("")}>
          <RotateCcw size={15} />
          {t("resetWorkspace")}
        </Menu.Item>
      </ComposerMenu>
      <ActionDialog
        title={t(suggestions ? "workspaceMissing" : "workspace")}
        closeLabel={t("common:close")}
        open={open}
        onOpenChange={(value) => {
          if (!saving) setOpen(value);
        }}
      >
        <form
          className="grid gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            event.stopPropagation();
            if (path.trim()) void save(path.trim(), suggestions !== null);
          }}
        >
          {suggestions ? (
            <>
              <code className="break-all">{path}</code>
              {suggestions.length > 0 && (
                <div className="grid gap-2">
                  <small>{t("workspaceSuggestions")}</small>
                  {suggestions.map((item) => (
                    <button
                      type="button"
                      key={item}
                      disabled={saving}
                      onClick={() => void save(item)}
                    >
                      {item}
                    </button>
                  ))}
                </div>
              )}
            </>
          ) : (
            <label>
              {t("serverWorkspace")}
              <input
                value={path}
                onChange={(event) => setPath(event.target.value)}
              />
            </label>
          )}
          <button
            type="submit"
            className="primary"
            disabled={saving || !path.trim()}
          >
            {t(suggestions ? "createWorkspace" : "useWorkspace")}
          </button>
        </form>
      </ActionDialog>
    </>
  );
}
