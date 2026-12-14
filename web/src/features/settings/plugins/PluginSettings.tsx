import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Plus, Puzzle, RefreshCw, RotateCcw, Trash2 } from "lucide-react";
import type { ConfigPageProps } from "../../../pages/common";
import type { PluginConfig, PluginInfo } from "../../../api/types";
import { useWorkspaceDraft } from "../../../providers/ConfigDraftProvider";
import { SettingsCollection } from "../../../ui/SettingsCollection";
import {
  ActionDialog,
  IconButton,
  HelpPopover,
  Switch,
  SettingRow,
} from "../../../ui/workspace";
import { PluginFields } from "./PluginFields";
import { PluginInstallDialog } from "./PluginInstallDialog";
import { JsonSetting } from "../../../components/PluginJsonSetting";
import { PluginCapabilities } from "../../../components/PluginCapabilities";
import { LoadingBar } from "../../../components/LoadingBar";

export function PluginSettings({
  config,
  setConfig,
  client,
  act,
}: ConfigPageProps) {
  const { t } = useTranslation(["plugins", "common"]);
  const cache = useQueryClient(),
    draft = useWorkspaceDraft();
  const feed = useQuery({
    queryKey: ["plugins"],
    queryFn: () => client.plugins(),
  });
  const [selected, select] = useState(""),
    [install, setInstall] = useState(false),
    [remove, setRemove] = useState(""),
    [busy, setBusy] = useState(false);
  const items = feed.data ?? [],
    index = Math.max(
      0,
      items.findIndex((row) => row.id === selected),
    ),
    item = items[index];
  const configFor = (item: PluginInfo) =>
    config.plugins.find((p) => p.id === item.id) ?? {
      id: item.id,
      enabled: item.enabled,
      settings: item.defaults ?? {},
    };
  const plugin = item && configFor(item);
  const values = { ...item?.defaults, ...plugin?.settings };
  function update(patch: Partial<PluginConfig>, target = plugin) {
    if (!target) return;
    const next = { ...target, ...patch };
    setConfig({
      ...config,
      plugins: config.plugins.some((p) => p.id === target.id)
        ? config.plugins.map((p) => (p.id === target.id ? next : p))
        : [...config.plugins, next],
    });
  }
  async function mutate(
    work: () => Promise<PluginInfo[]>,
    message: string,
    selectAfter?: string,
  ) {
    setBusy(true);
    try {
      await act(async () => {
        const before = draft.saved;
        cache.setQueryData(["plugins"], await work());
        draft.applyPluginSnapshot(await client.configSnapshot(), before);
        setInstall(false);
        setRemove("");
        if (selectAfter) select(selectAfter);
      }, message);
    } finally {
      setBusy(false);
    }
  }
  const toolbar = (
    <div className="instance-tools">
      <IconButton
        label={t("reload")}
        disabled={busy}
        onClick={() => void mutate(() => client.reloadPlugins(), t("reloaded"))}
      >
        <RefreshCw size={15} />
      </IconButton>
      <IconButton
        label={t("install.title")}
        disabled={busy}
        onClick={() => setInstall(true)}
      >
        <Plus size={16} />
      </IconButton>
    </div>
  );
  return (
    <>
      {feed.error && <p role="alert">{feed.error.message}</p>}
      {feed.isPending ? (
        <LoadingBar label={t("scanning")} />
      ) : (
        <SettingsCollection
          title={t("list")}
          index={index}
          onSelect={(i) => select(items[i].id)}
          icon={Puzzle}
          empty={t("empty")}
          rowActions={(i) => {
            const row = items[i],
              entry = configFor(row);
            return (
              <>
                <Switch
                  label={row.name || row.id}
                  value={entry.enabled}
                  onChange={(enabled) => update({ enabled }, entry)}
                />
                <IconButton
                  disabled={busy}
                  label={t("reloadOne")}
                  onClick={() =>
                    void mutate(
                      () => client.reloadPlugin(row.id),
                      t("reloadedOne"),
                    )
                  }
                >
                  <RefreshCw size={14} />
                </IconButton>
                <IconButton
                  className="work-danger"
                  disabled={busy}
                  label={t("remove.button")}
                  onClick={() => setRemove(row.id)}
                >
                  <Trash2 size={14} />
                </IconButton>
              </>
            );
          }}
          add={toolbar}
          items={items.map((row) => ({
            id: row.id,
            name: row.name,
            subtitle: [row.version, row.short_description || row.id]
              .filter(Boolean)
              .join(" · "),
            status: {
              tone:
                row.status === "loaded"
                  ? "online"
                  : row.status === "error"
                    ? "error"
                    : "neutral",
              label: t(`status.${row.status}`),
            },
          }))}
          actions={
            item && (
              <>
                <IconButton
                  label={t("settings.fillTemplate")}
                  disabled={!Object.keys(item.defaults ?? {}).length}
                  onClick={() => update({ settings: { ...item.defaults } })}
                >
                  <RotateCcw size={15} />
                </IconButton>
                <IconButton
                  label={t("reloadOne")}
                  disabled={busy}
                  onClick={() =>
                    void mutate(
                      () => client.reloadPlugin(item.id),
                      t("reloadedOne"),
                    )
                  }
                >
                  <RefreshCw size={15} />
                </IconButton>
                <IconButton
                  label={t("remove.button")}
                  className="work-danger"
                  disabled={busy}
                  onClick={() => setRemove(item.id)}
                >
                  <Trash2 size={15} />
                </IconButton>
              </>
            )
          }
        >
          {item && plugin && (
            <div key={item.id} className="settings-stack">
              {item.description && <p>{item.description}</p>}
              <details className="ui-details plugin-about">
                <summary>{t("common:showDetails")}</summary>
                <p>
                  {t("meta.id", { id: item.id })}
                  {item.version && " · " + item.version}
                  {item.api === 1 && " · " + t("legacyHint")}
                </p>
                {item.author && (
                  <p>{t("meta.author", { author: item.author })}</p>
                )}
                {!!item.support_platforms?.length && (
                  <p>
                    {t("meta.platforms", {
                      platforms: item.support_platforms
                        .map((id) =>
                          id === "qq" ? "QQ" : id === "web" ? "WebUI" : id,
                        )
                        .join(t("common:enumSeparator")),
                    })}
                  </p>
                )}
                {/^https?:\/\//i.test(item.repo ?? "") && (
                  <a href={item.repo} target="_blank" rel="noreferrer">
                    {t("repo")}
                  </a>
                )}
                <PluginCapabilities metadata={item} />
              </details>
              {item.error && (
                <p role="alert">
                  {item.error}
                  {item.status === "error" && item.enabled && t("keepOld")}
                </p>
              )}
              <div className="settings-rows">
                <SettingRow
                  label={t("enable.label")}
                  description={t("enable.help")}
                >
                  <Switch
                    label={t("enable.label")}
                    value={plugin.enabled}
                    onChange={(enabled) => update({ enabled })}
                  />
                </SettingRow>
                <PluginFields
                  properties={item.settings_schema?.properties ?? {}}
                  value={values}
                  onChange={(settings) => update({ settings })}
                />
              </div>
              <details className="ui-details">
                <summary>{t("schema.editJson")}</summary>
                <JsonSetting
                  label={t("schema.jsonLabel")}
                  value={values}
                  onChange={(next) =>
                    update({ settings: next as Record<string, unknown> })
                  }
                  help={
                    <HelpPopover label={t("settings.title")}>
                      {t("settings.hint")}
                    </HelpPopover>
                  }
                />
              </details>
            </div>
          )}
        </SettingsCollection>
      )}
      <PluginInstallDialog
        key={String(install)}
        client={client}
        open={install}
        busy={busy}
        close={() => setInstall(false)}
        install={(work, id) => void mutate(work, t("installed"), id)}
      />
      <ActionDialog
        open={!!remove}
        title={t("remove.title", { name: remove })}
        closeLabel={t("cancel")}
        onOpenChange={(open) => {
          if (!open && !busy) setRemove("");
        }}
      >
        <p>{t("remove.hint")}</p>
        <div className="flex justify-end gap-2">
          <button type="button" disabled={busy} onClick={() => setRemove("")}>
            {t("cancel")}
          </button>
          <button
            type="button"
            className="danger"
            disabled={busy}
            onClick={() =>
              void mutate(() => client.removePlugin(remove), t("removed"))
            }
          >
            {t("remove.confirm")}
          </button>
        </div>
      </ActionDialog>
    </>
  );
}
