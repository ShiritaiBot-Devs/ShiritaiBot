import type {
  DiscoveredModel,
  ModelConfig,
  ModelPricing,
  ProviderConfig,
  Protocol,
  Settings,
} from "../api/types";
import { uniqueId } from "./utils";
export type Category = "text" | "decision" | "embedding";

export const ROUTES: { key: string; label: string; help: string }[] = [
  {
    key: "chat",
    label: "models:routes.chat.label",
    help: "models:routes.chat.help",
  },
  {
    key: "agent",
    label: "models:routes.agent.label",
    help: "models:routes.agent.help",
  },
  {
    key: "agent_chat",
    label: "models:routes.agent_chat.label",
    help: "models:routes.agent_chat.help",
  },
  {
    key: "router",
    label: "models:routes.router.label",
    help: "models:routes.router.help",
  },
  {
    key: "light",
    label: "models:routes.light.label",
    help: "models:routes.light.help",
  },
  {
    key: "memory",
    label: "models:routes.memory.label",
    help: "models:routes.memory.help",
  },
  {
    key: "approval",
    label: "models:routes.approval.label",
    help: "models:routes.approval.help",
  },
  {
    key: "vision",
    label: "models:routes.vision.label",
    help: "models:routes.vision.help",
  },
  {
    key: "meme",
    label: "models:routes.meme.label",
    help: "models:routes.meme.help",
  },
  {
    key: "embedding",
    label: "models:routes.embedding.label",
    help: "models:routes.embedding.help",
  },
];

// Decision models (systemone) classify only, so they fit just these routes.
const DECISION_ROUTES = ["router", "light", "memory", "approval", "meme"];
export const GLOBAL_ONLY_ROUTES = ["embedding", "meme"];
const EMBEDDING_PROTOCOLS: Protocol[] = [
  "chat_completions",
  "responses",
  "gemini",
];
const TEXT_PROTOCOLS: Protocol[] = [
  "chat_completions",
  "responses",
  "openai_subscription",
  "anthropic",
  "gemini",
];
export const CATEGORIES: {
  key: Category;
  label: string;
  routes: string[];
  protocols: Protocol[];
}[] = [
  {
    key: "text",
    label: "models:categories.text",
    routes: [
      "chat",
      "agent",
      "agent_chat",
      "router",
      "light",
      "memory",
      "approval",
      "vision",
      "meme",
    ],
    protocols: TEXT_PROTOCOLS,
  },
  {
    key: "decision",
    label: "models:categories.decision",
    routes: DECISION_ROUTES,
    protocols: ["systemone"],
  },
  {
    key: "embedding",
    label: "Embedding",
    routes: ["embedding"],
    protocols: EMBEDDING_PROTOCOLS,
  },
];
export const INTRO: Record<Category, string> = {
  text: "models:intro.text",
  decision: "models:intro.decision",
  embedding: "models:intro.embedding",
};

export function modelFits(model: ModelConfig, category: Category) {
  return (model.kind === "embedding") === (category === "embedding");
}

export function routeAccepts(
  config: Settings,
  key: string,
  model: ModelConfig,
) {
  if (model.kind === "embedding") return key === "embedding";
  if (key === "embedding") return false;
  const protocol = config.providers.find(
    (item) => item.id === model.provider,
  )?.protocol;
  if (protocol === "systemone") return DECISION_ROUTES.includes(key);
  if (
    (key === "vision" || key === "meme") &&
    !model.modalities.includes("image")
  )
    return false;
  return true;
}
export function mapRouteModels(
  config: Settings,
  mapModels: (models: string[]) => string[],
) {
  const sessionRoutes = config.session_routes ?? {};
  const mapRoutes = (routes: Record<string, string[]>) =>
    Object.entries(routes).map(
      ([route, models]) => [route, mapModels(models)] as const,
    );
  const sessions: typeof sessionRoutes = {};
  for (const [id, routes] of Object.entries(sessionRoutes)) {
    const kept = mapRoutes(routes).filter(([, models]) => models.length);
    if (kept.length) sessions[id] = Object.fromEntries(kept);
  }
  return {
    routes: Object.fromEntries(mapRoutes(config.routes)),
    session_routes: sessions,
  };
}

export const emptyPricing: ModelPricing = {
  currency: "USD",
  price_input: 0,
  price_cached: 0,
  price_output: 0,
  price_offpeak: null,
  price_auto: undefined,
};

export function newModel(
  config: Settings,
  provider: ProviderConfig,
  category: Category,
  row?: DiscoveredModel,
) {
  const id = uniqueId(row?.id || "model-new", config.models);
  const model: ModelConfig = {
    id,
    provider: provider.id,
    model: row?.id || "",
    enabled: true,
    max_output: Math.min(512000, Math.max(64, row?.max_output || 16384)),
    reasoning_effort: "",
    max_context: 0,
    cache_ttl: provider.protocol === "anthropic" ? "1h" : "",
    modalities: category === "text" ? ["text", "image"] : ["text"],
    extra_body: {},
    kind: category === "embedding" ? "embedding" : "text",
    dims: 0,
    ...emptyPricing,
    price_auto: row?.pricing ? false : undefined,
    ...(row?.pricing ?? {}),
  };
  const routes = { ...config.routes };
  const defaults = {
    text: ["agent", "chat", "light"],
    decision: ["light"],
    embedding: ["embedding"],
  }[category];
  for (const key of defaults) {
    if (!routes[key]?.length) routes[key] = [id];
  }
  return { model, routes };
}
