import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ArrowLeft, RotateCcw, Search } from "lucide-react";
import type { DirectUser, UserCapability, GrantRole } from "../../../api/types";
import { LoadingBar } from "../../../components/LoadingBar";
import { QueryErrorNotice } from "../../../components/QueryErrorNotice";
import {
  categoryLabel,
  parentCategory,
  roleForTier,
} from "../../../lib/permissions";
import type { PageProps, ConfigPageProps } from "../../../pages/common";
import { useWorkspaceDraft } from "../../../providers/ConfigDraftProvider";
import { SegmentedControl } from "../../../ui/SegmentedControl";
import { IconButton, SettingRow, Switch } from "../../../ui/workspace";
import { SettingSection } from "../SettingsFields";
import { useAccountAction, userLabel } from "../channels/useAccountAction";
import "./permissions.css";

const common = [
  "shell",
  "subagent",
  "team_send",
  "job",
  "memory_forget:personal",
  "memory_forget:team",
  "memory_resolve",
] as const;

export function UserPermissions({
  user,
  close,
  ...props
}: PageProps & { user: DirectUser; close: () => void }) {
  const { t } = useTranslation(["permissions", "adapters"]);
  const { client, busy, run } = useAccountAction(props);
  const { saved } = useWorkspaceDraft();
  const catalog = useQuery({
    queryKey: [
      "user-capabilities",
      user.id,
      user.tier,
      user.grants,
      saved?.revision,
    ],
    queryFn: () => client.userCapabilities(user.id),
  });
  const tier = user.tier === "owner" ? "owner" : roleForTier(user.tier);
  const locked = tier === "owner" || tier === "blocked";
  return (
    <div className="settings-stack">
      <button type="button" className="collection-back" onClick={close}>
        <ArrowLeft size={14} />
        {userLabel(user)}
      </button>
      <SettingSection title={t("personal.grants")}>
        <SettingRow
          label={t("personal.role")}
          description={t(
            tier === "owner"
              ? "personal.ownerHint"
              : tier === "blocked"
                ? "personal.blockedHint"
                : "personal.hint",
          )}
        >
          {t(`adapters:dm.tiers.${tier}`)}
        </SettingRow>
      </SettingSection>
      {catalog.error ? (
        <QueryErrorNotice message={catalog.error.message} />
      ) : !catalog.data ? (
        <LoadingBar label={t("personal.loading")} />
      ) : (
        <GrantList
          grants={user.grants ?? {}}
          items={catalog.data.tools}
          locked={locked}
          busy={busy}
          save={(grants) =>
            void run(() => client.updateDirectUser(user.id, { grants }))
          }
        />
      )}
    </div>
  );
}

export function RolePermissions({
  tier,
  config,
  setConfig,
  client,
}: ConfigPageProps & { tier: GrantRole }) {
  const { t } = useTranslation("permissions");
  const catalog = useQuery({
    queryKey: ["role-capabilities", tier],
    queryFn: () => client.roleCapabilities(tier),
  });
  if (catalog.error)
    return <QueryErrorNotice message={catalog.error.message} />;
  if (!catalog.data) return <LoadingBar label={t("personal.loading")} />;
  const grants = config.role_grants?.[tier] ?? {};
  function save(next: DirectUser["grants"]) {
    const role_grants = { ...config.role_grants };
    if (Object.keys(next).length) role_grants[tier] = next;
    else delete role_grants[tier];
    setConfig({ ...config, role_grants });
  }
  const items = catalog.data.tools.map((item) => {
    const source =
      [
        item.name,
        item.name.startsWith("memory_forget:") ? "memory_forget" : null,
        item.category,
        parentCategory(item.category),
      ].find((key): key is string => !!key && Object.hasOwn(grants, key)) ??
      null;
    const value = source ? grants[source] : undefined;
    return {
      ...item,
      scope: source ? ("role" as const) : null,
      source,
      granted: value ?? item.builtin,
    };
  });
  return <GrantList items={items} grants={grants} save={save} roleView />;
}

function GrantList({
  items,
  grants,
  busy = false,
  locked = false,
  roleView = false,
  save,
}: {
  items: UserCapability[];
  grants: DirectUser["grants"];
  busy?: boolean;
  locked?: boolean;
  roleView?: boolean;
  save: (grants: DirectUser["grants"]) => void;
}) {
  const { t } = useTranslation(["permissions", "approvals"]);
  const [search, setSearch] = useState("");
  const [view, setView] = useState<"tools" | "groups" | "custom">("tools");
  const tools = new Map(items.map((item) => [item.name, item]));
  const groups = new Set<string>();
  for (const { category } of tools.values()) {
    if (!category) continue;
    groups.add(category);
    const parent = parentCategory(category);
    if (parent) groups.add(parent);
  }
  const query = search.trim().toLowerCase();
  const keys =
    view === "groups"
      ? [...groups].sort()
      : view === "custom"
        ? Object.keys(grants).sort()
        : [
            ...new Set([
              ...common.filter((name) => tools.has(name)),
              ...tools.keys(),
            ]),
          ];
  function change(key: string, value: boolean | undefined) {
    const next = { ...grants };
    if (
      key.startsWith("memory_forget:") &&
      Object.hasOwn(next, "memory_forget")
    ) {
      for (const suffix of ["personal", "team"])
        next["memory_forget:" + suffix] ??= next.memory_forget;
      delete next.memory_forget;
    }
    if (value === undefined) delete next[key];
    else next[key] = value;
    save(next);
  }
  function setGroup(key: string, value: boolean) {
    const next = { ...grants, [key]: value };
    for (const item of items) {
      if (item.category === key || parentCategory(item.category) === key) {
        if (item.name !== key) delete next[item.name];
        if (item.category !== key) delete next[item.category];
      }
    }
    if (key === "memory") delete next.memory_forget;
    save(next);
  }
  const rows = keys.flatMap((name) => {
    const item = tools.get(name);
    const group = groups.has(name);
    const builtin = common.find((key) => key === name);
    const label = builtin
      ? t(
          `personal.${builtin === "memory_forget:personal" ? "forgetPersonal" : builtin === "memory_forget:team" ? "forgetTeam" : builtin}`,
        )
      : group
        ? categoryLabel(name).title
        : name;
    const category = item?.category ? categoryLabel(item.category).title : "";
    if (
      query &&
      ![name, label, category, item?.description].some((value) =>
        value?.toLowerCase().includes(query),
      )
    )
      return [];
    const keyGroup = group && (view === "groups" || !item);
    const direct = Object.hasOwn(grants, name);
    const value = item?.granted ?? grants[name];
    const shared = group && item;
    const members = keyGroup
      ? items.filter(
          (tool) =>
            tool.category === name || parentCategory(tool.category) === name,
        )
      : [];
    const count = members.filter((tool) => tool.granted).length;
    const note = keyGroup
      ? t("personal.groupCount", { open: count, total: members.length })
      : !item
        ? t("personal.unloaded")
        : name === "team_send"
          ? t("personal.teamOnly")
          : roleView
            ? category
            : item.scope === "user"
              ? t("personal.customTool")
              : t("personal.fromRole");
    return [
      <SettingRow
        key={name}
        label={
          name.startsWith("memory_forget:") || label === name
            ? label
            : label + " · " + name
        }
        description={note}
        help={shared ? t("personal.sharedKey") : item?.description}
      >
        <div className="grant-actions">
          {!roleView && direct && !locked && (
            <IconButton
              label={t("personal.reset", { name })}
              disabled={busy}
              onClick={() => change(name, undefined)}
            >
              <RotateCcw size={15} />
            </IconButton>
          )}
          {keyGroup ? (
            <SegmentedControl
              label={t("personal.grant", { name })}
              disabled={busy || locked}
              options={[
                { value: "yes", label: t("personal.yes") },
                { value: "no", label: t("personal.no") },
              ]}
              value={count === 0 ? "no" : count === members.length ? "yes" : ""}
              onChange={(v) => setGroup(name, v === "yes")}
            />
          ) : (
            <>
              <span className="grant-state" data-open={value}>
                {t(value ? "personal.yes" : "personal.no")}
              </span>
              <Switch
                label={t("personal.grant", { name })}
                disabled={busy || locked}
                value={value}
                onChange={(v) => change(name, v)}
              />
            </>
          )}
        </div>
      </SettingRow>,
    ];
  });
  return (
    <SettingSection
      title={t(roleView ? "personal.grants" : "personal.title")}
      help={t("personal.priority")}
    >
      <div className="grant-filter">
        <SegmentedControl
          label={t("personal.title")}
          value={view}
          onChange={setView}
          options={[
            { value: "tools", label: t("personal.tools") },
            { value: "groups", label: t("personal.groups") },
            ...(roleView
              ? []
              : [
                  {
                    value: "custom" as const,
                    label: t("personal.custom", {
                      count: Object.keys(grants).length,
                    }),
                  },
                ]),
          ]}
        />
        <label>
          <Search size={15} aria-hidden="true" />
          <input
            type="search"
            value={search}
            placeholder={t("personal.search")}
            aria-label={t("personal.search")}
            onChange={(event) => setSearch(event.target.value)}
          />
        </label>
      </div>
      {rows.length ? (
        rows
      ) : (
        <p className="muted" role="status">
          {t(
            view === "custom" && !query ? "personal.none" : "approvals:noMatch",
          )}
        </p>
      )}
    </SettingSection>
  );
}
