import { Switch } from "../../ui/workspace";
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Cable, RefreshCw, Plus } from "lucide-react";
import type { ConfigPageProps } from "../../pages/common";
import type { McpServerStatus } from "../../api/types";
import { mcpFields, mcpSummary, createMcpServer } from "../../config/schema";
import {
  SettingsCollection,
  useInstanceDraft,
  type InstanceStatus,
} from "../../ui/SettingsCollection";
import { HelpPopover, IconButton } from "../../ui/workspace";
import { InstanceFields } from "./SettingsFields";
import { useWorkspaceDraft } from "../../providers/ConfigDraftProvider";

function ServerDetails({ row }: { row: McpServerStatus }) {
  const { t } = useTranslation("mcp");
  return (
    <>
      {row.error && <p role="alert">{row.error}</p>}
      <details className="ui-details">
        <summary>
          {t("statusTitle")}
          {row.server.name && " · " + row.server.name}
          {row.server.version && " " + row.server.version}
        </summary>
        {row.instructions && <p>{row.instructions}</p>}
        <ul className="list-none p-0">
          {row.tools.map((tool) => (
            <li className="ui-record" key={tool.name}>
              <code>{tool.name}</code> · {tool.risk}
              {!tool.enabled && " · " + t("hidden")}
              {tool.read_only_hint && " · " + t("readOnly")}
              {tool.error && <p role="alert">{tool.error}</p>}
              {tool.description && <p>{tool.description}</p>}
            </li>
          ))}
        </ul>
      </details>
    </>
  );
}

export function McpSettings({
  client,
  config,
  setConfig,
  act,
}: ConfigPageProps) {
  const { t } = useTranslation(["mcp", "common", "adapters"]);
  const cache = useQueryClient();
  const { saved } = useWorkspaceDraft();
  const [working, setWorking] = useState(false);
  const feed = useQuery({
    queryKey: ["mcp"],
    queryFn: () => client.mcpServers(),
    refetchInterval: 10000,
  });
  const byId = new Map(feed.data?.map((row) => [row.id, row]));
  const items = config.mcp_servers;
  const selection = useInstanceDraft(items, (mcp_servers) =>
    setConfig({ ...config, mcp_servers }),
  );
  const { item, index } = selection;
  const live = item && byId.get(item.id);
  const known = new Map(
    saved?.settings.mcp_servers.map((row) => [row.id, row]),
  );
  const rows = items.map((entry) => {
    const row = byId.get(entry.id);
    let status: InstanceStatus;
    if (JSON.stringify(entry) !== JSON.stringify(known.get(entry.id)))
      status = { tone: "warning", label: t("adapters:pending") };
    else if (!row)
      status = {
        tone: "neutral",
        label: feed.isPending
          ? t("adapters:loadingStatus")
          : feed.error
            ? t("adapters:statusUnavailable")
            : t("status.disabled"),
      };
    else
      status = {
        tone:
          row.status === "connected"
            ? "online"
            : row.status === "error"
              ? "error"
              : row.status === "connecting"
                ? "warning"
                : "neutral",
        label: t(`status.${row.status}`),
      };
    return { id: entry.id, subtitle: mcpSummary(entry), status };
  });
  async function reconnect(id: string) {
    setWorking(true);
    try {
      await act(
        async () => cache.setQueryData(["mcp"], await client.reconnectMcp(id)),
        t("reconnected"),
      );
    } finally {
      setWorking(false);
    }
  }
  return (
    <>
      <SettingsCollection
        title={t("servers")}
        items={rows}
        index={index}
        onSelect={selection.selectIndex}
        open={selection.open}
        onOpenChange={selection.setOpen}
        empty={t("hint")}
        icon={Cable}
        add={
          <IconButton
            label={t("common:collection.add")}
            onClick={() => selection.add(createMcpServer(items))}
          >
            <Plus size={16} />
          </IconButton>
        }
        rowActions={(i) => (
          <Switch
            label={items[i].id}
            value={items[i].enabled}
            onChange={(enabled) =>
              setConfig({
                ...config,
                mcp_servers: items.map((row, j) =>
                  j === i ? { ...row, enabled } : row,
                ),
              })
            }
          />
        )}
        onRemove={selection.remove}
        actions={
          item && (
            <>
              <HelpPopover label={t("statusTitle")}>
                {t("statusHint")}
              </HelpPopover>
              <IconButton
                label={t("reconnect")}
                disabled={working || !known.has(item.id)}
                onClick={() => void reconnect(item.id)}
              >
                <RefreshCw size={15} />
              </IconButton>
            </>
          )
        }
      >
        {item && (
          <InstanceFields
            value={item}
            fields={mcpFields(item)}
            onChange={selection.edit}
          />
        )}
        {live && <ServerDetails row={live} />}
      </SettingsCollection>
      {feed.error && (
        <p role="alert">{t("loadFailed", { error: feed.error.message })}</p>
      )}
    </>
  );
}
