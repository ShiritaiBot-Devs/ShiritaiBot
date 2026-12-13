import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { AccessRow, AdapterConfig } from "../../../api/types";
import { ActionDialog } from "../../../ui/workspace";
import { validAccessId, type Membership } from "./access";

export function AddAccess({
  adapters,
  kind,
  adapter,
  close,
  add,
}: {
  adapters: AdapterConfig[];
  kind: AccessRow["kind"];
  adapter: string;
  close: () => void;
  add: (adapter: string, ids: string[], list: Membership) => void;
}) {
  const { t } = useTranslation(["adapters", "common"]);
  const group = kind === "group";
  const [instance, setInstance] = useState(adapter || adapters[0]?.id);
  const [list, setList] = useState<Membership>(group ? "groups" : "friends");
  const [value, setValue] = useState("");
  const item = adapters.find((a) => a.id === instance);
  const ids = [...new Set(value.split(/[\s,，]+/).filter(Boolean))];
  const invalid =
    item &&
    ids.find(
      (id) =>
        !validAccessId(item, kind, id) ||
        (list === "ignore_users" && id === item.owner_id),
    );
  const title = t(group ? "dm.addGroup" : "dm.addUser");
  return (
    <ActionDialog
      title={title}
      closeLabel={t("common:close")}
      open
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (item && ids.length && !invalid) add(item.id, ids, list);
        }}
      >
        <label>
          {t("dm.adapter")}
          <select
            value={instance}
            onChange={(e) => setInstance(e.target.value)}
          >
            {adapters.map((a) => (
              <option value={a.id} key={a.id}>
                {a.id}
              </option>
            ))}
          </select>
        </label>
        {!group && (
          <label>
            {t("dm.list")}
            <select
              value={list}
              onChange={(e) => setList(e.target.value as Membership)}
            >
              <option value="friends">{t("dm.allowlist")}</option>
              <option value="ignore_users">{t("dm.ignore")}</option>
            </select>
          </label>
        )}
        <label>
          {t(group ? "dm.groupId" : "dm.userId")}
          <textarea
            required
            rows={4}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder={t("common:onePerLine")}
          />
        </label>
        {item?.type === "qq_official" && (
          <small className="muted">{t("qqSetup.findId")}</small>
        )}
        {invalid && (
          <span role="alert">{t("dm.invalid", { id: invalid })}</span>
        )}
        <button
          type="submit"
          className="primary"
          disabled={!item || !ids.length || !!invalid}
        >
          {title}
        </button>
      </form>
    </ActionDialog>
  );
}
