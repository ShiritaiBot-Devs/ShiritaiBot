import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import type {
  ConfigSnapshot,
  PermissionPreset,
  SessionPolicy,
  ToolInfo,
  ToolPermission,
  ToolPolicy,
} from "../api/types";
import { CONFIG_SNAPSHOT_KEY } from "./useConfigDraft";
import { accessRules } from "../lib/access";
import { adapterSessionId, isMainSession, sessionRole } from "../lib/sessions";
import {
  PERMISSIONS,
  inheritedPermission,
  isHardL1Deny,
  matchingPolicyRule,
  matchPreset,
  normalizeCategories,
  presetRisks,
} from "../lib/permissions";
import type { ConfigPageProps } from "../pages/common";
import i18n from "../i18n";
export type Target =
  | "session"
  | "owner_default"
  | "private_default"
  | "group_default"
  | "proactive_default";

export function effectivePermission(tool?: ToolInfo) {
  if (!tool) return i18n.t("approvals:unavailable");
  if (tool.decision === "approve") return PERMISSIONS.manual;
  if (tool.decision === "deny" && tool.permission !== "deny")
    return i18n.t("approvals:unavailable");
  return (
    PERMISSIONS[tool.decision as ToolPermission] ?? i18n.t("approvals:unknown")
  );
}

export function usePolicyTarget({
  client,
  config,
  setConfig,
  saved,
  initialSession = "web:owner",
  fixed,
}: Pick<ConfigPageProps, "client" | "config" | "setConfig"> & {
  saved?: ConfigSnapshot;
  initialSession?: string;
  fixed?: {
    session?: string;
    profile: SessionPolicy;
    loadTools: boolean;
    onChange: (next: SessionPolicy) => void;
  };
}) {
  const [selectedTarget, setTarget] = useState<Target>("session");
  const [selectedSession, setSession] = useState(
    isMainSession(initialSession) ? initialSession : "web:owner",
  );
  const target = fixed
    ? fixed.session
      ? "session"
      : "private_default"
    : selectedTarget;
  const session = fixed?.session ?? selectedSession;
  const queryClient = useQueryClient();
  const catalogSession = target === "session" ? session : "web:owner";
  const revision = saved?.revision;
  const catalog = useQuery({
    queryKey: ["tools", catalogSession, revision],
    queryFn: () => client.tools(catalogSession),
    enabled: fixed?.loadTools ?? true,
    refetchInterval: 10000,
  });
  const refreshingConfig = Boolean(
    revision && catalog.data?.revision && catalog.data.revision !== revision,
  );
  useEffect(() => {
    if (refreshingConfig)
      void queryClient.invalidateQueries({ queryKey: CONFIG_SNAPSHOT_KEY });
  }, [catalog.data?.revision, queryClient, refreshingConfig]);
  const effective =
    !catalog.isError && !refreshingConfig && catalog.data?.session === session
      ? catalog.data
      : undefined;
  const sessions = useQuery({
    queryKey: ["records", "session"],
    queryFn: () => client.records("session"),
    enabled: !fixed,
  });
  const policy = config.policy;
  const savedConfig = saved?.settings ?? config;
  const dirtyPolicy =
    JSON.stringify(policy) !== JSON.stringify(savedConfig.policy) ||
    JSON.stringify(config.tiers) !== JSON.stringify(savedConfig.tiers);
  const row = sessions.data?.find((row) => row.id === session);
  const role = sessionRole(session);
  const owner =
    role === "feishu-private" && effective
      ? effective.active !== false
      : session.startsWith("web:") ||
        row?.owner ||
        savedConfig.adapters.some(
          (a) =>
            a.owner_id &&
            session === adapterSessionId(a, "private", a.owner_id),
        );
  const defaultSource = session.startsWith("group:")
    ? "group_default"
    : owner
      ? "owner_default"
      : "private_default";
  const inherited =
    effective?.policy_source === "channel" ||
    effective?.policy_source === "tier" ||
    (effective?.policy_source === "session" && effective.source === "default")
      ? effective
      : undefined;
  const source = policy.sessions[session]
    ? "session"
    : (inherited?.policy_source ?? defaultSource);
  const profile: ToolPolicy | SessionPolicy =
    fixed?.profile ??
    (target === "session"
      ? (policy.sessions[session] ?? inherited?.policy ?? policy[defaultSource])
      : policy[target]);
  const fullAccess = matchPreset(profile.risks) === "full_access";
  const forcedChat = target === "session" && role === "feishu-group";
  const mode = fullAccess
    ? "agent"
    : forcedChat
      ? "chat"
      : target === "proactive_default"
        ? "agent"
        : (profile as SessionPolicy).mode;
  const configuredFeishuSessions = savedConfig.adapters
    .filter((a) => a.type === "feishu" && a.enabled && a.app_id)
    .flatMap((a) => [
      ...(a.owner_id ? [adapterSessionId(a, "private", a.owner_id)] : []),
      ...accessRules(savedConfig, a).groups.map((group) =>
        adapterSessionId(a, "group", group),
      ),
    ]);
  const knownSessions = [
    "web:owner",
    session,
    ...Object.keys(savedConfig.policy.sessions),
    ...Object.keys(policy.sessions),
    ...configuredFeishuSessions,
    ...(sessions.data ?? [])
      .filter((row) => !row.background)
      .map((row) => row.id),
  ].filter(isMainSession);
  const tools = (refreshingConfig ? undefined : catalog.data?.tools) ?? [];
  function update(next: ToolPolicy | SessionPolicy) {
    if (target !== "proactive_default") {
      if (matchPreset(next.risks) === "full_access") {
        next = {
          ...next,
          mode: "agent",
          shell_workspace_isolation: false,
        } as SessionPolicy;
      } else if (forcedChat) {
        next = { ...next, mode: "chat" } as SessionPolicy;
      }
    }
    if (fixed) {
      fixed.onChange(next as SessionPolicy);
      return;
    }
    setConfig({
      ...config,
      policy:
        target === "session"
          ? {
              ...policy,
              sessions: {
                ...policy.sessions,
                [session]: next as SessionPolicy,
              },
            }
          : { ...policy, [target]: next },
    });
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

  /** 切换权限预设时同步重置分组覆写、单工具覆写与细粒度规则，与 /tools preset 保持一致。 */
  function applyPreset(preset: PermissionPreset) {
    update({
      ...profile,
      risks: presetRisks(preset),
      categories: {},
      tools: {},
      rules: [],
      // 破坏性护栏跟随新预设的默认值，而不是沿用上一个预设下的开关状态
      guard_destructive: "preset",
    });
  }

  /** 从当前草稿中删除一条细粒度规则（保存后才写入配置）。 */
  function removeRule(ruleId: string) {
    update({
      ...profile,
      rules: (profile.rules ?? []).filter((rule) => rule.id !== ruleId),
    });
  }

  /** 计算展示在状态列的生效权限；有未保存草稿时仍保留会话级 L1 硬拒绝，其余按本地草稿即时推导。 */
  function resolvedStatus(name: string, tool?: ToolInfo): string {
    if (target === "session" && !dirtyPolicy) {
      return effective ? effectivePermission(tool) : "—";
    }
    if (
      target === "session" &&
      effective &&
      isHardL1Deny(tool?.trace, fullAccess)
    ) {
      return effectivePermission(tool);
    }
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

  function restoreSessionDefaults() {
    const sessions = { ...policy.sessions };
    delete sessions[session];
    setConfig({ ...config, policy: { ...policy, sessions } });
  }

  return {
    target,
    setTarget,
    session,
    setSession,
    catalog,
    refreshingConfig,
    effective,
    source,
    sessions,
    policy,
    profile,
    dirtyPolicy,
    mode,
    forcedChat,
    fullAccess,
    knownSessions,
    tools,
    update,
    updateTool,
    updateCategory,
    applyPreset,
    removeRule,
    resolvedStatus,
    restoreSessionDefaults,
  };
}
export type PolicyTarget = ReturnType<typeof usePolicyTarget>;
