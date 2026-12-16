import { ChoiceMenu } from "../../../ui/ChoiceMenu";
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
  const ids = [...new Set(value.split(/[\s,，]+/).filter(Boolean))]; // i18n: ok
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
          <ChoiceMenu
            label={t("dm.adapter")}
            value={instance}
            onChange={setInstance}
            options={adapters.map((a) => ({ value: a.id, label: a.id }))}
          />
        </label>
        {!group && (
          <label>
            {t("dm.list")}
            <ChoiceMenu
              label={t("dm.list")}
              value={list}
              onChange={setList}
              options={[
                { value: "friends", label: t("dm.allowlist") },
                { value: "ignore_users", label: t("dm.ignore") },
              ]}
            />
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
