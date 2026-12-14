import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import { RefreshCw, Save, Trash2 } from "lucide-react";
import type { MemeRecord } from "../../../api/types";
import type { GalleryProps } from "./MemeGallery";
import { ActionDialog, IconButton, SettingRow } from "../../../ui/workspace";
import { Toolbar } from "../../../ui/primitives";
import { MemeImage } from "../../../components/MemeImage";
import { currentLocale } from "../../../i18n";
export function MemeTile({
  client,
  act,
  row,
  categories,
}: GalleryProps & { row: MemeRecord }) {
  const { t } = useTranslation(["memes", "common"]);
  const cache = useQueryClient();
  const [open, setOpen] = useState(false),
    [confirm, setConfirm] = useState(false),
    [busy, setBusy] = useState(false),
    [draft, setDraft] = useState<string | null>(null);
  async function change(work: () => Promise<unknown>, message: string) {
    if (busy) return;
    setBusy(true);
    try {
      await act(work, message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <ActionDialog
      title={row.id}
      closeLabel={t("common:close")}
      open={open}
      onOpenChange={(next) => {
        if (!busy) {
          setOpen(next);
          setConfirm(false);
          setDraft(null);
        }
      }}
      trigger={
        <button className="sticker-tile" title={row.description || row.id}>
          <span className="sticker-thumb">
            <MemeImage client={client} id={row.id} />
          </span>
          <span>{row.description || row.id}</span>
          <small>{row.category}</small>
        </button>
      }
    >
      <div className="sticker-detail">
        <div className="sticker-preview">
          <MemeImage client={client} id={row.id} />
        </div>
        <small>
          {t(`sources.${row.source}`)} ·{" "}
          {new Date(row.created).toLocaleDateString(currentLocale())}
        </small>
        <SettingRow label={t("upload.category")}>
          <ChoiceMenu
            label={t("item.categoryLabel", { id: row.id })}
            disabled={busy}
            value={row.category}
            options={[
              ...(!categories.some((c) => c.name === row.category)
                ? [
                    {
                      value: row.category,
                      label: t("item.unconfigured", { category: row.category }),
                    },
                  ]
                : []),
              ...categories.map(({ name }) => ({ value: name, label: name })),
            ]}
            onChange={(category) => {
              void change(
                () => client.updateMeme(row.id, { category }),
                t("item.categoryUpdated"),
              );
            }}
          />
        </SettingRow>
        <SettingRow label={t("upload.description")} wide>
          <textarea
            aria-label={t("item.descriptionLabel", { id: row.id })}
            value={draft ?? row.description}
            maxLength={300}
            rows={3}
            disabled={busy}
            onChange={(e) => setDraft(e.target.value)}
          />
        </SettingRow>
        <Toolbar className="sticker-actions">
          <button
            type="button"
            className="primary"
            disabled={
              busy || !draft?.trim() || draft.trim() === row.description
            }
            onClick={() =>
              void change(async () => {
                await client.updateMeme(row.id, { description: draft!.trim() });
                setDraft(null);
              }, t("item.descriptionSaved"))
            }
          >
            <Save size={16} />
            {t("item.saveDescription")}
          </button>
          <button
            type="button"
            className="ui-quiet"
            aria-label={t("item.redescribeLabel")}
            disabled={busy}
            onClick={() =>
              void change(async () => {
                await client.describeMeme(row.id);
                setDraft(null);
              }, t("item.redescribed"))
            }
          >
            <RefreshCw size={16} />
            {t("item.redescribe")}
          </button>
          {confirm ? (
            <>
              <button
                disabled={busy}
                className="danger"
                onClick={() =>
                  void change(async () => {
                    await client.deleteMeme(row.id);
                    setOpen(false);
                    cache.removeQueries({ queryKey: ["meme-image", row.id] });
                  }, t("item.deleted"))
                }
              >
                {t("item.confirmDelete")}
              </button>
              <button disabled={busy} onClick={() => setConfirm(false)}>
                {t("cancel")}
              </button>
            </>
          ) : (
            <IconButton
              label={t("item.delete", { id: row.id })}
              disabled={busy}
              onClick={() => setConfirm(true)}
            >
              <Trash2 size={16} />
            </IconButton>
          )}
        </Toolbar>
      </div>
    </ActionDialog>
  );
}
