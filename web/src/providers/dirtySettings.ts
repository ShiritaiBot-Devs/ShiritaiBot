import type { AdapterConfig, Settings } from "../api/types";

const owners: Partial<Record<keyof Settings, string>> = {
  providers: "models",
  models: "models",
  routes: "models",
  session_routes: "models",
  vision: "models",
  agent_split: "models",
  agent_chat_handoff: "models",
  tiers: "users",
  dm_access: "users",
  public_personas: "users",
  limits: "limits",
  watch: "limits",
  subagents: "agents",
  plugins: "plugins",
  skills: "capabilities",
  mcp_servers: "capabilities",
  web_search: "search",
  memory: "memory",
  meme: "memes",
  knowledge: "knowledge",
  locale: "general",
  concurrency: "general",
};

function splitAdapter({
  groups,
  friends,
  ignore_users,
  auto_enable_new_groups,
  ...connection
}: AdapterConfig) {
  return {
    access: { groups, friends, ignore_users, auto_enable_new_groups },
    connection,
  };
}

export function dirtySettings(config: Settings | null, saved?: Settings) {
  const groups = new Set<string>();
  if (!config || !saved || config === saved) return groups;
  function changed(a: unknown, b: unknown) {
    return a !== b && JSON.stringify(a) !== JSON.stringify(b);
  }
  for (const key of Object.keys(config) as (keyof Settings)[]) {
    if (key === "adapters") {
      if (config.adapters === saved.adapters) continue;
      if (config.adapters.length !== saved.adapters.length)
        groups.add("channels");
      for (const [index, adapter] of config.adapters.entries()) {
        const previous = saved.adapters[index];
        if (adapter === previous) continue;
        if (adapter.id !== previous?.id) {
          groups.add("channels");
          continue;
        }
        const current = splitAdapter(adapter);
        const old = splitAdapter(previous);
        if (changed(current.connection, old.connection)) groups.add("channels");
        if (changed(current.access, old.access)) groups.add("users");
      }
    } else if (key === "memory" && config.memory !== saved.memory) {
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
