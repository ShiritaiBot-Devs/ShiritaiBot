import { ChoiceMenu } from "../../ui/ChoiceMenu";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Plus } from "lucide-react";
import { ActionDialog } from "../../ui/workspace";
import { sessionOptions } from "../../components/SessionPicker";
import type { SessionItem } from "../../lib/sessions";
import { localInputToIso, ownerTimeZone } from "../../lib/utils";
import type { RoutineKind } from "../../api/types";
import type { PageProps } from "../../pages/common";

export function CreateRoutineDialog({
  client,
  act,
  session,
  onSession,
  destinations,
  directory,
  onCreated,
}: PageProps & {
  session: string;
  onSession: (id: string) => void;
  destinations: string[];
  directory: ReadonlyMap<string, SessionItem>;
  onCreated: (id: string) => void;
}) {
  const { t } = useTranslation(["routine", "common"]);
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [kind, setKind] = useState<RoutineKind>("todo");
  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const data = new FormData(event.currentTarget);
    setPending(true);
    try {
      await act(async () => {
        await client.createRoutine({
          session,
          kind,
          title: String(data.get("title")),
          cron: String(data.get("cron") ?? ""),
          due: localInputToIso(String(data.get("due") ?? "")),
          timezone: ownerTimeZone(),
        });
        setOpen(false);
        onCreated(session);
      }, t("created"));
    } finally {
      setPending(false);
    }
  }
  return (
    <ActionDialog
      title={t("new.title")}
      closeLabel={t("common:close")}
      open={open}
      onOpenChange={(next) => {
        if (!pending) setOpen(next);
      }}
      trigger={
        <button
          className="primary"
          aria-label={t("create")}
          title={t("create")}
        >
          <Plus size={16} />
          {t("create")}
        </button>
      }
    >
      <form className="schedule-create" onSubmit={submit}>
        <label>
          {t("new.session")}
          <ChoiceMenu
            label={t("new.session")}
            value={session}
            onChange={onSession}
            options={sessionOptions({ ids: destinations, directory })}
          />
        </label>
        <label>
          {t("new.kind")}
          <ChoiceMenu
            label={t("new.kind")}
            value={kind}
            options={(
              ["todo", "event", "course", "reminder", "job"] as const
            ).map((value) => ({ value, label: t(`kinds.${value}`) }))}
            onChange={setKind}
          />
        </label>
        <label>
          {t("new.content")}
          <input required name="title" />
        </label>
        {kind === "job" ? (
          <label>
            Cron ({ownerTimeZone()})
            <input name="cron" required defaultValue="30 7 * * *" />
          </label>
        ) : (
          <label>
            {t("new.time")}
            <input
              name="due"
              type="datetime-local"
              required={kind !== "todo"}
            />
          </label>
        )}
        {kind === "course" && <small>{t("courseHint")}</small>}
        <button className="primary" disabled={pending}>
          {t("create")}
        </button>
      </form>
    </ActionDialog>
  );
}
