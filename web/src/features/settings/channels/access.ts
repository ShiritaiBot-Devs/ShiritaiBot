import type {
  AccessDraft,
  AccessRow,
  AdapterConfig,
  Settings,
} from "../../../api/types";
import { accessRules, updateAccessRules } from "../../../lib/access";

export function accessDraft(config: Settings): AccessDraft {
  return {
    adapters: config.adapters.map(
      ({ id, type, enabled, owner_id, app_id, domain }) => ({
        id,
        type,
        enabled,
        owner_id,
        app_id,
        domain,
      }),
    ),
    access: config.access,
    dm_access: config.dm_access,
  };
}

export type Membership = "friends" | "groups" | "ignore_users";
export function updateMembership(
  config: Settings,
  targets: Pick<AccessRow, "adapter_id" | "id">[],
  list: Membership,
  add: boolean,
): Settings {
  let next = config;
  for (const adapter of config.adapters) {
    const ids = new Set(
      targets
        .filter((row) => row.adapter_id === adapter.id)
        .map((row) => row.id),
    );
    if (!ids.size) continue;
    const values = accessRules(config, adapter)[list];
    next = updateAccessRules(next, adapter, {
      [list]: add
        ? [...new Set([...values, ...ids])]
        : values.filter((id) => !ids.has(id)),
    });
  }
  return next;
}

export function validAccessId(
  item: AdapterConfig,
  kind: AccessRow["kind"],
  id: string,
) {
  if (item.type === "feishu")
    return kind === "private"
      ? /^ou_[a-zA-Z0-9]+$/.test(id)
      : /^oc_[a-zA-Z0-9]+$/.test(id);
  if (item.type === "qq_official") return /^[a-zA-Z0-9_-]{1,128}$/.test(id);
  return /^[1-9][0-9]{0,19}$/.test(id);
}

export const tiers = [
  "admin",
  "maintainer",
  "member",
  "guest",
  "blocked",
] as const;
