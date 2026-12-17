import type {
  DirectUser,
  SessionPolicy,
  Settings,
  PermissionPreset,
  PermissionTrace,
  PolicyRule,
  RiskPolicy,
  ToolInfo,
  ToolPermission,
  ToolPolicy,
  ToolRisk,
} from "../api/types";
import i18n from "../i18n";

export function roleForTier(tier: Exclude<DirectUser["tier"], "owner">) {
  return tier === "trusted"
    ? "maintainer"
    : tier === "standard"
      ? "member"
      : tier;
}

export function tierSettings(config: Settings, tier: DirectUser["tier"]) {
  const role = tier === "owner" ? tier : roleForTier(tier);
  if (role === "blocked") return undefined;
  return (
    config.tiers?.[role] ??
    (role === "member"
      ? config.tiers?.standard
      : role === "maintainer"
        ? config.tiers?.trusted
        : undefined)
  );
}

export const RISK_ORDER: ToolRisk[] = [
  "safe",
  "normal",
  "sensitive",
  "dangerous",
];

// 内置分组的固定展示顺序；其余分组按字母序排列，插件与 MCP 排在内置之后。
export const BUILT_IN_CATEGORY_ORDER = [
  "core",
  "files",
  "shell",
  "web",
  "memory",
  "knowledge",
  "routine",
  "watch",
  "subagent",
  "qq",
  "feishu",
  "meme",
  "skills",
] as const;

const UNLOADED_CATEGORY = "unloaded";

export interface CategoryLabel {
  title: string;
  code: string | null;
}

export interface CategoryOverrideMatch {
  key: string;
  permission: ToolPermission;
}

export interface ToolCategoryItem {
  name: string;
  tool?: ToolInfo;
}

export interface ToolCategoryGroup {
  category: string;
  title: string;
  code: string | null;
  directOverride?: ToolPermission;
  parentOverride?: ToolPermission;
  canConfigureGroup: boolean;
  isWildcardParent: boolean;
  totalCount: number;
  customToolCount: number;
  items: ToolCategoryItem[];
}

export type TraceTone = "neutral" | "accent" | "warn" | "danger";

export interface TraceBadge {
  layer: string;
  label: string;
  tone: TraceTone;
  reason?: string;
}

export const RISK_META: Record<
  ToolRisk,
  { label: string; description: string }
> = {
  safe: {
    get label() {
      return i18n.t("permissions:risk.safe.label");
    },
    get description() {
      return i18n.t("permissions:risk.safe.description");
    },
  },
  normal: {
    get label() {
      return i18n.t("permissions:risk.normal.label");
    },
    get description() {
      return i18n.t("permissions:risk.normal.description");
    },
  },
  sensitive: {
    get label() {
      return i18n.t("permissions:risk.sensitive.label");
    },
    get description() {
      return i18n.t("permissions:risk.sensitive.description");
    },
  },
  dangerous: {
    get label() {
      return i18n.t("permissions:risk.dangerous.label");
    },
    get description() {
      return i18n.t("permissions:risk.dangerous.description");
    },
  },
};

export const PERMISSIONS: Record<ToolPermission, string> = {
  get deny() {
    return i18n.t("permissions:permission.deny");
  },
  get manual() {
    return i18n.t("permissions:permission.manual");
  },
  get auto() {
    return i18n.t("permissions:permission.auto");
  },
  get allow() {
    return i18n.t("permissions:permission.allow");
  },
};

export interface PermissionPresetSpec {
  value: PermissionPreset;
  label: string;
  shortLabel: string;
  hint: string;
  risks: RiskPolicy;
}

export const PERMISSION_PRESETS: PermissionPresetSpec[] = [
  {
    value: "strict",
    get label() {
      return i18n.t("permissions:preset.strict.label");
    },
    get shortLabel() {
      return i18n.t("permissions:preset.strict.shortLabel");
    },
    get hint() {
      return i18n.t("permissions:preset.strict.hint");
    },
    risks: {
      safe: "allow",
      normal: "manual",
      sensitive: "manual",
      dangerous: "manual",
    },
  },
  {
    value: "balanced",
    get label() {
      return i18n.t("permissions:preset.balanced.label");
    },
    get shortLabel() {
      return i18n.t("permissions:preset.balanced.shortLabel");
    },
    get hint() {
      return i18n.t("permissions:preset.balanced.hint");
    },
    risks: {
      safe: "allow",
      normal: "allow",
      sensitive: "auto",
      dangerous: "manual",
    },
  },
  {
    value: "autonomous",
    get label() {
      return i18n.t("permissions:preset.autonomous.label");
    },
    get shortLabel() {
      return i18n.t("permissions:preset.autonomous.shortLabel");
    },
    get hint() {
      return i18n.t("permissions:preset.autonomous.hint");
    },
    risks: {
      safe: "allow",
      normal: "allow",
      sensitive: "auto",
      dangerous: "auto",
    },
  },
  {
    value: "full_access",
    get label() {
      return i18n.t("permissions:preset.full_access.label");
    },
    get shortLabel() {
      return i18n.t("permissions:preset.full_access.shortLabel");
    },
    get hint() {
      return i18n.t("permissions:preset.full_access.hint");
    },
    risks: {
      safe: "allow",
      normal: "allow",
      sensitive: "allow",
      dangerous: "allow",
    },
  },
];

export const DEFAULT_RISKS: RiskPolicy = {
  ...PERMISSION_PRESETS.find((item) => item.value === "balanced")!.risks,
};

export function normalizeRisks(risks?: Partial<RiskPolicy>): RiskPolicy {
  return {
    safe: risks?.safe ?? DEFAULT_RISKS.safe,
    normal: risks?.normal ?? DEFAULT_RISKS.normal,
    sensitive: risks?.sensitive ?? DEFAULT_RISKS.sensitive,
    dangerous: risks?.dangerous ?? DEFAULT_RISKS.dangerous,
  };
}

export function normalizeCategories(
  categories?: Record<string, ToolPermission>,
): Record<string, ToolPermission> {
  return categories ?? {};
}

export function presetRisks(preset: PermissionPreset): RiskPolicy {
  const found = PERMISSION_PRESETS.find((item) => item.value === preset);
  return { ...(found?.risks ?? DEFAULT_RISKS) };
}

export function matchPreset(
  risks?: Partial<RiskPolicy>,
): PermissionPreset | "custom" {
  const normalized = normalizeRisks(risks);
  const found = PERMISSION_PRESETS.find((item) =>
    RISK_ORDER.every((level) => item.risks[level] === normalized[level]),
  );
  return found ? found.value : "custom";
}

export function policyPreset(profile: ToolPolicy): PermissionPreset | "custom" {
  if (
    profile.rules?.length ||
    Object.keys(profile.tools ?? {}).length ||
    Object.keys(profile.categories ?? {}).length
  )
    return "custom";
  return matchPreset(profile.risks);
}

export function toolRisk(tool?: ToolInfo): ToolRisk {
  const risk = tool?.risk;
  if (
    risk === "safe" ||
    risk === "normal" ||
    risk === "sensitive" ||
    risk === "dangerous"
  ) {
    return risk;
  }
  return "dangerous";
}

/** 获取工具所属分组；兼容未返回 category 字段的旧后端。 */
export function toolCategory(tool?: ToolInfo): string {
  const declared = tool?.category?.trim();
  if (declared) return declared;
  if (!tool) return UNLOADED_CATEGORY;
  const plugin = tool.plugin?.trim();
  if (plugin && plugin !== "builtin") {
    if (plugin.startsWith("mcp:") || plugin.startsWith("plugin:")) {
      return plugin;
    }
    return `plugin:${plugin}`;
  }
  return "core";
}

/** 返回 plugin:<id> / mcp:<server> 的上级总分组。 */
export function parentCategory(category: string): string | null {
  if (category.startsWith("mcp:")) return "mcp";
  if (category.startsWith("plugin:")) return "plugin";
  return null;
}

/** 判断是否为 MCP / 插件通配父分组。 */
export function isWildcardParentCategory(
  category: string,
): category is "mcp" | "plugin" {
  return category === "mcp" || category === "plugin";
}

/** 按精确分组 > 上级总分组（mcp / plugin）顺序查找分组策略覆写。 */
export function categoryOverride(
  policy: ToolPolicy,
  category: string,
): CategoryOverrideMatch | null {
  const categories = normalizeCategories(policy.categories);
  if (Object.hasOwn(categories, category)) {
    return { key: category, permission: categories[category] };
  }
  const parent = parentCategory(category);
  if (parent && Object.hasOwn(categories, parent)) {
    return { key: parent, permission: categories[parent] };
  }
  return null;
}

export function categoryPermission(
  policy: ToolPolicy,
  category: string,
): ToolPermission | undefined {
  return categoryOverride(policy, category)?.permission;
}

/** 返回未设置单工具覆写时的继承结果及其来源（分组策略或风险默认）。 */
export function inheritedSource(
  policy: ToolPolicy,
  tool?: ToolInfo,
): { permission: ToolPermission; fromCategory: boolean; categoryKey?: string } {
  const category = toolCategory(tool);
  if (category !== UNLOADED_CATEGORY) {
    const match = categoryOverride(policy, category);
    if (match) {
      return {
        permission: match.permission,
        fromCategory: true,
        categoryKey: match.key,
      };
    }
  }
  return {
    permission: normalizeRisks(policy.risks)[toolRisk(tool)],
    fromCategory: false,
  };
}

export function inheritedPermission(
  policy: ToolPolicy,
  tool?: ToolInfo,
): ToolPermission {
  return inheritedSource(policy, tool).permission;
}

/** 按后端的 fnmatch 语义匹配工具名通配符（支持 * 与 ?）。 */
function wildcardMatch(value: string, pattern: string): boolean {
  if (!pattern.includes("*") && !pattern.includes("?"))
    return value === pattern;
  const escaped = pattern
    .replace(/[.+^${}()|[\]\\]/g, "\\$&")
    .replace(/\*/g, ".*")
    .replace(/\?/g, ".");
  return new RegExp(`^${escaped}$`).test(value);
}

/**
 * 判断一条规则是否可能覆盖该工具，用于草稿态的「参数规则」标签。
 * action_prefix 规则依赖具体调用参数，草稿态无从判断，因此不计入。
 */
export function ruleCoversTool(
  rule: PolicyRule,
  name: string,
  tool?: ToolInfo,
): boolean {
  if (rule.action_prefix) return false;
  if (rule.tool && !wildcardMatch(name, rule.tool)) return false;
  if (rule.category) {
    const category = toolCategory(tool);
    const matches =
      category === rule.category ||
      ((rule.category === "mcp" || rule.category === "plugin") &&
        category.startsWith(`${rule.category}:`));
    if (!matches) return false;
  }
  if (rule.read_only != null && Boolean(tool?.read_only) !== rule.read_only)
    return false;
  return true;
}

/** 把规则的匹配条件整理成一行展示文本。 */
export function ruleCondition(rule: PolicyRule): string {
  const parts: string[] = [];
  if (rule.tool)
    parts.push(i18n.t("approvals:rules.matchTool", { name: rule.tool }));
  if (rule.category)
    parts.push(
      i18n.t("approvals:rules.matchCategory", { name: rule.category }),
    );
  if (rule.action_prefix)
    parts.push(
      i18n.t("approvals:rules.matchAction", { prefix: rule.action_prefix }),
    );
  if (rule.read_only === true)
    parts.push(i18n.t("approvals:rules.readOnlyOnly"));
  if (rule.read_only === false)
    parts.push(i18n.t("approvals:rules.writableOnly"));
  return (parts.length ? parts : [i18n.t("approvals:rules.matchAll")]).join(
    i18n.t("common:listSeparator"),
  );
}

const KNOWN_CATEGORY_TITLES: Record<string, () => string> = {
  core: () => i18n.t("permissions:category.core"),
  files: () => i18n.t("permissions:category.files"),
  shell: () => i18n.t("permissions:category.shell"),
  web: () => i18n.t("permissions:category.web"),
  memory: () => i18n.t("permissions:category.memory"),
  knowledge: () => i18n.t("permissions:category.knowledge"),
  routine: () => i18n.t("permissions:category.routine"),
  watch: () => i18n.t("permissions:category.watch"),
  subagent: () => i18n.t("permissions:category.subagent"),
  qq: () => i18n.t("permissions:category.qq"),
  feishu: () => i18n.t("permissions:category.feishu"),
  meme: () => i18n.t("permissions:category.meme"),
  skills: () => i18n.t("permissions:category.skills"),
  plugin: () => i18n.t("permissions:category.plugin"),
  mcp: () => i18n.t("permissions:category.mcp"),
  [UNLOADED_CATEGORY]: () => i18n.t("permissions:category.unloaded"),
};

/** 将原始 category 标识转为适合展示的标题与原始代码标签。 */
export function categoryLabel(category: string): CategoryLabel {
  if (category.startsWith("mcp:")) {
    const name = category.slice("mcp:".length);
    return {
      title: i18n.t("permissions:category.mcpServer", { name }),
      code: category,
    };
  }
  if (category.startsWith("plugin:")) {
    const name = category.slice("plugin:".length);
    return {
      title: i18n.t("permissions:category.pluginGroup", { name }),
      code: category,
    };
  }
  const resolver = KNOWN_CATEGORY_TITLES[category];
  if (resolver) {
    return {
      title: resolver(),
      code: category === UNLOADED_CATEGORY ? null : category,
    };
  }
  return { title: category, code: null };
}

function categorySortBucket(category: string): [number, number, string] {
  const builtinIndex = BUILT_IN_CATEGORY_ORDER.indexOf(
    category as (typeof BUILT_IN_CATEGORY_ORDER)[number],
  );
  if (builtinIndex >= 0) return [0, builtinIndex, category];
  if (category === UNLOADED_CATEGORY) return [4, 0, category];
  if (category === "plugin") return [2, 0, category];
  if (category.startsWith("plugin:")) return [2, 1, category];
  if (category === "mcp") return [3, 0, category];
  if (category.startsWith("mcp:")) return [3, 1, category];
  return [1, 0, category];
}

function compareCategories(a: string, b: string): number {
  const [ab, ai, as] = categorySortBucket(a);
  const [bb, bi, bs] = categorySortBucket(b);
  if (ab !== bb) return ab - bb;
  if (ai !== bi) return ai - bi;
  return as.localeCompare(bs);
}

/** 按 category / plugin:* / mcp:* 聚合工具，同时保留未加载工具与孤立分组覆写。 */
export function groupToolsByCategory({
  tools,
  profile,
  search,
  riskFilter,
  onlyCustom,
}: {
  tools: ToolInfo[];
  profile: ToolPolicy;
  search: string;
  riskFilter: ToolRisk | "all";
  onlyCustom: boolean;
}): {
  groups: ToolCategoryGroup[];
  totalToolCount: number;
  customCount: number;
} {
  const categories = normalizeCategories(profile.categories);
  const byName = new Map(tools.map((tool) => [tool.name, tool]));
  const buckets = new Map<string, ToolCategoryItem[]>();

  const addItem = (category: string, item: ToolCategoryItem) => {
    const list = buckets.get(category);
    if (list) list.push(item);
    else buckets.set(category, [item]);
  };

  for (const tool of tools) {
    addItem(toolCategory(tool), { name: tool.name, tool });
  }
  for (const name of Object.keys(profile.tools)) {
    if (!byName.has(name)) {
      addItem(UNLOADED_CATEGORY, { name });
    }
  }
  for (const category of Object.keys(categories)) {
    if (!buckets.has(category)) {
      buckets.set(category, []);
    }
  }

  const query = search.trim().toLowerCase();
  const groups: ToolCategoryGroup[] = [];

  for (const category of [...buckets.keys()].sort(compareCategories)) {
    const rawItems = [...(buckets.get(category) ?? [])].sort((a, b) =>
      a.name.localeCompare(b.name),
    );
    const label = categoryLabel(category);
    const directOverride = Object.hasOwn(categories, category)
      ? categories[category]
      : undefined;
    const parent = parentCategory(category);
    const parentOverride =
      parent && Object.hasOwn(categories, parent)
        ? categories[parent]
        : undefined;
    const customToolCount = rawItems.filter((item) =>
      Object.hasOwn(profile.tools, item.name),
    ).length;
    const groupMatchesQuery =
      !query ||
      [category, label.title, label.code ?? ""].some((text) =>
        text.toLowerCase().includes(query),
      );

    // 通配父分组（mcp / plugin）与孤立分组（对应插件/MCP 未加载）保留在列表中，方便主人查看或恢复继承。
    if (rawItems.length === 0) {
      if (riskFilter !== "all") continue;
      if (!groupMatchesQuery) continue;
      if (onlyCustom && !directOverride) continue;
      const isWildcardParent = isWildcardParentCategory(category);
      let wildcardToolCount = 0;
      if (isWildcardParent) {
        const prefix = `${category}:`;
        for (const [subCategory, subItems] of buckets.entries()) {
          if (subCategory.startsWith(prefix)) {
            wildcardToolCount += subItems.length;
          }
        }
      }
      groups.push({
        category,
        title: label.title,
        code: label.code,
        directOverride,
        parentOverride,
        canConfigureGroup: true,
        isWildcardParent,
        totalCount: isWildcardParent ? wildcardToolCount : 0,
        customToolCount: 0,
        items: [],
      });
      continue;
    }

    const filteredItems = rawItems.filter(({ name, tool }) => {
      if (riskFilter !== "all" && toolRisk(tool) !== riskFilter) return false;
      if (
        onlyCustom &&
        !directOverride &&
        !Object.hasOwn(profile.tools, name)
      ) {
        return false;
      }
      if (!query) return true;
      return (
        groupMatchesQuery ||
        [name, tool?.plugin, tool?.category, tool?.description].some((text) =>
          text?.toLowerCase().includes(query),
        )
      );
    });

    if (filteredItems.length === 0) continue;

    groups.push({
      category,
      title: label.title,
      code: label.code,
      directOverride,
      parentOverride,
      canConfigureGroup:
        category !== UNLOADED_CATEGORY ||
        Object.hasOwn(categories, UNLOADED_CATEGORY),
      isWildcardParent: false,
      totalCount: rawItems.length,
      customToolCount,
      items: filteredItems,
    });
  }

  const totalToolCount =
    byName.size +
    Object.keys(profile.tools).filter((name) => !byName.has(name)).length;
  const customCount =
    Object.keys(profile.tools).length + Object.keys(categories).length;

  return { groups, totalToolCount, customCount };
}

const TRACE_LAYER_META: Record<
  string,
  { label: () => string; tone: TraceTone }
> = {
  capability: {
    label: () => i18n.t("permissions:trace.layer.capability"),
    tone: "danger",
  },
  full_access: {
    label: () => i18n.t("permissions:preset.full_access.shortLabel"),
    tone: "warn",
  },
  tool: { label: () => i18n.t("permissions:trace.layer.tool"), tone: "accent" },
  category: {
    label: () => i18n.t("permissions:trace.layer.category"),
    tone: "accent",
  },
  risk: {
    label: () => i18n.t("permissions:trace.layer.risk"),
    tone: "neutral",
  },
  rule: { label: () => i18n.t("permissions:trace.layer.rule"), tone: "accent" },
  lease: {
    label: () => i18n.t("permissions:trace.layer.lease"),
    tone: "accent",
  },
  delegate: {
    label: () => i18n.t("permissions:trace.layer.delegate"),
    tone: "warn",
  },
  guard: { label: () => i18n.t("permissions:trace.layer.guard"), tone: "warn" },
  visibility: {
    label: () => i18n.t("permissions:trace.layer.visibility"),
    tone: "danger",
  },
  available: {
    label: () => i18n.t("permissions:trace.layer.available"),
    tone: "danger",
  },
  mode: { label: () => i18n.t("permissions:trace.layer.mode"), tone: "warn" },
  interactive: {
    label: () => i18n.t("permissions:trace.layer.interactive"),
    tone: "warn",
  },
  allowed_tools: {
    label: () => i18n.t("permissions:trace.layer.allowed_tools"),
    tone: "danger",
  },
  legacy: {
    label: () => i18n.t("permissions:trace.layer.legacy"),
    tone: "danger",
  },
  adapter: {
    label: () => i18n.t("permissions:trace.layer.adapter"),
    tone: "danger",
  },
};

const VISIBILITY_LABELS: Record<string, () => string> = {
  owner_any: () => i18n.t("permissions:trace.visibility.owner_any"),
  owner_private: () => i18n.t("permissions:trace.visibility.owner_private"),
  foreground_owner: () =>
    i18n.t("permissions:trace.visibility.foreground_owner"),
};

function traceBadgeFromServer(trace: PermissionTrace): TraceBadge {
  if (trace.layer === "visibility" && trace.reason.startsWith("visibility:")) {
    const key = trace.reason.slice("visibility:".length);
    const label = VISIBILITY_LABELS[key];
    if (label) {
      return {
        layer: trace.layer,
        label: label(),
        tone: "danger",
        reason: trace.reason,
      };
    }
  }
  const meta = TRACE_LAYER_META[trace.layer];
  if (meta) {
    return {
      layer: trace.layer,
      label: meta.label(),
      tone: meta.tone,
      reason: trace.reason || undefined,
    };
  }
  return {
    layer: trace.layer,
    label: trace.layer,
    tone: "neutral",
    reason: trace.reason || undefined,
  };
}

// 不可被策略草稿解除的 L1 硬底线层（mode 仍可由用户草稿实时切换并预览）。
export const HARD_L1_LAYERS = new Set([
  "capability",
  "guard",
  "adapter",
  "visibility",
  "available",
  "interactive",
  "allowed_tools",
  "legacy",
]);

/** 判断后端返回的 trace 是否属于不可被策略草稿解除的 L1 硬拒绝。 */
export function isHardL1Deny(trace?: PermissionTrace): boolean {
  return Boolean(
    trace && trace.decision === "deny" && HARD_L1_LAYERS.has(trace.layer),
  );
}

/** 按后端 deny 优先顺序在本地策略草稿中查找命中指定工具的第一条规则。 */
export function matchingPolicyRule(
  profile: ToolPolicy,
  name: string,
  tool?: ToolInfo,
): PolicyRule | undefined {
  const rules = profile.rules ?? [];
  return (
    rules.find(
      (rule) => rule.effect === "deny" && ruleCoversTool(rule, name, tool),
    ) ??
    rules.find(
      (rule) => rule.effect !== "deny" && ruleCoversTool(rule, name, tool),
    )
  );
}

/**
 * 查看指定会话且无未保存草稿时直接展示后端返回的 trace；
 * 存在本地草稿时仍保留会话级 L1 硬拒绝，其余层级（mode/rule/tool/category/risk）按本地草稿即时推导。
 */
export function deriveTraceBadge({
  name,
  tool,
  profile,
  target,
  mode,
  hasEffectiveCatalog,
  dirtyPolicy,
}: {
  name: string;
  tool?: ToolInfo;
  profile: ToolPolicy;
  target: string;
  mode: "agent" | "chat";
  hasEffectiveCatalog: boolean;
  dirtyPolicy: boolean;
}): TraceBadge | null {
  if (
    target === "session" &&
    hasEffectiveCatalog &&
    tool?.trace &&
    (!dirtyPolicy || isHardL1Deny(tool.trace))
  ) {
    return traceBadgeFromServer(tool.trace);
  }
  if (!tool) {
    return {
      layer: "available",
      label: i18n.t("approvals:notLoaded"),
      tone: "warn",
    };
  }
  if (mode === "chat" && !tool.chat) {
    return {
      layer: "mode",
      label: i18n.t("permissions:trace.layer.mode"),
      tone: "warn",
    };
  }
  if (policyPreset(profile) === "full_access") {
    return {
      layer: "full_access",
      label: TRACE_LAYER_META.full_access.label(),
      tone: "warn",
    };
  }
  const matchedRule = matchingPolicyRule(profile, name, tool);
  if (matchedRule) {
    return {
      layer: "rule",
      label: i18n.t("permissions:trace.layer.rule"),
      tone: matchedRule.effect === "deny" ? "danger" : "accent",
      reason: matchedRule.note || matchedRule.id,
    };
  }
  if (Object.hasOwn(profile.tools, name)) {
    return {
      layer: "tool",
      label: i18n.t("permissions:trace.layer.tool"),
      tone: "accent",
    };
  }
  if (categoryOverride(profile, toolCategory(tool))) {
    return {
      layer: "category",
      label: i18n.t("permissions:trace.layer.category"),
      tone: "accent",
    };
  }
  return {
    layer: "risk",
    label: i18n.t("permissions:trace.layer.risk"),
    tone: "neutral",
  };
}
