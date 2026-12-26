import type { Settings } from "../api/types";

const owners: Partial<Record<keyof Settings, string>> = {
  providers: "models",
  models: "models",
  pricing_updates: "models",
  routes: "models",
  session_routes: "models",
  vision: "models",
  web_input_prediction: "models",
  agent_split: "models",
  agent_chat_handoff: "models",
  adapters: "channels",
  access: "users",
  collaboration: "collaboration",
  tiers: "users",
  role_grants: "users",
  dm_access: "users",
  public_personas: "users",
  limits: "limits",
  watch: "limits",
  subagents: "agents",
  plugins: "plugins",
  skills: "tooling",
  mcp_servers: "tooling",
  web_search: "search",
  stt: "voice",
  tts: "voice",
  memory: "memory",
  meme: "memes",
  knowledge: "knowledge",
  locale: "general",
  concurrency: "general",
};

export function dirtySettings(config: Settings | null, saved?: Settings) {
  const groups = new Set<string>();
  if (!config || !saved || config === saved) return groups;
  function changed(a: unknown, b: unknown) {
    return a !== b && JSON.stringify(a) !== JSON.stringify(b);
  }
  for (const key of Object.keys(config) as (keyof Settings)[]) {
    if (key === "memory" && config.memory !== saved.memory) {
      const { auto_provision_user_bank: current, ...memory } = config.memory;
      const { auto_provision_user_bank: previous, ...oldMemory } = saved.memory;
      if (current !== previous) groups.add("users");
      if (changed(memory, oldMemory)) groups.add("memory");
    } else if (key === "policy") {
      for (const name of Object.keys(
        config.policy,
      ) as (keyof Settings["policy"])[]) {
        if (changed(config.policy[name], saved.policy[name]))
          groups.add(
            name.startsWith("debounce_") || name === "max_context_tokens"
              ? "persona"
              : "capabilities",
          );
      }
    } else if (changed(config[key], saved[key]))
      groups.add(owners[key] ?? "persona");
  }
  return groups;
}
