import type { AccessRules, AdapterConfig, Settings } from "../api/types";

export function accessInstanceKey(adapter: AdapterConfig) {
  const { id, type, app_id = "", domain = "feishu" } = adapter;
  if (type === "qq_official") return `${id}:qqofficial.${app_id}`;
  if (type === "feishu") return `${id}:${domain}.${app_id}`;
  return id;
}

export function defaultAccessRules(adapter: AdapterConfig): AccessRules {
  return {
    groups: [],
    friends: [],
    ignore_users: [],
    auto_enable_new_groups: adapter.type === "qq_official",
  };
}

export function accessRules(
  config: Pick<Settings, "access">,
  adapter: AdapterConfig,
): AccessRules {
  const { instances } = config.access;
  const key = accessInstanceKey(adapter);
  return Object.hasOwn(instances, key)
    ? instances[key]
    : defaultAccessRules(adapter);
}

export function updateAccessRules(
  config: Settings,
  adapter: AdapterConfig,
  patch: Partial<AccessRules>,
): Settings {
  return {
    ...config,
    access: {
      instances: {
        ...config.access.instances,
        [accessInstanceKey(adapter)]: {
          ...accessRules(config, adapter),
          ...patch,
        },
      },
    },
  };
}

export function bindingChanged(before: AdapterConfig, after: AdapterConfig) {
  if ((before.type ?? "onebot11") !== (after.type ?? "onebot11")) return true;
  if (before.type !== "feishu" && before.type !== "qq_official") return false;
  return (
    Boolean(before.app_id) &&
    (before.app_id !== after.app_id ||
      (before.type === "feishu" &&
        (before.domain ?? "feishu") !== (after.domain ?? "feishu")))
  );
}

export function updateAdapters(
  config: Settings,
  adapters: AdapterConfig[],
  before?: AdapterConfig,
  after?: AdapterConfig,
): Settings {
  const oldKey = before && accessInstanceKey(before);
  const newKey = after && accessInstanceKey(after);
  if (oldKey === newKey) return { ...config, adapters };
  const instances = new Map(Object.entries(config.access.instances));
  if (oldKey !== undefined) instances.delete(oldKey);
  if (after && newKey !== undefined) {
    const rules =
      before && !bindingChanged(before, after)
        ? accessRules(config, before)
        : defaultAccessRules(after);
    instances.set(newKey, rules);
  }
  return {
    ...config,
    adapters,
    access: { instances: Object.fromEntries(instances) },
  };
}
