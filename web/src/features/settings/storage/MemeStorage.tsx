import { useState } from "react";
import { SettingsCollection } from "../../../ui/SettingsCollection";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import { Smile, Plus, Trash2 } from "lucide-react";
import { MEME_FIELDS } from "../../../config/schema";
import type { ConfigPageProps } from "../../../pages/common";
import type { MemeCategory } from "../../../api/types";
import { SettingsFields, SettingSection } from "../SettingsFields";
import { IconButton, SettingRow } from "../../../ui/workspace";
export function MemeStorage({ config, setConfig, client }: ConfigPageProps) {
  const { t } = useTranslation(["memes", "common"]);
  const { meme } = config,
    rows = meme.categories;
  const counts = useQuery({
    queryKey: ["memes", "", "", 1],
    queryFn: () => client.memes("", "", 1, 24),
  }).data?.counts;
  const update = (categories: MemeCategory[]) =>
    setConfig({ ...config, meme: { ...meme, categories } });
  const [index, select] = useState(0),
    [detail, show] = useState(false);
  function add() {
    let index = rows.length + 1;
    while (rows.some((row) => row.name === "category_" + index)) index++;
    select(rows.length);
    show(true);
    update([...rows, { name: "category_" + index, description: "" }]);
  }
  return (
    <div className="settings-stack">
      {!detail && (
        <SettingSection title={t("title")}>
          <SettingsFields
            value={meme}
            fields={MEME_FIELDS}
            onChange={(next) => setConfig({ ...config, meme: next })}
          />
        </SettingSection>
      )}
      <SettingsCollection
        title={t("categories.title")}
        index={index}
        onSelect={select}
        open={detail}
        onOpenChange={show}
        icon={Smile}
        empty={t("common:empty")}
        items={rows.map((item) => ({
          id: item.name,
          subtitle: item.description,
          status: { tone: "neutral", label: String(counts?.[item.name] ?? 0) },
        }))}
        add={
          <IconButton
            label={t("categories.add")}
            disabled={rows.length >= 30}
            onClick={add}
          >
            <Plus size={16} />
          </IconButton>
        }
      >
        <div className="settings-rows">
          {rows.map((item, i) => {
            if (i !== index) return null;
            const invalid = !/^[a-z][a-z0-9_]{0,31}$/.test(item.name),
              duplicate = rows.some(
                (row, j) => j !== i && row.name === item.name,
              );
            const edit = (patch: Partial<MemeCategory>) =>
              update(
                rows.map((row, j) => (j === i ? { ...row, ...patch } : row)),
              );
            return (
              <SettingRow
                key={i}
                wide
                label={t("categories.nameLabel", { n: i + 1 })}
                description={t("categories.hint")}
              >
                <div className="profile-toolbar">
                  <input
                    aria-label={t("categories.nameLabel", { n: i + 1 })}
                    value={item.name}
                    aria-invalid={invalid || duplicate}
                    onChange={(e) => edit({ name: e.target.value.trim() })}
                  />
                  <small>{counts?.[item.name] ?? 0}</small>
                  <IconButton
                    className="work-danger"
                    label={t("categories.delete", { name: item.name })}
                    disabled={rows.length <= 1}
                    onClick={() => {
                      update(rows.filter((_, j) => i !== j));
                      show(false);
                    }}
                  >
                    <Trash2 size={16} />
                  </IconButton>
                </div>
                {(invalid || duplicate) && (
                  <p role="alert">
                    {t(
                      invalid
                        ? "categories.invalidName"
                        : "categories.duplicate",
                    )}
                  </p>
                )}
                <input
                  aria-label={t("categories.descriptionLabel", { n: i + 1 })}
                  maxLength={200}
                  placeholder={t("categories.descriptionPlaceholder")}
                  value={item.description}
                  onChange={(e) => edit({ description: e.target.value })}
                />
              </SettingRow>
            );
          })}
        </div>
      </SettingsCollection>
    </div>
  );
}
