import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import type {
  ConfigSnapshot,
  PermissionPreset,
  ExecutionPreset,
  SessionPolicy,
  ToolInfo,
  ToolPermission,
  ToolPolicy,
} from "../api/types";
import { CONFIG_SNAPSHOT_KEY } from "./useConfigDraft";
import {
  PERMISSIONS,
  PERMISSION_PRESETS,
  RISK_ORDER,
  inheritedPermission,
  matchingPolicyRule,
  matchPreset,
  normalizeCategories,
  presetRisks,
} from "../lib/permissions";
import type { ConfigPageProps } from "../pages/common";
import i18n from "../i18n";
export type Target =
  "owner_default" | "private_default" | "group_default" | "proactive_default";

export function usePolicyTarget({
  client,
  config,
  setConfig,
  saved,
}: Pick<ConfigPageProps, "client" | "config" | "setConfig"> & {
  saved?: ConfigSnapshot;
}) {
  const [target, setTarget] = useState<Target>("owner_default");
  const queryClient = useQueryClient();
  const catalogSession = "web:owner";
  const revision = saved?.revision;
  const catalog = useQuery({
    queryKey: ["tools", catalogSession, revision],
    queryFn: () => client.tools(catalogSession),
    refetchInterval: 10000,
  });
  const refreshingConfig = Boolean(
    revision && catalog.data?.revision && catalog.data.revision !== revision,
  );
  useEffect(() => {
    if (refreshingConfig)
      void queryClient.invalidateQueries({ queryKey: CONFIG_SNAPSHOT_KEY });
  }, [catalog.data?.revision, queryClient, refreshingConfig]);
  const policy = config.policy;
  const [editing, setEditing] = useState<ExecutionPreset>();
  function template(name: ExecutionPreset): ToolPolicy {
    return (
      policy.execution_presets?.[name] ?? {
        risks: presetRisks(name),
        categories: {},
        tools: {},
        rules: [],
      }
    );
  }
  const profile = editing ? template(editing) : policy[target];
  function resetTemplate() {
    if (!editing) return;
    const execution_presets = { ...policy.execution_presets };
    delete execution_presets[editing];
    setConfig({ ...config, policy: { ...policy, execution_presets } });
  }
  const preset: PermissionPreset | "custom" =
    PERMISSION_PRESETS.find(({ value }) => {
      if (value === "full_access")
        return matchPreset(profile.risks) === "full_access";
      const candidate = template(value);
      const same = (
        a: Record<string, ToolPermission> = {},
        b: Record<string, ToolPermission> = {},
      ) =>
        Object.keys(a).length === Object.keys(b).length &&
        Object.entries(a).every(([key, item]) => b[key] === item);
      return (
        RISK_ORDER.every(
          (level) => profile.risks[level] === candidate.risks[level],
        ) &&
        same(profile.tools, candidate.tools) &&
        same(profile.categories, candidate.categories) &&
        JSON.stringify(profile.rules ?? []) ===
          JSON.stringify(candidate.rules ?? [])
      );
    })?.value ?? "custom";
  const fullAccess = matchPreset(profile.risks) === "full_access";
  const restricted = !!editing;
  const mode =
    fullAccess || !("mode" in profile)
      ? "agent"
      : (profile as SessionPolicy).mode;
  const tools = (refreshingConfig ? undefined : catalog.data?.tools) ?? [];
  function update(next: ToolPolicy | SessionPolicy) {
    if (editing) {
      if (matchPreset(next.risks) === "full_access") return;
      setConfig({
        ...config,
        policy: {
          ...policy,
          execution_presets: { ...policy.execution_presets, [editing]: next },
        },
      });
      return;
    }
    if (matchPreset(next.risks) === "full_access") {
      if (target !== "proactive_default")
        next = {
          ...next,
          mode: "agent",
          shell_workspace_isolation: false,
        } as SessionPolicy;
    }
    setConfig({ ...config, policy: { ...policy, [target]: next } });
  }

  /** 更新单个工具的显式覆写；选 inherit 时移除覆写并回到分组/风险继承。 */
  function updateTool(name: string, value: ToolPermission | "inherit") {
    const next = { ...profile.tools };
    if (value === "inherit") delete next[name];
    else next[name] = value;
    update({ ...profile, tools: next });
  }

  /** 更新分组级权限覆写；选 inherit 时移除该分组覆写。 */
  function updateCategory(category: string, value: ToolPermission | "inherit") {
    const next = { ...normalizeCategories(profile.categories) };
    if (value === "inherit") delete next[category];
    else next[category] = value;
    update({ ...profile, categories: next });
  }

  function applyPreset(preset: PermissionPreset) {
    const next =
      preset === "full_access"
        ? { risks: presetRisks(preset) }
        : template(preset);
    update({ ...profile, tools: {}, categories: {}, rules: [], ...next });
  }

  /** 从当前草稿中删除一条细粒度规则（保存后才写入配置）。 */
  function removeRule(ruleId: string) {
    update({
      ...profile,
      rules: (profile.rules ?? []).filter((rule) => rule.id !== ruleId),
    });
  }

  function resolvedStatus(name: string, tool?: ToolInfo): string {
    if (fullAccess && tool) return PERMISSIONS.allow;
    if (!tool || (mode === "chat" && !tool.chat)) {
      return i18n.t("approvals:unavailableInMode");
    }
    const perm =
      matchingPolicyRule(profile, name, tool)?.effect ??
      profile.tools[name] ??
      inheritedPermission(profile, tool);
    return PERMISSIONS[perm];
  }

  return {
    target,
    preset,
    setTarget,
    editing,
    setEditing,
    resetTemplate,
    catalog,
    refreshingConfig,
    policy,
    profile,
    mode,
    fullAccess,
    restricted,
    tools,
    update,
    updateTool,
    updateCategory,
    applyPreset,
    removeRule,
    resolvedStatus,
  };
}
export type PolicyTarget = ReturnType<typeof usePolicyTarget>;
