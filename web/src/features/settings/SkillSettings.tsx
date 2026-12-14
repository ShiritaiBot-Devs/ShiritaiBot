import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { BookOpen, Plus, Trash2 } from "lucide-react";
import { SettingsCollection } from "../../ui/SettingsCollection";
import {
  SettingRow,
  ActionDialog,
  IconButton,
  Switch,
} from "../../ui/workspace";
import { SettingSection } from "./SettingsFields";
import { LoadingBar } from "../../components/LoadingBar";
import type { ConfigPageProps } from "../../pages/common";
import type { SkillInfo } from "../../api/types";

export function SkillSettings({
  config,
  setConfig,
  client,
  act,
}: ConfigPageProps) {
  const { t } = useTranslation(["skills", "common", "adapters", "subagents"]);
  const cache = useQueryClient(),
    skills = config.skills;
  const listing = useQuery({
    queryKey: ["skills"],
    queryFn: () => client.skills(),
  });
  const [selected, select] = useState(""),
    [dialog, setDialog] = useState<"install" | "remove" | null>(null),
    [deleting, setDeleting] = useState(""),
    [file, setFile] = useState<File | null>(null),
    [replace, setReplace] = useState(false),
    [busy, setBusy] = useState(false);
  const items = listing.data ?? [],
    index = Math.max(
      0,
      items.findIndex((row) => row.name === selected),
    ),
    item = items[index];
  const detail = useQuery({
    queryKey: ["skills", item?.name, item?.source],
    enabled: !!item,
    queryFn: () => client.skill(item!.name),
  });
  const patch = (change: Partial<typeof skills>) =>
    setConfig({ ...config, skills: { ...skills, ...change } });
  async function mutate(work: () => Promise<SkillInfo[]>, message: string) {
    setBusy(true);
    try {
      await act(async () => {
        cache.setQueryData(["skills"], await work());
        await cache.invalidateQueries({ queryKey: ["skills"] });
        setDialog(null);
      }, message);
    } finally {
      setBusy(false);
    }
  }
  const launch = (
    <IconButton
      label={t("install.title")}
      onClick={() => {
        setFile(null);
        setReplace(false);
        setDialog("install");
      }}
    >
      <Plus size={16} />
    </IconButton>
  );
  return (
    <div className="settings-stack">
      <SettingSection title={t("settings.title")}>
        {(["enabled", "inject"] as const).map((key) => {
          const label = t(
            key === "enabled"
              ? "settings.enabled.label"
              : "settings.list.label",
          );
          return (
            <SettingRow
              key={key}
              label={label}
              description={t(
                key === "enabled"
                  ? "settings.enabled.help"
                  : "settings.list.help",
              )}
            >
              <Switch
                label={label}
                value={skills[key]}
                onChange={(value) => patch({ [key]: value })}
              />
            </SettingRow>
          );
        })}
      </SettingSection>
      {listing.error && <p role="alert">{listing.error.message}</p>}
      {listing.isPending ? (
        <LoadingBar label={t("loading")} />
      ) : (
        <SettingsCollection
          title={t("list.title")}
          icon={BookOpen}
          empty={t("empty")}
          index={index}
          onSelect={(i) => select(items[i].name)}
          rowActions={(i) => (
            <Switch
              label={items[i].name}
              value={!skills.disabled.includes(items[i].name)}
              onChange={(enabled) => {
                const rest = skills.disabled.filter((n) => n !== items[i].name);
                patch({ disabled: enabled ? rest : [...rest, items[i].name] });
              }}
            />
          )}
          add={launch}
          items={items.map((row) => {
            const enabled =
              skills.enabled && !skills.disabled.includes(row.name);
            return {
              id: row.name,
              subtitle:
                t(
                  row.source === "installed"
                    ? "source.installed"
                    : "source.builtin",
                ) + (row.overrides ? t("flags.overrides") : ""),
              status: {
                tone: row.error ? "error" : enabled ? "online" : "neutral",
                label:
                  row.error ||
                  t(enabled ? "subagents:enabled" : "adapters:disabled"),
              },
            };
          })}
          actions={
            item?.source === "installed" && (
              <IconButton
                label={t("remove.button")}
                className="work-danger"
                onClick={() => {
                  setDeleting(item.name);
                  setDialog("remove");
                }}
              >
                <Trash2 size={15} />
              </IconButton>
            )
          }
        >
          {item && (
            <>
              {item.description && <p>{item.description}</p>}
              {item.error && <p role="alert">{item.error}</p>}
              <div className="settings-rows">
                <SettingRow
                  label={t("item.enabled.label")}
                  description={t("item.enabled.help")}
                >
                  <Switch
                    label={t("item.enabled.label")}
                    value={!skills.disabled.includes(item.name)}
                    onChange={(enabled) => {
                      const rest = skills.disabled.filter(
                        (name) => name !== item.name,
                      );
                      patch({
                        disabled: enabled ? rest : [...rest, item.name],
                      });
                    }}
                  />
                </SettingRow>
              </div>
              <details className="ui-details">
                <summary>{t("item.files")}</summary>
                <small>{t("item.path", { path: item.path })}</small>
                {detail.data?.files.map((f) => (
                  <div className="ui-record" key={f.path}>
                    <code>{f.path}</code> ·{" "}
                    {t("item.bytes", { count: f.bytes })}
                  </div>
                ))}
              </details>
              {detail.data && (
                <details className="ui-details">
                  <summary>SKILL.md</summary>
                  <pre>{detail.data.content}</pre>
                </details>
              )}
              {detail.error && <p role="alert">{detail.error.message}</p>}
            </>
          )}
        </SettingsCollection>
      )}
      <ActionDialog
        title={t("install.title")}
        open={dialog === "install"}
        closeLabel={t("common:close")}
        onOpenChange={(open) => {
          if (!open && !busy) setDialog(null);
        }}
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (file)
              void mutate(
                () => client.installSkill(file, replace),
                t("installed"),
              );
          }}
        >
          <SettingRow
            label={t("install.file")}
            description={t("install.hint")}
            wide
          >
            <input
              aria-label={t("install.file")}
              type="file"
              accept=".skill,.zip,.md"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
          </SettingRow>
          <SettingRow label={t("install.replace")}>
            <Switch
              label={t("install.replace")}
              value={replace}
              onChange={setReplace}
            />
          </SettingRow>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => setDialog(null)}
            >
              {t("cancel")}
            </button>
            <button className="primary" type="submit" disabled={!file || busy}>
              {t("install.submit")}
            </button>
          </div>
        </form>
      </ActionDialog>
      <ActionDialog
        title={t("remove.title", { name: deleting })}
        open={dialog === "remove"}
        closeLabel={t("common:close")}
        onOpenChange={(open) => {
          if (!open && !busy) setDialog(null);
        }}
      >
        <p>{t("remove.hint")}</p>
        <div className="flex justify-end gap-2">
          <button type="button" disabled={busy} onClick={() => setDialog(null)}>
            {t("cancel")}
          </button>
          <button
            type="button"
            className="danger"
            disabled={busy}
            onClick={() =>
              void mutate(() => client.removeSkill(deleting), t("removed"))
            }
          >
            {t("remove.confirm")}
          </button>
        </div>
      </ActionDialog>
    </div>
  );
}
