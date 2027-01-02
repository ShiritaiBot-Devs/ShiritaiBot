// Domain types mirroring the FastAPI/Pydantic models in src/shiritaibot.
// Keep this file in sync with config/__init__.py, core/__init__.py and web/__init__.py.

export type Protocol =
  | "chat_completions"
  | "responses"
  | "openai_subscription"
  | "anthropic"
  | "gemini"
  | "systemone";
export type CodexSandbox =
  "read-only" | "workspace-write" | "danger-full-access";
export type ClaudePermissionMode =
  "default" | "acceptEdits" | "auto" | "dontAsk" | "plan" | "bypassPermissions";
export type SubagentKind =
  | "shiritaibot"
  | "codex"
  | "claude_code"
  | "deepseek_harness"
  | "antigravity"
  | "generic";
export type ApprovalPolicy = "ask" | "never";
export type RoutineKind = "todo" | "event" | "course" | "reminder" | "job";
export type Urgency = "low" | "normal" | "high" | "critical";

export interface Instance {
  id: string;
  enabled: boolean;
}

export interface ProviderConfig extends Instance {
  preset?: string;
  protocol: Protocol;
  base_url: string;
  api_key: string;
  timeout: number;
  max_retries: number;
  proxy: string;
}

export interface SubscriptionUsage {
  calls: number;
  input_tokens: number;
  output_tokens: number;
}

export type SubscriptionStatus =
  | { saved: false }
  | {
      saved: true;
      account: string;
      status: "connected" | "disconnected" | "reauthorize";
      limit_reached: boolean;
      usage: { today: SubscriptionUsage; last_7_days: SubscriptionUsage };
    };

export interface ModelConfig extends Instance, ModelPricing {
  provider: string;
  model: string;
  max_output: number;
  reasoning_effort: string;
  max_context: number;
  // Anthropic prompt-cache lifetime; empty keeps the provider default.
  cache_ttl: "" | "5m" | "1h";
  modalities: ("text" | "image" | "audio" | "video")[];
  // API accepts an object or JSON editor text and returns a normalized object.
  extra_body: Record<string, unknown> | string;
  // embedding models only serve the embedding route; dims 0 keeps the default.
  kind: "text" | "embedding";
  dims: number;
}

export type Currency = "USD" | "CNY";

export interface TokenPrices {
  price_input: number;
  price_cached: number;
  price_output: number;
}

export interface ModelPricing extends TokenPrices {
  currency: Currency;
  price_auto?: boolean;
  price_offpeak?: TokenPrices | null;
}

export interface PricePreset {
  checked_at: number;
  default: ModelPricing;
  cny: ModelPricing | null;
  long_context: [number, number, number, number] | null;
  writes: "5m/1h" | "30m/12h" | null;
}

export interface AdapterConfig extends Instance {
  type?: "onebot11" | "feishu" | "qq_official";
  url: string;
  token: string;
  self_id: string;
  owner_id: string;
  auto_start: string[];
  auto_start_after: number;
  app_id?: string;
  qq_sandbox?: boolean;
  qq_transport?: "websocket" | "webhook";
  qq_group_management?: boolean;
  qq_group_reply_limit?: 5 | 50;
  qq_markdown?: boolean;
  qq_input_notify?: boolean;
  qq_stream?: boolean;
  app_secret?: string;
  app_secret_configured?: boolean;
  domain?: "feishu" | "lark";
  wake_keywords?: string[];
  feishu_group_context?: boolean;
  memory_profile?: string;
}

export interface QQOfficialChat {
  session: string;
  name: string;
  present: boolean | null;
  active_messages: boolean | null;
  full_messages: boolean | null;
}

export interface FeishuQrRegistration {
  id: string;
  domain: "feishu" | "lark";
  status: "waiting" | "authorized" | "applied" | "denied" | "expired" | "error";
  expires_in: number;
  qr_url?: string;
  app_id?: string;
  adapter_id?: string;
  message?: string;
}

export interface FeishuQrAdapter {
  adapter_id: string;
  enabled: boolean;
  memory_profile: "feishu" | "default";
}

export interface SubagentConfig extends Instance {
  kind: SubagentKind;
  native_tools: string[];
  native_skills: string[];
  native_manual_approval: boolean;
  instructions: string;
  command: string[];
  model: string;
  proxy: string;
  antigravity_mode: "" | "accept-edits" | "auto" | "plan";
  sandbox: CodexSandbox;
  network_access: boolean;
  permission_mode: ClaudePermissionMode;
  tools: string[];
  allowed_tools: string[];
  disallowed_tools: string[];
  permission_preset: string;
  approval_policy: ApprovalPolicy;
  add_dirs: string[];
}

export interface PluginConfig extends Instance {
  settings: Record<string, unknown>;
}

export interface PluginTemplate {
  name: string;
  hint?: string;
  display_item?: string;
  hide_hint_in_list?: boolean;
  properties: Record<string, PluginSettingSchema>;
}

/** JSON Schema plus the `x-` extensions produced from AstrBot-style `_conf_schema.json`. */
export interface PluginSettingSchema {
  type?: string;
  title?: string;
  description?: string;
  default?: unknown;
  enum?: unknown[];
  minimum?: number;
  maximum?: number;
  pattern?: string;
  writeOnly?: boolean;
  items?: PluginSettingSchema;
  properties?: Record<string, PluginSettingSchema>;
  required?: string[];
  additionalProperties?: boolean | PluginSettingSchema;
  "x-obvious-hint"?: boolean;
  "x-invisible"?: boolean;
  "x-special"?: string;
  "x-labels"?: string[];
  "x-subtitles"?: string[];
  "x-step"?: number;
  "x-widget"?: "textarea" | "slider" | "editor" | "dict" | "template_list";
  "x-editor"?: { language?: string; theme?: string };
  "x-name"?: string;
  "x-template-schema"?: Record<string, PluginSettingSchema>;
  "x-templates"?: Record<string, PluginTemplate>;
}

export interface PluginInfo extends Instance {
  name: string;
  description: string;
  status: "loaded" | "disabled" | "error";
  error: string;
  api?: 1 | 2;
  version?: string;
  author?: string;
  repo?: string;
  short_description?: string;
  support_platforms?: string[];
  settings_schema?: PluginSettingSchema;
  defaults?: Record<string, unknown>;
  tools?: { name: string; risk: string; safe: boolean }[];
  commands?: { command: string; description: string; owner_only: boolean }[];
  hooks?: { event: string; handler: string; priority: number }[];
}

export interface SkillsConfig {
  enabled: boolean;
  inject: boolean;
  disabled: string[];
}

export type ToolRisk = "safe" | "normal" | "sensitive" | "dangerous";

export interface McpServerConfig extends Instance {
  transport: "stdio" | "http";
  command: string[];
  env: Record<string, string> | string;
  cwd: string;
  url: string;
  headers: Record<string, string> | string;
  timeout: number;
  risk: ToolRisk;
  tool_risks: Record<string, ToolRisk>;
  disabled_tools: string[];
}

export interface SkillInfo {
  name: string;
  description: string;
  source: "bundled" | "installed";
  path: string;
  overrides: boolean;
  enabled: boolean;
  error: string;
  license?: string;
}

export interface SkillDetail extends SkillInfo {
  content: string;
  files: { path: string; bytes: number }[];
}

export interface McpToolInfo {
  name: string;
  original: string;
  description: string;
  risk: ToolRisk;
  read_only_hint: boolean;
  enabled: boolean;
  error: string;
}

export interface McpServerStatus {
  id: string;
  enabled: boolean;
  transport: string;
  status: "connected" | "connecting" | "error" | "disabled";
  error: string;
  server: { name?: string; version?: string };
  instructions: string;
  tools: McpToolInfo[];
}

export interface PersonaConfig extends Instance {
  name: string;
  prompt: string;
}

export interface ContextConfig {
  strategy: "compress" | "discard";
  max_turns: number;
  compression_model: string;
  compression_tool_chars: number;
  tool_inline_chars: number;
  deferred_tools: boolean;
  deferred_tools_threshold: number;
  compression_failure: "discard" | "error";
  keep_recent_turns: number;
  history_hint: boolean;
}

export interface MemoryProfileConfig {
  name: string;
  audience: "personal" | "shared";
}

export interface MemoryProfile extends MemoryProfileConfig {
  id: string;
}

export interface MemoryConfig {
  auto_provision_user_bank: boolean;
  profiles: Record<string, MemoryProfileConfig>;
  sessions: Record<string, string>;
  inject: boolean;
  inject_chars: number;
  chat_inject_chars: number;
  extract: boolean;
  extract_messages: number;
  extract_idle_minutes: number;
}

export interface VisionConfig {
  caption: boolean;
  max_images: number;
}

export interface MemeCategory {
  name: string;
  description: string;
}

export interface MemeConfig {
  enabled: boolean;
  capacity: number;
  categories: MemeCategory[];
  collect: boolean;
  collect_rate: number;
  stickers_only: boolean;
  persona_check: boolean;
  fit_threshold: number;
  inject: boolean;
  max_per_reply: number;
}

export interface MemeRecord {
  id: string;
  category: string;
  description: string;
  mime: string | null;
  bytes: number;
  source: "group" | "agent" | "manual";
  origin: string;
  created: string;
}

export interface MemeListing extends Paginated<MemeRecord> {
  count: number;
  capacity: number;
  counts: Record<string, number>;
  index: MemoryStatus;
}

export interface KnowledgeConfig {
  libraries: Record<string, { name: string }>;
  sessions: Record<string, string>;
  enabled: boolean;
  chat: boolean;
  chunk_chars: number;
  chunk_overlap: number;
  max_file_mb: number;
}

export interface KnowledgeLibrary {
  id: string;
  name: string;
}

export interface KnowledgeDocument {
  id: string;
  title: string;
  filename: string;
  format: string;
  bytes: number;
  sha256: string;
  chars: number;
  chunks: number;
  source: "web" | "qq" | "agent";
  origin: string;
  created: number;
  duplicate?: boolean;
}

export interface KnowledgeListing extends Paginated<KnowledgeDocument> {
  documents: number;
  chunks: number;
  bytes: number;
  index: MemoryStatus;
}

export interface KnowledgeChunk {
  seq: number;
  label: string;
  text: string;
}

export interface KnowledgeDetail extends KnowledgeDocument {
  items: KnowledgeChunk[];
}

export interface KnowledgeHit extends KnowledgeChunk {
  document: string;
  title: string;
  score: number;
  match: "hybrid" | "keyword" | "semantic";
}

export interface EmotionConfig {
  enabled: boolean;
  sensitivity: number;
  tone: number;
  initiative: number;
  persistence: number;
  developer: boolean;
  judge_weight: number;
  rules_weight: number;
  sentiment_weight: number;
}

export interface GroupContextConfig {
  enabled: boolean;
  inject_messages: number;
  inject_chars: number;
  summarize_gap: boolean;
  summary_max_tokens: number;
  query_tool: boolean;
  interject_mode: "off" | "simple" | "heartflow";
  heartflow: {
    activity: number;
    focus_seconds: number;
    max_streak: number;
    rest_seconds: number;
    energy_curve: "flat" | "linear" | "exponential";
    energy_recovery_minutes: number;
    debounce_seconds: number;
    min_judge_interval: number;
    developer: boolean;
  };
  interject_probability: number;
  interject_cooldown: number;
  interject_max_per_hour: number;
}

export type ToolPermission = "deny" | "manual" | "auto" | "allow";
export type PermissionDecision = "deny" | "approve" | "auto" | "allow";
export type RiskPolicy = Record<ToolRisk, ToolPermission>;
export type PermissionPreset =
  "strict" | "balanced" | "autonomous" | "full_access";

export interface PermissionTrace {
  decision: PermissionDecision;
  layer: string;
  rule_id: string;
  effective_risk: string;
  action_key: string;
  sensitive_guard: string;
  reason: string;
}

export interface PolicyRule {
  id: string;
  effect: ToolPermission;
  /** 精确工具名或通配符（如 shell、qq_*）；空表示不限工具。 */
  tool?: string;
  /** 分组名，如 qq、mcp:<server>、plugin:<id>；空表示不限分组。 */
  category?: string;
  /** 参数评估出的 action_key 前缀，如 shell:pytest；空表示不限参数。 */
  action_prefix?: string;
  /** true 仅匹配只读工具，false 仅匹配非只读工具。 */
  read_only?: boolean | null;
  note?: string;
}

export interface ToolPolicy {
  access_version?: 2;
  risks: RiskPolicy;
  /** 按分组覆盖权限（支持内置分类、plugin:<id>、mcp:<server> 及 mcp/plugin 总分组）。 */
  categories?: Record<string, ToolPermission>;
  tools: Record<string, ToolPermission>;
  /** 细粒度参数规则；deny 恒先于其他规则与工具覆写生效。 */
  rules?: PolicyRule[];
}

export interface SessionPolicy extends ToolPolicy {
  mode: "agent" | "chat";
  shell_workspace_isolation?: boolean;
  collaboration?: "inherit" | "collaborative" | "isolated";
}

export type MemberRole = "admin" | "maintainer" | "member";

export interface CollaborationConfig {
  boundaries?: Record<string, "isolated" | "collaborative">;
  paradigm: "pragmatism" | "resurrection";
  member_roles: MemberRole[];
  include_enabled_groups: boolean;
  unified_memory_profile: string;
  unified_knowledge_library: string;
}

/** 记忆库中的长期免问授权（工具级或规则级）。 */
export interface GrantRecord {
  id: string;
  scope: string;
  tool: string;
  risk?: string;
  reason?: string;
  created: number;
  rule_id?: string;
  action_prefix?: string;
  label?: string;
}

export type LeaseScope = "session" | "turn" | "goal";

/** 内存态临时租约，进程重启或作用域结束时自动失效。 */
export interface GrantLeaseInfo {
  id: string;
  scope: string;
  scope_kind: LeaseScope;
  scope_id: string;
  tool: string;
  category: string;
  action_prefix: string;
  label: string;
  remaining_seconds: number;
  granted_by: string;
}

export interface GrantsResponse {
  grants: GrantRecord[];
  leases: GrantLeaseInfo[];
}

export interface ToolInfo {
  name: string;
  description: string;
  plugin: string;
  category?: string;
  risk: string;
  safe: boolean;
  /** 基础对话工具，在 Chat 模式下也可开放。 */
  chat: boolean;
  read_only?: boolean;
  explanation?: string;
  permission: ToolPermission;
  decision: string;
  trace?: PermissionTrace;
}

export interface ToolCatalog {
  session: string;
  policy: SessionPolicy;
  source: "session" | "channel" | "tier" | "dm_policy_overrides" | "default";
  policy_source?: NonNullable<UserCapabilities["preview"]>["source"];
  tools: ToolInfo[];
  revision?: string;
  platform?: "feishu" | "web" | "qq" | "qq_official";
  active?: boolean;
}

export type ExecutionPreset = Exclude<PermissionPreset, "full_access">;
export interface Policy {
  execution_presets?: Partial<Record<ExecutionPreset, ToolPolicy>>;
  owner_default: SessionPolicy;
  private_default: SessionPolicy;
  group_default: SessionPolicy;
  sessions: Record<string, SessionPolicy>;
  proactive_default: ToolPolicy;
  denied_tools: string[];
  scope_tools: Record<string, string[]>;
  approval_timeout: number;
  approval_allow_threshold: number;
  approval_deny_threshold: number;
  approval_on_deny: "deny" | "fallback";
  approval_on_unsure: "deny" | "fallback";
  shell_command: string[];
  max_steps: number;
  max_turn_seconds: number;
  max_context_tokens: number;
  dynamic_subagent: boolean;
  dynamic_subagent_model_override: boolean;
  debounce_enabled: boolean;
  debounce_seconds: number;
  debounce_max_seconds: number;
  debounce_suffixes: string[];
}

export interface ProactiveConfig {
  enabled: boolean;
  timezone: string;
  quiet_start: string;
  quiet_end: string;
  throttle_seconds: number;
}

export interface WebSearchConfig {
  enabled: boolean;
  provider: "tavily" | "serpapi" | "deepseek";
  max_results: number;
  timeout: number;
  tavily: { api_key: string; search_depth: string; topic: string };
  serpapi: { api_key: string; hl: string; gl: string };
  deepseek: { api_key: string; need_content: boolean; localization: string };
}

export interface Paginated<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface HelpMenuSectionSetting {
  id: string;
  visible: boolean;
}

export interface HelpMenuSection {
  id: string;
  title: string;
}

export interface SessionLocale {
  session: string;
  locale: "zh-CN" | "en";
}

export type DirectUserTier =
  MemberRole | "trusted" | "standard" | "guest" | "blocked";
export interface AccessRow {
  adapter_id: string;
  kind: "private" | "group";
  id: string;
  channel: string;
  session: string;
  name: string;
  user_id: string;
  tier: DirectUser["tier"] | "";
  owner: boolean;
  friend: boolean;
  allowed: boolean;
  reason:
    | "adapter_disabled"
    | "blocked"
    | "ignored"
    | "owner"
    | "owner_only"
    | "open"
    | "allowlist"
    | "friend"
    | "not_allowed"
    | "group_enabled"
    | "group_disabled";
}
export interface AccessDirectory {
  rows: AccessRow[];
  dm_policies: Record<string, SessionPolicy>;
}
export interface AccessRules {
  groups: string[];
  friends: string[];
  ignore_users: string[];
  auto_enable_new_groups: boolean;
}
export interface AccessConfig {
  instances: Record<string, AccessRules>;
}
export interface AccessDraft {
  adapters: Pick<
    AdapterConfig,
    "id" | "type" | "owner_id" | "enabled" | "app_id" | "domain"
  >[];
  access: AccessConfig;
  dm_access: DmAccess;
}
export interface DmAccess {
  mode: "legacy" | "owner_only" | "allowlist" | "friends" | "open";
  default_tier: Exclude<DirectUserTier, "blocked">;
  auto_enable_new_friends: boolean;
  welcome_message: string;
  reject_reply: string;
}
export interface DmQuota {
  limit_kind: "unlimited" | "tokens" | "turns" | "cost";
  limit_period: "day" | "week" | "month";
  limit_value: number;
  max_sessions: number;
  max_requests_per_minute: number;
  max_requests_per_day: number;
  max_tokens_per_day: number;
  max_concurrent_turns: number;
  max_routines: number;
}
export interface UserTierConfig {
  policy: SessionPolicy | null;
  allowed_models: string[];
  allow_goal: boolean;
  personal_memory: boolean;
  quota: DmQuota;
}
export interface UserPointer {
  binding: string;
  scope: string;
  actor_id: string;
  user_id: string;
  nickname: string;
  source: string;
  last_seen: number;
}

export type GrantRole = MemberRole | "guest";
export interface UserCapabilities {
  groups: string[];
  tools: UserCapability[];
  preview?: {
    mode: "agent" | "chat";
    source:
      | "tier"
      | "group_default"
      | "private_default"
      | "owner_default"
      | "session"
      | "dm_policy_overrides"
      | "channel";
    approval:
      | "group_user"
      | "user"
      | NonNullable<UserCapabilities["preview"]>["source"];
    collaborative: boolean;
    forced_chat: boolean;
    launch?: { decision: PermissionDecision; explanation: string };
  };
}

export interface UserCapability {
  trace?: PermissionTrace | null;
  explanation?: string;
  virtual?: boolean;
  scope: "user" | "role" | null;
  granted: boolean;
  builtin: boolean;
  name: string;
  category: string;
  description: string;
  source: string | null;
}

export interface UserPreferences {
  preferred_channel: string;
  grants: Record<string, boolean>;
}

export interface DirectUser extends UserPreferences {
  id: string;
  readonly autonomy: Partial<ToolPolicy>;
  pointers: UserPointer[];
  display_name: string;
  tier: DirectUserTier | "owner";
  tokens_today: number;
  tokens_month: number;
  quota: {
    kind: DmQuota["limit_kind"];
    period: DmQuota["limit_period"];
    used: number;
    limit: number;
    reset_at: string | null;
  };
  identities: {
    channel_ref: string;
    adapter_id: string;
    reachable: boolean;
    platform_user_id: string;
    nickname_cache: string;
  }[];
  sessions: {
    id: string;
    channel_ref: string;
    title: string;
    number: number;
    active: number;
    last_message_at: number;
  }[];
}

export interface RuntimeLimits {
  subagent_concurrency: number;
  subagent_capacity: number;
  session_queue: number;
  tool_repeats: number;
  goal_continuations: number;
  tool_timeout_seconds: number;
  routine_retention_days: number;
  routine_batch_size: number;
  web_history: number;
  web_attachments: number;
  web_attachment_mb: number;
  group_messages: number;
  short_term_days: number;
  short_term_candidates: number;
  memory_search_results: number;
  knowledge_search_results: number;
  directory_entries: number;
}

export interface WatchConfig {
  enabled: boolean;
  max_active_per_session: number;
  max_active_total: number;
  concurrency: number;
  max_errors: number;
  max_l2_calls_per_day: number;
  script_timeout_ms: number;
  script_max_steps: number;
  max_state_bytes: number;
  tool_min_intervals: Record<string, number>;
  allow_private_http: boolean;
}

import type { SttConfig, TtsConfig } from "./voice";

export interface Settings {
  stt: SttConfig;
  tts: TtsConfig;
  role_grants?: Partial<Record<GrantRole, Record<string, boolean>>>;
  limits: RuntimeLimits;
  watch: WatchConfig;
  public_personas: string[];
  providers: ProviderConfig[];
  models: ModelConfig[];
  pricing_updates: boolean;
  routes: Record<string, string[]>;
  session_routes: Record<string, Record<string, string[]>>;
  web_input_prediction: boolean;
  agent_split: boolean;
  agent_chat_handoff: boolean;
  adapters: AdapterConfig[];
  access: AccessConfig;
  dm_access: DmAccess;
  tiers: Partial<
    Record<Exclude<DirectUser["tier"], "blocked">, UserTierConfig>
  >;
  collaboration: CollaborationConfig;
  subagents: SubagentConfig[];
  plugins: PluginConfig[];
  skills: SkillsConfig;
  mcp_servers: McpServerConfig[];
  policy: Policy;
  proactive: ProactiveConfig;
  web_search: WebSearchConfig;
  concurrency: number;
  /** Bot language for sessions without a /lang override. */
  locale: "zh-CN" | "en";
  persona: string;
  personas: PersonaConfig[];
  default_persona: string;
  work_prompt: string;
  assistant_name: string;
  owner_name: string;
  wake_keywords: string[];
  wake_keyword_mode: "contains" | "prefix";
  group_command_require_wake: boolean;
  private_require_keyword: boolean;
  onebot_forward_long_messages: boolean;
  onebot_forward_threshold: number;
  segmented_replies: boolean;
  reply_segment_threshold: number;
  reply_separators: string;
  reply_delay_mode: "fixed" | "standard_delay";
  reply_delay_seconds: number;
  help_menu_style: "text" | "light" | "dark";
  help_menu_sections: HelpMenuSectionSetting[];
  context: ContextConfig;
  group_context: GroupContextConfig;
  memory: MemoryConfig;
  vision: VisionConfig;
  meme: MemeConfig;
  knowledge: KnowledgeConfig;
  emotion: EmotionConfig;
}

export interface Health {
  status: string;
  version: string;
  instance_id: string;
  restart_available: boolean;
  config_version: number;
  adapters: Record<string, string>;
  adapter_diagnostics?: Record<string, string>;
  plugins: string[];
  tools: string[];
  actors: number;
  subagents: number;
}

export interface CommandInfo {
  name: string;
  description: string;
}

export interface DiscoveredModel {
  id: string;
  name: string;
  max_output: number;
  // Provider-reported prices or a verified local preset. Null means unknown.
  pricing: ModelPricing | null;
}

export interface ModelTestResult {
  text: string;
  usage: Record<string, number>;
}

export interface TokenBucket {
  hour: string;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  total_tokens: number;
  llm_calls: number;
  incoming_messages: number;
  outgoing_messages: number;
  messages: number;
  failed_turns: number;
  // Total tokens per model in this hour.
  models: Record<string, number>;
  model_performance?: Record<string, ModelPerformance>;
}

export interface ModelPerformance {
  error_rate: number;
  tps: number | null;
  ttft_ms: number | null;
}

export interface ExchangeRate {
  usd_cny: number | null;
  updated_at: number | null;
  stale: boolean;
}

export interface Statistics {
  speech?: {
    calls: number;
    failures: number;
    seconds: number;
    costs: Record<string, number>;
  };
  hours: number;
  bucket_hours: 1 | 24;
  timezone: string;
  buckets: TokenBucket[];
  start: string;
  end: string;
  totals: Omit<TokenBucket, "hour" | "models" | "model_performance"> & {
    cache_hit_rate: number | null;
  };
  models: ModelUsage[];
  // Estimated spend of priced models, summed per currency.
  costs: Partial<Record<Currency, number>>;
}

export interface ModelUsage {
  model: string;
  model_label?: string;
  llm_calls: number;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  total_tokens: number;
  cache_hit_rate: number | null;
  cost: number | null;
  currency: Currency | null;
}

export interface ExternalEvent {
  source: string;
  kind: string;
  dedup_key: string;
  title: string;
  payload: Record<string, unknown>;
  urgency: Urgency;
  occurred_at: string;
}

export interface TriageDecision {
  decision: "notify" | "digest" | "log" | "ignore";
  message: string;
  reason: string;
  urgency: Urgency;
}

export type LogLevel = "DEBUG" | "LOG" | "WARNING" | "ERROR";

export interface LogEntry {
  at: string;
  level: LogLevel;
  source: string;
  tags: string[];
  message: string;
  error?: string;
}

export interface LogFeed {
  entries: LogEntry[];
  sources: string[];
}

export interface ActivityRecord {
  id: string;
  scope: string;
  kind: string;
  detail: string;
  at: string;
}

export type ApprovalStatus =
  "pending" | "approved" | "denied" | "expired" | "cancelled";

export type ApprovalGrantMode = "once" | "quick" | "always";

export interface ApprovalRecord {
  id: string;
  scope: string;
  tool: string;
  args: Record<string, unknown>;
  hash: string;
  status: ApprovalStatus;
  expires: number;
  turn: string;
  reviewer?: "human" | "model";
  reason?: string;
  /** 生效的风险等级；敏感/危险时「始终允许」带高危提醒。 */
  risk?: string;
  can_grant?: boolean;
  grant_prefix?: string;
  grant_label?: string;
  goal_id?: string;
}

export interface EventRecord {
  id: string;
  scope?: string;
  status: string;
  event: ExternalEvent;
  decision?: TriageDecision;
  processed_at?: string;
}

export interface RoutineRecord {
  id: string;
  scope: string;
  kind: RoutineKind;
  title: string;
  due: string | null;
  end: string | null;
  cron: string;
  timezone: string;
  status: string;
  next_fire: number | null;
}

export interface AgentInstance {
  id: string;
  kind: string;
  permissions: Record<string, unknown>;
  resumable: boolean;
  streaming: boolean;
  tool_progress: boolean;
}
export interface AgentRound {
  round: number;
  prompt: string;
  result?: string;
  error?: string;
  question?: string;
  status: string;
  events?: { kind: string; text: string }[];
  denied?: string[];
  stderr?: string;
  elapsed_ms?: number;
  exit_code?: number;
  events_truncated?: boolean;
  truncated?: boolean;
}
export interface SubagentRunRecord {
  custom_workspace?: boolean;
  mode?: "direct" | "delegated";
  kind?: string;
  id: string;
  scope?: string;
  instance: string;
  status: string;
  workspace: string;
  result?: string;
  error?: string;
  exit_code?: number | null;
  native_session_id?: string | null;
  truncated?: boolean;
  task?: string;
  question?: string;
  reply?: string;
  round?: number;
}

export interface ReplyRecord {
  id: string;
  scope: string;
  text: string;
  at: string;
}

export interface SessionRecord {
  id: string;
  scope?: string;
  mode: string;
  actor: string;
  owner?: boolean;
  group?: boolean;
  background?: boolean;
}

export interface WebChat {
  id: string;
  title: string;
  pinned: boolean;
  workspace: string | null;
}

export interface OneBotGroup {
  id: string;
  name: string;
  enabled: boolean;
}

export interface ChatWorkspaceInfo {
  path: string;
  custom: boolean;
}

export interface ChatAttachmentRef {
  id: string;
  name: string;
}

export interface ChatAttachment extends ChatAttachmentRef {
  size: number;
  workspace?: string;
}

export interface QueuedChatMessage {
  id: string;
  text: string;
  attachments: ChatAttachmentRef[];
}

export interface ChatContextUsage extends ContextUsageSnapshot {
  modes?: Partial<Record<"chat" | "work", ContextUsageSnapshot>>;
}

export interface SessionComposerInfo {
  budget: number;
  config: {
    mode: "agent" | "chat";
    routes: Record<string, string[]>;
    risks: RiskPolicy;
    preset?: PermissionPreset | "custom";
  } | null;
}

export type ContextBreakdownKey =
  | "system"
  | "skills"
  | "tools"
  | "mcpTools"
  | "memory"
  | "messages"
  | "toolResults";

export interface ContextUsageSnapshot {
  model: string;
  used: number;
  limit: number;
  unit: "tokens";
  limit_source?: "window" | "budget";
  estimated: boolean;
  input_tokens?: number;
  input_estimated?: boolean;
  reserved_output?: number;
  breakdown?: Partial<Record<ContextBreakdownKey, number>>;
  /** Prompt-cache accounting for the previous call; absent when the provider is silent. */
  cache?: { cached: number; input: number };
  cache_hit_rate?: number | null;
}

export interface TurnRecord {
  id: string;
  scope?: string;
  status: string;
  started?: string;
  finished?: string;
  steps?: number;
  route?: string;
  actor?: string;
}

export interface ToolCall {
  id: string;
  type?: string;
  function: { name: string; arguments: string };
}

/** A plugin's picture or file in a web chat (`/api/chat-media/{id}`). */
export interface ChatMedia {
  id: string;
  kind: "image" | "file";
  name: string;
  mime: string;
  size: number;
  caption: string;
}

export interface HistoryMessage {
  _editable?: boolean;
  _versions?: number[];
  _tool_elapsed_ms?: number;
  _help_image?: string;
  _media?: ChatMedia;
  _file_diffs?: FileDiff[];
  _shell_output?: {
    exit_code: number;
    stdout: string;
    stderr: string;
    truncated?: boolean;
  };
  _seq?: number;
  _stream_id?: string;
  _original_content?: string;
  _display_content?: string;
  _attachments?: ChatAttachmentRef[];
  _client_ids?: string[];
  _elapsed_seconds?: number;
  _proactive_trace?: { elapsed_seconds: number | null };
  _turn_id?: string;
  _turn_status?: string;
  role: "user" | "assistant" | "tool";
  content?: string;
  tool_calls?: ToolCall[];
  tool_call_id?: string;
  _speaker?: string;
}

export interface ProactiveTrace {
  title: string;
  source: string;
  kind: string;
  importance: number | null;
  failed: boolean;
  steps: {
    at: string | null;
    stage: string;
    detail: string;
    messages?: HistoryMessage[];
  }[];
}

export interface FileDiff {
  path: string;
  patch: string;
  added: number;
  removed: number;
  truncated?: boolean;
}

export type MemoryKind = "entity" | "fact" | "event" | "conflict";

// One rendered line of the long-term memory store (memory/longterm.py).
export interface MemoryRecord {
  id: string;
  type: MemoryKind;
  status: string;
  text: string;
}

export interface MemoryStar extends MemoryRecord {
  type: Exclude<MemoryKind, "conflict">;
  weight: number;
  time: number;
}

export interface MemoryGraph {
  nodes: MemoryStar[];
  edges: {
    source: string;
    target: string;
    type: "participant" | "subject" | "similar" | "timeline";
  }[];
  truncated: boolean;
}

export interface MemoryEvidence {
  source: string;
  quote: string;
  recorded: string;
  verdict: string;
}

// memory_get output; fields depend on the item type.
export interface MemoryDetail {
  id: string;
  type: MemoryKind;
  status: string;
  text?: string;
  name?: string;
  aliases?: string[];
  summary?: string;
  facts?: string[];
  events?: string[];
  history?: string[];
  items?: string[];
  note?: string;
  resolution?: string;
  authority?: string;
  evidence?: MemoryEvidence[];
  superseded_by?: string;
  replaced?: string[];
}

export interface MemoryStatus {
  model: string | null;
  indexed: number;
  pending: number;
}

export interface RoutineDraft {
  session?: string;
  kind: RoutineKind;
  title: string;
  due: string | null;
  cron: string;
  timezone?: string;
}

export interface ConfigSaveResult {
  ok: boolean;
  version: number;
  warnings?: string[];
}

export interface ConfigSnapshot {
  forceOnboarding?: boolean;
  settings: Settings;
  revision?: string;
}

export interface DiagnosticsResult {
  warnings: string[];
}

export interface RecordMap {
  activity: ActivityRecord;
  approval: ApprovalRecord;
  event: EventRecord;
  routine: RoutineRecord;
  subagent_run: SubagentRunRecord;
  reply: ReplyRecord;
  session: SessionRecord;
  turn: TurnRecord;
}

export type RecordKind = keyof RecordMap;

export type UpdatePhase =
  "idle" | "downloading" | "building" | "deploying" | "restarting" | "failed";

export interface UpdateStatus {
  mode?: "installer" | "git";
  phase: UpdatePhase;
  message: string;
  target: { kind: "release" | "commit"; ref: string } | null;
  output: string[];
  available: boolean;
  reason: string | null;
  repository: string;
  current: {
    version: string;
    kind: "release" | "commit" | null;
    ref: string | null;
    sha: string | null;
    deployed_at: string | null;
  };
}

export interface ReleaseInfo {
  tag: string;
  name: string;
  body: string;
  prerelease: boolean;
  published_at: string | null;
  url: string | null;
}

export interface ReleaseListing {
  items: ReleaseInfo[];
  total: number;
  page: number;
}

export interface UpdateInspect {
  files: { path: string; kind: "modified" | "removed" }[];
  patch: string | null;
}

export interface CommitPreview {
  branch?: string;
  sha: string;
  message: string;
  date: string | null;
  url: string | null;
  base: string | null;
  ahead_by: number;
  commits: {
    sha: string;
    message: string;
    author: string;
    date: string | null;
  }[];
}
