import type {
  AccessDraft,
  AccessRow,
  AdapterConfig,
  Settings,
} from "../../../api/types";

export function accessDraft(config: Settings): AccessDraft {
  return {
    adapters: config.adapters.map(
      ({
        id,
        type,
        enabled,
        owner_id,
        app_id,
        domain,
        friends,
        groups,
        ignore_users,
      }) => ({
        id,
        type,
        enabled,
        owner_id,
        app_id,
        domain,
        friends,
        groups,
        ignore_users,
      }),
    ),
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
  return {
    ...config,
    adapters: config.adapters.map((adapter) => {
      const ids = new Set(
        targets
          .filter((row) => row.adapter_id === adapter.id)
          .map((row) => row.id),
      );
      if (!ids.size) return adapter;
      const values = adapter[list];
      return {
        ...adapter,
        [list]: add
          ? [...new Set([...values, ...ids])]
          : values.filter((id) => !ids.has(id)),
      };
    }),
  };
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

export const tiers = ["standard", "trusted", "guest", "blocked"] as const;
