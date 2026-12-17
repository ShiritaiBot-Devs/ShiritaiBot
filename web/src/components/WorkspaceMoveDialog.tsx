import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { WebChat } from "../api/types";
import type { SessionItem } from "../lib/sessions";
import { ChoiceMenu } from "../ui/ChoiceMenu";
import { ActionDialog } from "../ui/workspace";
import { desktop } from "./DesktopTitleBar";

export function WorkspaceMoveDialog({
  item,
  chats,
  busy,
  saving,
  onMove,
  onClose,
}: {
  item: SessionItem;
  chats: WebChat[];
  busy: boolean;
  saving: boolean;
  onMove: (path: string) => Promise<void>;
  onClose: () => void;
}) {
  const { t } = useTranslation(["composer", "common"]);
  const current = item.workspace ?? "";
  const paths = new Set([
    "",
    ...chats.map((row) => row.workspace ?? ""),
    current,
  ]);
  const [choice, setChoice] = useState(current);
  const [path, setPath] = useState("");
  const [error, setError] = useState("");
  const target = choice === "other" ? path.trim() : choice;
  const disabled =
    saving || busy || target === current || (choice === "other" && !target);

  return (
    <ActionDialog
      open
      title={t("changeWorkspace")}
      closeLabel={t("common:close")}
      onOpenChange={(open) => {
        if (!open && !saving) onClose();
      }}
    >
      <form
        className="workspace-move"
        onSubmit={async (event) => {
          event.preventDefault();
          if (disabled) return;
          setError("");
          try {
            await onMove(target);
            onClose();
          } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
          }
        }}
      >
        <strong>{item.title}</strong>
        <ChoiceMenu
          label={t("workspace")}
          value={choice}
          disabled={saving || busy}
          options={[
            ...Array.from(paths, (value) => ({
              value,
              label: value || t("defaultWorkspace"),
              title: value || undefined,
            })),
            { value: "other", label: t("otherWorkspace") },
          ]}
          onChange={(value) => {
            setChoice(value);
            setError("");
          }}
        />
        {choice === "other" && (
          <label className="grid gap-2">
            {t("serverWorkspace")}
            <input
              value={path}
              disabled={saving}
              onChange={(event) => {
                setPath(event.target.value);
                setError("");
              }}
            />
            {desktop && (
              <button
                type="button"
                className="ui-quiet"
                disabled={saving}
                onClick={async () => {
                  const folder = await desktop?.selectFolder(
                    current || undefined,
                  );
                  if (folder) {
                    setPath(folder);
                    setError("");
                  }
                }}
              >
                {t("browseWorkspace")}
              </button>
            )}
          </label>
        )}
        <small>{t("workspaceEffect")}</small>
        {(busy || error) && (
          <p role="alert">{busy ? t("workspaceBusy") : error}</p>
        )}
        <div className="actions">
          <button type="button" disabled={saving} onClick={onClose}>
            {t("common:cancel")}
          </button>
          <button type="submit" className="primary" disabled={disabled}>
            {t("changeWorkspace")}
          </button>
        </div>
      </form>
    </ActionDialog>
  );
}
