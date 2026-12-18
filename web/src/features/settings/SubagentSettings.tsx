import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Bot, Plus, ScanLine } from "lucide-react";
import type { ConfigPageProps } from "../../pages/common";
import type { SubagentConfig } from "../../api/types";
import {
  createSubagent,
  subagentFields,
  subagentSummary,
} from "../../config/schema";
import { IconButton, Switch } from "../../ui/workspace";
import {
  SettingsCollection,
  useInstanceDraft,
} from "../../ui/SettingsCollection";
import { InstanceFields } from "./SettingsFields";
import { updatedSubagent } from "../../lib/subagents";

export function SubagentSettings({
  client,
  config,
  setConfig,
  act,
}: ConfigPageProps) {
  const { t } = useTranslation(["subagents", "common", "adapters"]);
  const items = config.subagents;
  const selection = useInstanceDraft(items, (subagents) =>
    setConfig({ ...config, subagents }),
  );
  const { item, index } = selection;
  const native = item?.kind === "shiritaibot";
  const tools = useQuery({
    queryKey: ["tools", "web:owner"],
    queryFn: () => client.tools("web:owner"),
    enabled: native,
  });
  const skills = useQuery({
    queryKey: ["skills"],
    queryFn: () => client.skills(),
    enabled: native,
  });
  const models = config.models
    .filter(
      (m) =>
        m.enabled &&
        m.kind !== "embedding" &&
        config.providers.some(
          (p) => p.id === m.provider && p.enabled && p.protocol !== "systemone",
        ),
    )
    .map((m) => m.id);
  const fields = item
    ? subagentFields(
        item,
        models,
        (tools.data?.tools ?? [])
          .filter(
            (tool) =>
              tool.category !== "subagent" &&
              !(tool.category === "skills" && tool.plugin === "builtin"),
          )
          .map((t) => t.name),
        (skills.data ?? [])
          .filter((s) => config.skills.enabled && s.enabled && !s.error)
          .map((s) => s.name),
      )
    : [];
  return (
    <SettingsCollection
      title={t("instances")}
      items={items.map((row) => ({
        id: row.id,
        subtitle: subagentSummary(row),
        status: {
          tone: row.enabled ? "online" : "neutral",
          label: t(row.enabled ? "enabled" : "adapters:disabled"),
        },
      }))}
      index={index}
      onSelect={selection.selectIndex}
      open={selection.open}
      onOpenChange={selection.setOpen}
      empty={t("empty")}
      icon={Bot}
      add={
        <IconButton
          label={t("common:collection.add")}
          onClick={() => selection.add(createSubagent(items))}
        >
          <Plus size={16} />
        </IconButton>
      }
      rowActions={(i) => (
        <>
          <Switch
            label={items[i].id}
            value={items[i].enabled}
            onChange={(enabled) =>
              setConfig({
                ...config,
                subagents: items.map((row, j) =>
                  j === i ? { ...row, enabled } : row,
                ),
              })
            }
          />
          {items[i].kind !== "shiritaibot" && (
            <IconButton
              label={t("detect")}
              onClick={() =>
                void act(
                  () => client.detectSubagent(items[i].id),
                  t("detected"),
                )
              }
            >
              <ScanLine size={15} />
            </IconButton>
          )}
        </>
      )}
      onRemove={selection.remove}
      actions={
        item &&
        !native && (
          <IconButton
            label={t("detect")}
            onClick={() =>
              void act(() => client.detectSubagent(item.id), t("detected"))
            }
          >
            <ScanLine size={16} />
          </IconButton>
        )
      }
    >
      {item && (
        <InstanceFields
          value={item}
          fields={fields}
          onChange={(next: SubagentConfig) =>
            selection.edit(updatedSubagent(item, next))
          }
        />
      )}
      {native && tools.error && (
        <p role="alert">{t("toolsFailed", { error: tools.error.message })}</p>
      )}
      {native && skills.error && (
        <p role="alert">{t("skillsFailed", { error: skills.error.message })}</p>
      )}
    </SettingsCollection>
  );
}
