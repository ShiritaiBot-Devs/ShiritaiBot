import { useCallback, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import * as Menu from "@radix-ui/react-dropdown-menu";
import { Cable, Plus, QrCode } from "lucide-react";
import {
  SettingsCollection,
  useInstanceDraft,
} from "../../../ui/SettingsCollection";
import { OpenSettingsButton, SettingRow, Switch } from "../../../ui/workspace";
import { usersPath } from "../../../router/workspaceNavigation";
import { SettingsFields } from "../SettingsFields";
import { createAdapter, adapterFields } from "../../../config/schema";
import { ChannelRegistration } from "./ChannelRegistration";
import { useNotice } from "../../../hooks/useNotice";
import {
  accessInstanceKey,
  accessRules,
  bindingChanged,
  updateAdapters,
} from "../../../lib/access";
import { uniqueId } from "../../../lib/utils";
import { useWorkspaceDraft } from "../../../providers/ConfigDraftProvider";
import type { ConfigPageProps } from "../../../pages/common";
import type { AdapterConfig } from "../../../api/types";
import { channelStatus, sameApp, sameConnection } from "./channelStatus";
import { QQOfficialSetup, updateAdapterCredentials } from "./QQOfficialSetup";

export function ChannelSettings({
  config,
  setConfig,
  client,
}: ConfigPageProps) {
  const { t } = useTranslation(["adapters", "common", "shell"]);
  const { dirty, saved } = useWorkspaceDraft();
  const { warn, succeed } = useNotice(),
    cache = useQueryClient();
  const [qr, setQr] = useState(false);
  const [conflictingId, setConflictingId] = useState<string>();
  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => client.health(),
    refetchInterval: 10000,
  });
  const items = config.adapters;
  const selection = useInstanceDraft(items, (adapters, before, after) => {
    if (before && after && bindingChanged(before, after)) {
      const rules = accessRules(config, before);
      if (
        rules.friends.length ||
        rules.groups.length ||
        rules.ignore_users.length ||
        rules.auto_enable_new_groups !== (before.type === "qq_official")
      )
        warn(t("accessReset"));
    }
    setConfig(updateAdapters(config, adapters, before, after));
  });
  const { item, index, select } = selection;
  const savedItem = (id: string) =>
    saved?.settings.adapters.find((row) => row.id === id);
  const rows = items.map((entry) => ({
    id: entry.id,
    subtitle:
      entry.type === "feishu"
        ? t(entry.domain === "lark" ? "type.lark" : "type.feishu")
        : entry.type === "qq_official"
          ? t("type.qq_official")
          : "QQ · OneBot V11",
    status: channelStatus(
      entry,
      savedItem(entry.id),
      health.data,
      health.isError,
    ),
  }));
  const onQrSaved = useCallback(
    async (id: string, enabled: boolean) => {
      setQr(false);
      select(id);
      await Promise.all(
        ["config", "health", "diagnostics"].map((key) =>
          cache.invalidateQueries({ queryKey: [key] }),
        ),
      );
      succeed(t(enabled ? "feishuSaved" : "feishuSavedDisabled"));
    },
    [cache, select, succeed, t],
  );
  const menu = (
    <Menu.Root>
      <Menu.Trigger asChild>
        <button
          className="work-icon"
          type="button"
          aria-label={t("add.title")}
          title={t("add.title")}
        >
          <Plus size={16} />
        </button>
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content
          className="thread-menu"
          align="end"
          sideOffset={4}
          collisionPadding={8}
        >
          <Menu.Item
            onSelect={() => selection.add(createAdapter(items, "onebot11"))}
          >
            QQ · OneBot V11
          </Menu.Item>
          <Menu.Item
            onSelect={() => selection.add(createAdapter(items, "qq_official"))}
          >
            {t("type.qq_official")}
          </Menu.Item>
          <Menu.Separator />
          <Menu.Item
            onSelect={() => (dirty ? warn(t("saveFirst")) : setQr(true))}
          >
            <QrCode size={14} />
            {t("type.feishu")} · {t("add.scan")}
          </Menu.Item>
          <Menu.Item
            onSelect={() => selection.add(createAdapter(items, "feishu"))}
          >
            {t("type.feishu")} · {t("add.manual")}
          </Menu.Item>
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
  const editor = item && {
    ...item,
    type: item.type ?? "onebot11",
    domain: item.domain ?? "feishu",
    qq_group_reply_limit:
      item.type === "qq_official"
        ? (item.qq_group_reply_limit ?? 5)
        : undefined,
    memory_profile: item.memory_profile ?? "feishu",
    wake_keywords:
      item.wake_keywords ?? createAdapter([], "feishu").wake_keywords,
  };
  const savedAdapter = item && savedItem(item.id);
  const diagnostic =
    item &&
    item.enabled &&
    sameConnection(item, savedAdapter) &&
    health.data?.adapter_diagnostics?.[item.id];
  function update(next: AdapterConfig) {
    if (
      items.some(
        (row, i) =>
          i !== index &&
          (row.id === next.id ||
            accessInstanceKey(row) === accessInstanceKey(next)),
      )
    ) {
      setConflictingId(next.id);
      return;
    }
    setConflictingId(undefined);
    const normalized: AdapterConfig =
      next.type === "qq_official"
        ? {
            ...next,
            qq_group_reply_limit:
              Number(next.qq_group_reply_limit) === 50 ? 50 : 5,
          }
        : next;
    selection.edit(updateAdapterCredentials(normalized, editor));
  }
  return (
    <>
      <SettingsCollection
        title={t("instances")}
        icon={Cable}
        empty={t("empty")}
        items={rows}
        index={index}
        onSelect={selection.selectIndex}
        open={selection.open}
        onOpenChange={selection.setOpen}
        rowActions={(i) => (
          <Switch
            label={items[i].id}
            value={items[i].enabled}
            onChange={(enabled) =>
              setConfig({
                ...config,
                adapters: items.map((row, j) =>
                  j === i ? { ...row, enabled } : row,
                ),
              })
            }
          />
        )}
        add={menu}
        onRemove={selection.remove}
      >
        {editor && (
          <>
            <div
              className="settings-rows"
              onBlur={() => {
                if (conflictingId !== undefined) {
                  setConflictingId(undefined);
                  warn(t("duplicateId"));
                }
              }}
            >
              <SettingRow label={t("shell:workspace.users")}>
                <OpenSettingsButton
                  name={t("shell:workspace.users")}
                  onClick={() => {
                    location.hash = "/" + usersPath(editor.id, "private");
                  }}
                />
              </SettingRow>
              <SettingsFields
                value={
                  conflictingId === undefined
                    ? editor
                    : { ...editor, id: conflictingId }
                }
                fields={adapterFields(
                  editor,
                  sameApp(editor, savedAdapter) &&
                    Boolean(savedAdapter?.app_secret_configured),
                )}
                onChange={update}
              />
              {editor.type === "qq_official" && (
                <QQOfficialSetup
                  item={editor}
                  client={client}
                  saved={sameApp(editor, savedAdapter)}
                />
              )}
            </div>
            {diagnostic && <p role="status">{diagnostic}</p>}
          </>
        )}
      </SettingsCollection>
      {qr && (
        <ChannelRegistration
          client={client}
          initialId={uniqueId("feishu", items)}
          canEnable={!items.some((row) => row.type === "feishu" && row.enabled)}
          onClose={() => setQr(false)}
          onSaved={onQrSaved}
        />
      )}
    </>
  );
}
