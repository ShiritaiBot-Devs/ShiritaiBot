import type {
  AgentInstance,
  AgentRound,
  SubagentRunRecord,
  ApprovalGrantMode,
  AccessDirectory,
  AccessDraft,
  DirectUser,
  UserCapability,
  UserCapabilities,
  GrantRole,
  DirectUserTier,
  UserPointer,
  UserPreferences,
  SessionLocale,
  CommandInfo,
  ConfigSaveResult,
  ConfigSnapshot,
  DiagnosticsResult,
  DiscoveredModel,
  FeishuQrAdapter,
  FeishuQrRegistration,
  GrantsResponse,
  Health,
  HelpMenuSection,
  HistoryMessage,
  ProactiveTrace,
  KnowledgeDetail,
  KnowledgeDocument,
  KnowledgeHit,
  KnowledgeLibrary,
  KnowledgeListing,
  LogFeed,
  MemeListing,
  MemeRecord,
  MemoryDetail,
  MemoryGraph,
  MemoryProfile,
  MemoryRecord,
  MemoryStatus,
  ModelConfig,
  ModelTestResult,
  McpServerStatus,
  PluginInfo,
  PricePreset,
  ProviderConfig,
  RecordKind,
  RecordMap,
  RoutineDraft,
  RoutineRecord,
  Settings,
  SkillDetail,
  SkillInfo,
  Statistics,
  SubscriptionStatus,
  ExchangeRate,
  ToolCatalog,
  Paginated,
  CommitPreview,
  ReleaseListing,
  UpdateInspect,
  UpdateStatus,
  WebChat,
  OneBotGroup,
  QQOfficialChat,
  ChatAttachment,
  QueuedChatMessage,
  ChatContextUsage,
  SessionComposerInfo,
  ChatWorkspaceInfo,
} from "./types";
import i18n, { currentLocale } from "../i18n";

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export interface PlanStep {
  id: string;
  title: string;
  active_form: string;
  status: "pending" | "in_progress" | "completed" | "blocked" | "skipped";
}

export interface LogFilter {
  limit: number;
  level: string;
  source: string;
  query: string;
}

export type HttpMethod = "GET" | "POST" | "PUT" | "DELETE";

export interface WatchSchedule {
  interval?: number | null;
  cron?: string;
  timezone?: string;
}

export interface WatchSemantic {
  condition: string;
  min_confidence: number;
}

type WatchResult =
  | "baseline"
  | "unchanged"
  | "checked"
  | "triggered"
  | "pending_semantic"
  | "semantic_rejected"
  | "cooldown"
  | "probe_error"
  | "rule_error"
  | "semantic_error";

export interface WatchCredentials {
  names: string[];
  grants: {
    watch_id: string;
    secret_id: string;
    hosts: string[];
    scope: string;
    user_id: string;
    last_used: string | null;
  }[];
}

export interface WatchRecord {
  id: string;
  title: string;
  scope: string;
  actor?: string;
  instructions?: string;
  probe: { type: string; params: Record<string, unknown> };
  script?: string;
  semantic?: WatchSemantic | null;
  schedule?: WatchSchedule | null;
  min_interval?: number;
  fire_on_initial?: boolean;
  repeat?: "once" | "every";
  cooldown?: number;
  expires_at?: string | null;
  max_fires?: number | null;
  notify?: "always" | "judge";
  urgency?: "normal" | "high" | "critical";
  status: "active" | "paused" | "error" | "expired" | "fired" | "cancelled";
  definition_version?: number;
  baseline_at?: string | null;
  last_checked_at?: string | null;
  last_ok_at: string | null;
  last_fired_at: string | null;
  next_check?: number | null;
  needs_baseline?: boolean;
  last_result?: WatchResult | null;
  pending_semantic?: number;
  probe_errors?: number;
  last_probe_error?: string;
  last_probe_ok_at?: string | null;
  timeline?: {
    at: string;
    sampled_at?: string;
    result: WatchResult;
    sample: string;
    reason: string;
  }[];
  last_error: string;
  errors?: number;
  fires: number;
  workspace?: string;
  memory_profile?: string;
}

export interface ApiClient {
  sttStatus(): Promise<VoiceStatus>;
  sttSocket(): WebSocket;
  testStt(provider: SttProvider): Promise<VoiceResult>;
  testTts(
    provider: TtsProvider,
    text: string,
    signal: AbortSignal,
  ): Promise<Blob>;
  watches(): Promise<WatchRecord[]>;
  watchCredentials(): Promise<WatchCredentials>;
  setSecret(name: string, value: string): Promise<void>;
  grantWatchSecret(id: string, name: string, hosts: string[]): Promise<void>;
  watchAction(id: string, action: string): Promise<{ webhook_url?: string }>;
  health(): Promise<Health>;
  sessionLocales(): Promise<SessionLocale[]>;
  clearSessionLocale(session: string): Promise<unknown>;
  restart(): Promise<{ status: string; instance_id: string }>;
  updateStatus(): Promise<UpdateStatus>;
  updateReleases(
    page: number,
    size: number,
    prerelease: boolean,
    refresh?: boolean,
  ): Promise<ReleaseListing>;
  updatePreview(refresh?: boolean): Promise<{ commit: CommitPreview | null }>;
  inspectUpdate(
    kind: "release" | "commit",
    ref: string,
  ): Promise<UpdateInspect>;
  applyUpdate(kind: "release" | "commit", ref: string): Promise<UpdateStatus>;
  config(): Promise<Settings>;
  shells(): Promise<
    {
      name: string;
      path: string;
      prefix_args: string[];
      command_arg: string;
    }[]
  >;
  configDefaults(): Promise<{ default_work_prompt: string }>;
  configSnapshot(): Promise<ConfigSnapshot>;
  tools(session?: string): Promise<ToolCatalog>;
  grants(): Promise<GrantsResponse>;
  revokeGrant(
    key: string,
    session?: string,
  ): Promise<{ ok: boolean; message: string }>;
  saveConfig(settings: Settings, revision?: string): Promise<ConfigSaveResult>;
  exportConfig(): Promise<Blob>;
  importConfig(file: File, revision?: string): Promise<ConfigSaveResult>;
  startFeishuQr(
    domain: FeishuQrRegistration["domain"],
  ): Promise<FeishuQrRegistration>;
  feishuQrStatus(id: string): Promise<FeishuQrRegistration>;
  cancelFeishuQr(id: string): Promise<void>;
  applyFeishuQr(
    id: string,
    adapter: FeishuQrAdapter,
  ): Promise<{ adapter_id: string }>;
  diagnostics(): Promise<DiagnosticsResult>;
  records<K extends RecordKind>(kind: K): Promise<RecordMap[K][]>;
  recordsPage<K extends RecordKind>(
    kind: K,
    page: number,
    pageSize: number,
    approvalFilter?: "pending" | "history",
    filters?: { mode: string; status: string },
  ): Promise<Paginated<RecordMap[K]>>;
  stats(hours: number, session?: string): Promise<Statistics>;
  statsSessions(): Promise<string[]>;
  exchangeRate(): Promise<ExchangeRate>;
  commands(session: string): Promise<CommandInfo[]>;
  helpMenuSections(): Promise<HelpMenuSection[]>;
  helpMenuImage(id: string): Promise<Blob>;
  chatMedia(id: string): Promise<Blob>;
  history(session: string): Promise<HistoryMessage[]>;
  editMessage(
    session: string,
    seq: number,
    text: string,
  ): Promise<{ status: string }>;
  selectVersion(session: string, seq: number, target: number): Promise<unknown>;
  proactiveTrace(session: string, seq: number): Promise<ProactiveTrace[]>;
  taskPlan(session: string): Promise<PlanStep[]>;
  directUsers(): Promise<DirectUser[]>;
  roleCapabilities(role: GrantRole): Promise<{ tools: UserCapability[] }>;
  userCapabilities(
    id: string,
    session?: string,
    actor?: string,
    runner?: string,
  ): Promise<UserCapabilities>;
  accessDirectory(draft?: AccessDraft): Promise<AccessDirectory>;
  removeAccessPolicy(session: string): Promise<unknown>;
  updateDirectUser(
    id: string,
    patch: Partial<UserPreferences & { tier: DirectUserTier }>,
  ): Promise<unknown>;
  groupPointers(session: string): Promise<UserPointer[]>;
  userLinkCode(id: string): Promise<{ code: string; expires_at: number }>;
  mergeUsers(target: string, source: string): Promise<unknown>;
  unlinkPointer(pointer: UserPointer): Promise<unknown>;
  webChats(): Promise<WebChat[]>;
  onebotGroups(): Promise<OneBotGroup[]>;
  qqOfficialChats(adapter: string): Promise<QQOfficialChat[]>;
  chatWorkspace(session: string): Promise<ChatWorkspaceInfo>;
  webWorkspaces(session: string): Promise<string[]>;
  setChatWorkspace(
    session: string,
    path: string,
    create?: boolean,
  ): Promise<
    ChatWorkspaceInfo | { missing: true; path: string; suggestions: string[] }
  >;
  uploadChatAttachment(session: string, file: File): Promise<ChatAttachment>;
  chatAttachmentThumbnail(session: string, id: string): Promise<Blob>;
  chatQueue(session: string): Promise<QueuedChatMessage[]>;
  cancelQueuedMessage(session: string, id: string): Promise<unknown>;
  predictInput(
    session: string,
    seq: number,
    workspace: string,
  ): Promise<string | null>;
  chatContext(session: string): Promise<ChatContextUsage | null>;
  sessionComposer(session: string): Promise<SessionComposerInfo>;
  updateWebChat(
    session: string,
    patch: Partial<Pick<WebChat, "title" | "pinned">>,
  ): Promise<unknown>;
  deleteWebChat(session: string): Promise<unknown>;
  logs(filter: LogFilter): Promise<LogFeed>;
  logLevel(): Promise<{ level: string }>;
  setLogLevel(level: string): Promise<{ level: string }>;
  sendMessage(
    text: string,
    session: string,
    clientId?: string,
    attachments?: string[],
    streamReply?: boolean,
    enqueueOnly?: boolean,
  ): Promise<{ status: string }>;
  resolveApproval(
    id: string,
    allow: boolean,
    grant?: ApprovalGrantMode,
  ): Promise<unknown>;
  memoryProfiles(): Promise<MemoryProfile[]>;
  memoryGraph(profile: string): Promise<MemoryGraph>;
  memories(
    kind?: string,
    query?: string,
    profile?: string,
  ): Promise<MemoryRecord[]>;
  memoriesPage(
    kind: string,
    query: string,
    page: number,
    pageSize: number,
    profile?: string,
  ): Promise<Paginated<MemoryRecord>>;
  memory(id: string, profile?: string): Promise<MemoryDetail>;
  memoryStatus(profile?: string): Promise<MemoryStatus>;
  memes(
    category: string,
    query: string,
    page: number,
    pageSize: number,
  ): Promise<MemeListing>;
  memeImage(id: string): Promise<Blob>;
  uploadMeme(
    file: File,
    category: string,
    description: string,
  ): Promise<MemeRecord>;
  updateMeme(
    id: string,
    patch: { category?: string; description?: string },
  ): Promise<MemeRecord>;
  describeMeme(id: string): Promise<MemeRecord>;
  deleteMeme(id: string): Promise<unknown>;
  knowledgeLibraries(): Promise<KnowledgeLibrary[]>;
  knowledge(
    query: string,
    page: number,
    pageSize: number,
    library?: string,
  ): Promise<KnowledgeListing>;
  knowledgeDocument(
    id: string,
    start: number,
    count: number,
    library?: string,
  ): Promise<KnowledgeDetail>;
  knowledgeFile(id: string, library?: string): Promise<Blob>;
  knowledgeSearch(query: string, library?: string): Promise<KnowledgeHit[]>;
  uploadKnowledge(file: File, library?: string): Promise<KnowledgeDocument>;
  deleteKnowledge(id: string, library?: string): Promise<unknown>;
  routines(): Promise<RoutineRecord[]>;
  createRoutine(draft: RoutineDraft): Promise<RoutineRecord>;
  setRoutineStatus(id: string, status: string): Promise<RoutineRecord>;
  agentInstances(): Promise<AgentInstance[]>;
  startAgent(
    instance: string,
    prompt: string,
    workspace: string,
  ): Promise<SubagentRunRecord>;
  sendAgent(id: string, message: string): Promise<SubagentRunRecord>;
  agentMessages(
    id: string,
    fromRound?: number,
  ): Promise<{ run: SubagentRunRecord; rounds: AgentRound[] }>;
  cancelSubagent(id: string): Promise<unknown>;
  detectSubagent(id: string): Promise<unknown>;
  plugins(): Promise<PluginInfo[]>;
  reloadPlugins(): Promise<PluginInfo[]>;
  reloadPlugin(id: string): Promise<PluginInfo[]>;
  installPluginZip(id: string, file: File): Promise<PluginInfo[]>;
  installPluginGithub(id: string, url: string): Promise<PluginInfo[]>;
  removePlugin(id: string): Promise<PluginInfo[]>;
  skills(): Promise<SkillInfo[]>;
  skill(name: string): Promise<SkillDetail>;
  installSkill(file: File, replace: boolean): Promise<SkillInfo[]>;
  removeSkill(name: string): Promise<SkillInfo[]>;
  mcpServers(): Promise<McpServerStatus[]>;
  reconnectMcp(id: string): Promise<McpServerStatus[]>;
  discoverModels(provider: ProviderConfig): Promise<DiscoveredModel[]>;
  providerPricing(
    provider: ProviderConfig,
  ): Promise<Record<string, PricePreset>>;
  subscriptionStatus(id: string): Promise<SubscriptionStatus>;
  startSubscription(
    id: string,
  ): Promise<{ script: string; expires_in: number }>;
  finishSubscription(id: string, callback: string): Promise<unknown>;
  disconnectSubscription(id: string): Promise<{ revoked: boolean }>;
  testModel(
    provider: ProviderConfig,
    model: ModelConfig,
  ): Promise<ModelTestResult>;
}

function messageFor(status: number, detail: unknown): string {
  if (typeof detail === "string" && detail.trim()) return detail;
  if (status === 401) return i18n.t("common:errors.unauthorized");
  return i18n.t("common:errors.requestFailed", { status });
}

/** Lets the backend answer in the interface language (errors, labels). */
function localeHeader(): Record<string, string> {
  return { "X-ShiritaiBot-Locale": currentLocale() };
}

import type {
  SttProvider,
  TtsProvider,
  VoiceResult,
  VoiceStatus,
} from "./voice";

export function createClient(getToken: () => string): ApiClient {
  async function requestSnapshot<T>(
    path: string,
    method: HttpMethod = "GET",
    body?: unknown,
    revision?: string,
  ): Promise<{ data: T; revision?: string; headers: Headers }> {
    const headers: Record<string, string> = {
      Authorization: "Bearer " + getToken(),
      ...localeHeader(),
    };
    if (revision !== undefined) {
      headers["X-Config-Revision"] = revision;
      // Preserve conditional saves when talking to an older backend.
      headers["If-Match"] = revision;
    }
    const binary = body instanceof Blob;
    if (body !== undefined)
      headers["Content-Type"] = binary
        ? body.type || "application/octet-stream"
        : "application/json";
    let response: Response;
    try {
      response = await fetch("/api" + path, {
        method,
        headers,
        body:
          body === undefined ? undefined : binary ? body : JSON.stringify(body),
      });
    } catch {
      throw new ApiError(i18n.t("common:errors.offline"), 0);
    }
    if (response.ok) {
      return {
        headers: response.headers,
        data: (response.status === 204
          ? undefined
          : await response.json()) as T,
        revision:
          response.headers?.get("X-Config-Revision") ??
          response.headers?.get("ETag") ??
          undefined,
      };
    }
    const payload = (await response.json().catch(() => null)) as {
      detail?: unknown;
    } | null;
    throw new ApiError(
      messageFor(response.status, payload?.detail),
      response.status,
    );
  }

  async function request<T>(
    path: string,
    method?: HttpMethod,
    body?: unknown,
    revision?: string,
  ): Promise<T> {
    return (await requestSnapshot<T>(path, method, body, revision)).data;
  }

  async function requestBlob(
    path: string,
    body?: object,
    signal?: AbortSignal,
  ): Promise<Blob> {
    let response: Response;
    try {
      response = await fetch("/api" + path, {
        headers: {
          Authorization: "Bearer " + getToken(),
          ...localeHeader(),
          ...(body ? { "Content-Type": "application/json" } : {}),
        },
        method: body ? "POST" : "GET",
        body: body ? JSON.stringify(body) : undefined,
        signal,
      });
    } catch {
      throw new ApiError(i18n.t("common:errors.offline"), 0);
    }
    if (!response.ok) {
      const payload = (await response.json().catch(() => null)) as {
        detail?: unknown;
      } | null;
      throw new ApiError(
        messageFor(response.status, payload?.detail),
        response.status,
      );
    }
    return response.blob();
  }

  return {
    testTts: (provider, text, signal) =>
      requestBlob("/tts/test", { provider, text }, signal),
    sttStatus: () => request<VoiceStatus>("/stt/status"),
    testStt: (provider) => request<VoiceResult>("/stt/test", "POST", provider),
    sttSocket: () => {
      const scheme = location.protocol === "https:" ? "wss" : "ws";
      const socket = new WebSocket(
        `${scheme}://${location.host}/api/stt/stream`,
      );
      socket.addEventListener("open", () => socket.send(getToken()), {
        once: true,
      });
      return socket;
    },
    watches: () => request<WatchRecord[]>("/watch"),
    watchCredentials: () => request<WatchCredentials>("/watch/credentials"),
    setSecret: (name, value) =>
      request<void>(`/secrets/${encodeURIComponent(name)}`, "PUT", { value }),
    grantWatchSecret: (id, name, hosts) =>
      request<void>(
        `/watch/${encodeURIComponent(id)}/secrets/${encodeURIComponent(name)}`,
        "PUT",
        { hosts },
      ),
    watchAction: (id, action) =>
      request<{ webhook_url?: string }>(
        `/watch/${encodeURIComponent(id)}/${action}`,
        "POST",
      ),
    health: () => request<Health>("/health"),
    restart: () => request("/restart", "POST"),
    updateStatus: () => request<UpdateStatus>("/update/status"),
    updateReleases: (page, size, prerelease, refresh = false) =>
      request<ReleaseListing>(
        "/update/releases?" +
          new URLSearchParams({
            page: String(page),
            size: String(size),
            prerelease: String(prerelease),
            refresh: String(refresh),
          }),
      ),
    updatePreview: (refresh = false) =>
      request<{ commit: CommitPreview | null }>(
        "/update/preview?refresh=" + String(refresh),
      ),
    inspectUpdate: (kind, ref) =>
      request<UpdateInspect>("/update/inspect", "POST", { kind, ref }),
    applyUpdate: (kind, ref) =>
      request<UpdateStatus>("/update/apply", "POST", { kind, ref }),
    config: () => request<Settings>("/config"),
    shells: () =>
      request<
        {
          name: string;
          path: string;
          prefix_args: string[];
          command_arg: string;
        }[]
      >("/config/shells"),
    configDefaults: () =>
      request<{ default_work_prompt: string }>("/config/defaults"),
    sessionLocales: () => request<SessionLocale[]>("/session-locales"),
    clearSessionLocale: (session) =>
      request("/session-locales?" + new URLSearchParams({ session }), "DELETE"),
    configSnapshot: async () => {
      const { data, revision, headers } =
        await requestSnapshot<Settings>("/config");
      return {
        settings: data,
        revision,
        forceOnboarding: headers?.get("X-Force-Onboarding") === "true",
      };
    },
    tools: async (session = "web:owner") => {
      const { data, revision } = await requestSnapshot<ToolCatalog>(
        "/tools?session=" + encodeURIComponent(session),
      );
      return { ...data, revision };
    },
    grants: () => request<GrantsResponse>("/grants"),
    revokeGrant: (key, session = "") =>
      request<{ ok: boolean; message: string }>("/grants/revoke", "POST", {
        key,
        session,
      }),
    saveConfig: (settings, revision) =>
      request<ConfigSaveResult>("/config", "PUT", settings, revision),
    exportConfig: () => requestBlob("/config/export"),
    importConfig: (file, revision) =>
      request<ConfigSaveResult>("/config/import", "POST", file, revision),
    startFeishuQr: (domain) =>
      request("/adapters/feishu/qr", "POST", { domain }),
    feishuQrStatus: (id) =>
      request("/adapters/feishu/qr/" + encodeURIComponent(id)),
    cancelFeishuQr: (id) =>
      request("/adapters/feishu/qr/" + encodeURIComponent(id), "DELETE"),
    applyFeishuQr: (id, adapter) =>
      request(
        "/adapters/feishu/qr/" + encodeURIComponent(id) + "/apply",
        "POST",
        adapter,
      ),
    diagnostics: () => request<DiagnosticsResult>("/diagnostics"),
    records: <K extends RecordKind>(kind: K) =>
      request<RecordMap[K][]>("/records/" + kind),
    recordsPage: <K extends RecordKind>(
      kind: K,
      page: number,
      pageSize: number,
      approvalFilter = "",
      filters = {},
    ) =>
      request<Paginated<RecordMap[K]>>(
        "/records/" +
          kind +
          "?" +
          new URLSearchParams({
            page: String(page),
            page_size: String(pageSize),
            approval_filter: approvalFilter,
            ...filters,
          }),
      ),
    stats: (hours, session) => {
      const params = new URLSearchParams({ hours: String(hours) });
      if (session !== undefined) params.set("session", session);
      return request<Statistics>("/stats?" + params);
    },
    statsSessions: () => request<string[]>("/stats/sessions"),
    exchangeRate: () => request<ExchangeRate>("/exchange-rate"),
    commands: (session) =>
      request<CommandInfo[]>("/commands?" + new URLSearchParams({ session })),
    helpMenuSections: () => request<HelpMenuSection[]>("/help-menu/sections"),
    helpMenuImage: (id) =>
      requestBlob("/help-images/" + encodeURIComponent(id)),
    chatMedia: (id) => requestBlob("/chat-media/" + encodeURIComponent(id)),
    directUsers: () => request<DirectUser[]>("/users"),
    roleCapabilities: (role) =>
      request<{ tools: UserCapability[] }>("/roles/" + role + "/capabilities"),
    userCapabilities: (id, session = "", actor = "", runner = "") =>
      request<UserCapabilities>(
        "/users/" +
          encodeURIComponent(id) +
          "/capabilities" +
          (session
            ? "?" + new URLSearchParams({ session, actor, runner })
            : ""),
      ),
    accessDirectory: (draft) =>
      draft
        ? request<AccessDirectory>("/access/preview", "POST", draft)
        : request<AccessDirectory>("/access"),
    removeAccessPolicy: (session) =>
      request("/access/policy?" + new URLSearchParams({ session }), "DELETE"),
    updateDirectUser: (id, patch) =>
      request("/users/" + encodeURIComponent(id), "PUT", patch),
    groupPointers: (session) =>
      request<UserPointer[]>(
        "/identity/group?" + new URLSearchParams({ session }),
      ),
    userLinkCode: (id) =>
      request<{ code: string; expires_at: number }>(
        "/users/" + encodeURIComponent(id) + "/link-code",
        "POST",
      ),
    mergeUsers: (target, source_uid) =>
      request("/users/" + encodeURIComponent(target) + "/merge", "POST", {
        source_uid,
      }),
    unlinkPointer: ({ user_id, binding, scope, actor_id }) =>
      request("/users/" + encodeURIComponent(user_id) + "/unlink", "POST", {
        binding,
        scope,
        actor_id,
      }),
    webChats: () => request<WebChat[]>("/web-chats"),
    onebotGroups: () => request<OneBotGroup[]>("/onebot/groups"),
    qqOfficialChats: (adapter) =>
      request<QQOfficialChat[]>(
        `/adapters/qq-official/${encodeURIComponent(adapter)}/chats`,
      ),
    chatWorkspace: (id) =>
      request("/web-chats/" + encodeURIComponent(id) + "/workspace"),
    webWorkspaces: (session) =>
      request("/web-workspaces?session=" + encodeURIComponent(session)),
    setChatWorkspace: (id, path, create = false) =>
      request("/web-chats/" + encodeURIComponent(id) + "/workspace", "PUT", {
        path,
        create,
      }),
    uploadChatAttachment: (id, file) =>
      request(
        "/web-chats/" +
          encodeURIComponent(id) +
          "/attachments?" +
          new URLSearchParams({ name: file.name }),
        "POST",
        file,
      ),
    chatAttachmentThumbnail: (session, id) =>
      requestBlob(
        `/web-chats/${encodeURIComponent(session)}/attachments/${encodeURIComponent(id)}/thumbnail`,
      ),
    predictInput: (id, seq, workspace) =>
      request("/web-chats/" + encodeURIComponent(id) + "/prediction", "POST", {
        seq,
        workspace,
      }),
    chatContext: (id) =>
      request("/session-context?" + new URLSearchParams({ session: id })),
    sessionComposer: (id) =>
      request("/session-composer?" + new URLSearchParams({ session: id })),
    chatQueue: (id) =>
      request("/web-chats/" + encodeURIComponent(id) + "/queue"),
    cancelQueuedMessage: (id, clientId) =>
      request(
        "/web-chats/" +
          encodeURIComponent(id) +
          "/queue/" +
          encodeURIComponent(clientId),
        "DELETE",
      ),
    updateWebChat: (id, patch) =>
      request("/web-chats/" + encodeURIComponent(id), "PUT", patch),
    deleteWebChat: (id) =>
      request("/web-chats/" + encodeURIComponent(id), "DELETE"),
    history: (session) =>
      request<HistoryMessage[]>(
        "/history?timeline=true&session=" + encodeURIComponent(session),
      ),
    editMessage: (session, seq, text) =>
      request(
        `/web-chats/${encodeURIComponent(session)}/messages/${seq}/edit`,
        "POST",
        { text },
      ),
    selectVersion: (session, seq, target) =>
      request(
        `/web-chats/${encodeURIComponent(session)}/messages/${seq}/branch`,
        "POST",
        { target },
      ),
    proactiveTrace: (session, seq) =>
      request<ProactiveTrace[]>(
        "/history/proactive?" +
          new URLSearchParams({ session, seq: String(seq) }),
      ),
    taskPlan: (session) =>
      request<PlanStep[]>("/task-plan?session=" + encodeURIComponent(session)),
    logs: ({ limit, level, source, query }) =>
      request<LogFeed>(
        "/logs?" +
          new URLSearchParams({
            limit: String(limit),
            level,
            source,
            q: query,
          }).toString(),
      ),
    logLevel: () => request<{ level: string }>("/logs/level"),
    setLogLevel: (level) =>
      request<{ level: string }>("/logs/level", "PUT", { level }),
    sendMessage: (
      text,
      session,
      clientId,
      attachments,
      streamReply,
      enqueueOnly,
    ) =>
      request("/messages", "POST", {
        text,
        session,
        client_id: clientId,
        stream_reply: streamReply,
        attachments,
        ...(enqueueOnly && { enqueue_only: true }),
      }),
    resolveApproval: (id, allow, grant) =>
      request("/approvals/" + encodeURIComponent(id), "POST", {
        allow,
        ...(grant && grant !== "once" ? { grant } : {}),
      }),
    memoryProfiles: () => request<MemoryProfile[]>("/memory/profiles"),
    memoryGraph: (profile) =>
      request<MemoryGraph>("/memory/graph?" + new URLSearchParams({ profile })),
    memories: (kind = "", query = "", profile = "default") =>
      request<MemoryRecord[]>(
        "/memory?" +
          new URLSearchParams({ kind, q: query, profile }).toString(),
      ),
    memoriesPage: (kind, query, page, pageSize, profile = "default") =>
      request<Paginated<MemoryRecord>>(
        "/memory?" +
          new URLSearchParams({
            kind,
            profile,
            q: query,
            page: String(page),
            page_size: String(pageSize),
          }),
      ),
    memory: (id, profile = "default") =>
      request<MemoryDetail>(
        "/memory/" +
          encodeURIComponent(id) +
          "?" +
          new URLSearchParams({ profile }),
      ),
    memoryStatus: (profile = "default") =>
      request<MemoryStatus>(
        "/memory/status?" + new URLSearchParams({ profile }),
      ),
    memes: (category, query, page, pageSize) =>
      request<MemeListing>(
        "/memes?" +
          new URLSearchParams({
            category,
            q: query,
            page: String(page),
            page_size: String(pageSize),
          }),
      ),
    memeImage: (id) =>
      requestBlob("/memes/" + encodeURIComponent(id) + "/image"),
    uploadMeme: (file, category, description) =>
      request<MemeRecord>(
        "/memes?" + new URLSearchParams({ category, description }),
        "POST",
        file,
      ),
    updateMeme: (id, patch) =>
      request<MemeRecord>("/memes/" + encodeURIComponent(id), "PUT", patch),
    describeMeme: (id) =>
      request<MemeRecord>(
        "/memes/" + encodeURIComponent(id) + "/describe",
        "POST",
      ),
    deleteMeme: (id) => request("/memes/" + encodeURIComponent(id), "DELETE"),
    knowledgeLibraries: () =>
      request<KnowledgeLibrary[]>("/knowledge/libraries"),
    knowledge: (query, page, pageSize, library = "default") =>
      request<KnowledgeListing>(
        "/knowledge?" +
          new URLSearchParams({
            q: query,
            library,
            page: String(page),
            page_size: String(pageSize),
          }),
      ),
    knowledgeDocument: (id, start, count, library = "default") =>
      request<KnowledgeDetail>(
        "/knowledge/" +
          encodeURIComponent(id) +
          "?" +
          new URLSearchParams({
            start: String(start),
            count: String(count),
            library,
          }),
      ),
    knowledgeFile: async (id, library = "default") => {
      let response: Response;
      try {
        response = await fetch(
          "/api/knowledge/" +
            encodeURIComponent(id) +
            "/file?" +
            new URLSearchParams({ library }),
          {
            headers: {
              Authorization: "Bearer " + getToken(),
              ...localeHeader(),
            },
          },
        );
      } catch {
        throw new ApiError(i18n.t("common:errors.offline"), 0);
      }
      if (!response.ok)
        throw new ApiError(messageFor(response.status, null), response.status);
      return response.blob();
    },
    knowledgeSearch: (query, library = "default") =>
      request<KnowledgeHit[]>(
        "/knowledge/search?" + new URLSearchParams({ q: query, library }),
      ),
    uploadKnowledge: (file, library = "default") =>
      request<KnowledgeDocument>(
        "/knowledge?" + new URLSearchParams({ filename: file.name, library }),
        "POST",
        file,
      ),
    deleteKnowledge: (id, library = "default") =>
      request(
        "/knowledge/" +
          encodeURIComponent(id) +
          "?" +
          new URLSearchParams({ library }),
        "DELETE",
      ),
    routines: () => request<RoutineRecord[]>("/routines"),
    createRoutine: (draft) =>
      request<RoutineRecord>("/routines", "POST", draft),
    setRoutineStatus: (id, status) =>
      request<RoutineRecord>(
        "/routines/" + encodeURIComponent(id) + "/" + status,
        "POST",
      ),
    agentInstances: () => request<AgentInstance[]>("/subagents/instances"),
    startAgent: (instance, prompt, workspace) =>
      request<SubagentRunRecord>("/subagents/runs", "POST", {
        instance,
        prompt,
        workspace,
      }),
    sendAgent: (id, message) =>
      request<SubagentRunRecord>(
        "/subagents/" + encodeURIComponent(id) + "/send",
        "POST",
        { message },
      ),
    agentMessages: (id, fromRound = 0) =>
      request<{ run: SubagentRunRecord; rounds: AgentRound[] }>(
        "/subagents/" +
          encodeURIComponent(id) +
          "/messages?from_round=" +
          fromRound,
      ),
    cancelSubagent: (id) =>
      request("/subagents/" + encodeURIComponent(id) + "/cancel", "POST"),
    detectSubagent: (id) =>
      request("/subagents/" + encodeURIComponent(id) + "/detect", "POST"),
    plugins: () => request<PluginInfo[]>("/plugins"),
    reloadPlugins: () => request<PluginInfo[]>("/plugins/reload", "POST"),
    reloadPlugin: (id) =>
      request<PluginInfo[]>(
        "/plugins/" + encodeURIComponent(id) + "/reload",
        "POST",
      ),
    installPluginZip: (id, file) =>
      request<PluginInfo[]>(
        "/plugins/install/zip/" + encodeURIComponent(id),
        "POST",
        file,
      ),
    installPluginGithub: (id, url) =>
      request<PluginInfo[]>("/plugins/install/github", "POST", { id, url }),
    removePlugin: (id) =>
      request<PluginInfo[]>("/plugins/" + encodeURIComponent(id), "DELETE"),
    skills: () => request<SkillInfo[]>("/skills"),
    skill: (name) =>
      request<SkillDetail>("/skills/" + encodeURIComponent(name)),
    installSkill: (file, replace) =>
      request<SkillInfo[]>(
        "/skills/install?replace=" + String(replace),
        "POST",
        file,
      ),
    removeSkill: (name) =>
      request<SkillInfo[]>("/skills/" + encodeURIComponent(name), "DELETE"),
    mcpServers: () => request<McpServerStatus[]>("/mcp"),
    reconnectMcp: (id) =>
      request<McpServerStatus[]>(
        "/mcp/" + encodeURIComponent(id) + "/reconnect",
        "POST",
      ),
    discoverModels: (provider) =>
      request<DiscoveredModel[]>("/providers/discover", "POST", provider),
    providerPricing: ({ id, preset, base_url, protocol }) =>
      request<Record<string, PricePreset>>("/providers/pricing", "POST", {
        id,
        preset,
        base_url,
        protocol,
      }),
    subscriptionStatus: (id) =>
      request<SubscriptionStatus>(
        "/providers/subscriptions/" + encodeURIComponent(id),
      ),
    startSubscription: (id) =>
      request<{ script: string; expires_in: number }>(
        "/providers/subscriptions/" + encodeURIComponent(id) + "/start",
        "POST",
      ),
    finishSubscription: (id, callback) =>
      request(
        "/providers/subscriptions/" + encodeURIComponent(id) + "/finish",
        "POST",
        { callback },
      ),
    disconnectSubscription: (id) =>
      request<{ revoked: boolean }>(
        "/providers/subscriptions/" + encodeURIComponent(id),
        "DELETE",
      ),
    testModel: (provider, model) =>
      request<ModelTestResult>("/models/test", "POST", { provider, model }),
  };
}
