import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ArrowLeft, RotateCcw, Search, RefreshCw } from "lucide-react";
import type { DirectUser, UserCapability, GrantRole } from "../../../api/types";
import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { sessionOptions } from "../../../components/SessionPicker";
import { useSessionDirectory } from "../../../hooks/useSessionDirectory";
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
  "subagent_cli",
  "team_send",
  "job",
  "memory_forget:personal",
  "memory_forget:team",
  "memory_resolve",
] as const;

export function UserPermissions({
  user,
  initialSession = "",
  actor = "",
  close,
  ...props
}: PageProps & {
  user: DirectUser;
  initialSession?: string;
  actor?: string;
  close: () => void;
}) {
  const { t } = useTranslation(["permissions", "adapters", "approvals"]);
  const { client, busy, run } = useAccountAction(props);
  const { saved } = useWorkspaceDraft();
  const [session, select] = useState(initialSession);
  const { directory } = useSessionDirectory(client);
  const [runner, setRunner] = useState("");
  const sender = initialSession === session ? actor : "";
  const catalog = useQuery({
    queryKey: [
      "user-capabilities",
      user.id,
      session,
      sender,
      runner,
      user.tier,
      user.grants,
      saved?.revision,
    ],
    queryFn: () => client.userCapabilities(user.id, session, sender, runner),
  });
  const tier = user.tier === "owner" ? "owner" : roleForTier(user.tier);
  const preview = catalog.data?.preview;
  const options = sessionOptions({
    ids: [
      ...user.sessions.map((row) => row.id),
      ...(catalog.data?.groups ?? []),
      ...(session ? [session] : []),
    ],
    directory,
  });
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
        <SettingRow label={t("check.session")} description={t("check.hint")}>
          <div className="grant-actions">
            <ChoiceMenu
              label={t("check.session")}
              value={session}
              onChange={(value) => {
                select(value);
                setRunner("");
              }}
              options={[{ value: "", label: t("check.none") }, ...options]}
            />
            <IconButton
              label={t("check.refresh")}
              disabled={catalog.isFetching}
              onClick={() => void catalog.refetch()}
            >
              <RefreshCw size={15} />
            </IconButton>
          </div>
        </SettingRow>
        {session && (
          <SettingRow
            label={t("check.runner")}
            description={t(runner ? "check.childHint" : "check.runnerHint")}
          >
            <ChoiceMenu
              label={t("check.runner")}
              value={runner}
              onChange={setRunner}
              options={[
                { value: "", label: t("check.main") },
                { value: "dynamic", label: t("check.dynamic") },
                ...(saved?.settings.subagents ?? [])
                  .filter((s) => s.enabled && s.kind === "shiritaibot")
                  .map((s) => ({
                    value: "instance:" + s.id,
                    label: s.id,
                    group: t("check.native"),
                  })),
              ]}
            />
          </SettingRow>
        )}
        {preview && (
          <div role="status" className="grant-context">
            {preview.launch && (
              <span
                className="grant-result"
                data-decision={preview.launch.decision}
              >
                <strong>
                  {t("check.launch", {
                    status: t(`check.decisions.${preview.launch.decision}`),
                  })}
                </strong>{" "}
                {preview.launch.explanation}
              </span>
            )}
            <span>
              {[
                preview.mode === "agent" ? "Agent" : "Chat",
                t(preview.collaborative ? "check.team" : "check.isolated"),
                t("check.approval", {
                  source: t(`check.sources.${preview.approval}`),
                }),
              ].join(" · ")}
            </span>
            <span>
              {preview.forced_chat
                ? t("approvals:mode.feishuGroup")
                : t("check.modeSource", {
                    source: t(`check.sources.${preview.source}`),
                  })}{" "}
              {t("check.limit")}
            </span>
          </div>
        )}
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
  const [blockedOnly, setBlockedOnly] = useState(false);
  const checking = items.some((item) => item.trace);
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
    const trace = item?.trace;
    if (
      checking &&
      blockedOnly &&
      view === "tools" &&
      trace?.decision !== "deny"
    )
      return [];
    const group = groups.has(name);
    const builtin = common.find((key) => key === name);
    const label = builtin
      ? t(
          `personal.${builtin === "memory_forget:personal" ? "forgetPersonal" : builtin === "memory_forget:team" ? "forgetTeam" : builtin}`,
        )
      : group
        ? categoryLabel(name).title
        : t(`toolNames.${name}`, { defaultValue: name });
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
    const source = item?.scope ? t(`check.${item.scope}`) : t("check.builtin");
    const origin =
      item?.source && item.source !== name
        ? source + " · " + categoryLabel(item.source).title
        : source;
    const note = keyGroup ? (
      t("personal.groupCount", { open: count, total: members.length })
    ) : !item ? (
      t("personal.unloaded")
    ) : (
      <>
        <span className="grant-origin">
          {[label !== name ? name : category, origin]
            .filter(Boolean)
            .join(" · ")}
        </span>
        {trace ? (
          <span className="grant-result" data-decision={trace.decision}>
            <strong>{t(`check.decisions.${trace.decision}`)}</strong>
            {" · "}
            {item.explanation ||
              (trace.reason === "require_manual_approval"
                ? t("check.forcedReview")
                : trace.layer === "full_access"
                  ? t("preset.full_access.shortLabel")
                  : t(`trace.layer.${trace.layer}`, {
                      defaultValue: trace.layer,
                    }))}
            {trace.rule_id && " · " + trace.rule_id}
          </span>
        ) : item.virtual ? (
          <span className="grant-result">
            {t(
              name === "subagent_cli"
                ? "check.cliHint"
                : name === "subagent"
                  ? "check.subagentHint"
                  : "check.virtual",
            )}
          </span>
        ) : checking ? (
          <span className="grant-result">{t("check.otherScope")}</span>
        ) : null}
      </>
    );
    return [
      <SettingRow
        key={name}
        label={label}
        description={note}
        help={[shared ? t("personal.sharedKey") : null, item?.description]
          .filter(Boolean)
          .join(" ")}
      >
        <div className="grant-actions">
          {direct && !locked && (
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
      <p className="setting-description">
        {t(roleView ? "check.roleHelp" : "check.userHelp")}
      </p>
      <div className="grant-filter">
        <SegmentedControl
          label={t("personal.title")}
          value={view}
          onChange={setView}
          options={[
            { value: "tools", label: t("personal.tools") },
            { value: "groups", label: t("personal.groups") },
            {
              value: "custom",
              label: t("personal.custom", {
                count: Object.keys(grants).length,
              }),
            },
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
      {checking && view === "tools" && (
        <label className="grant-blocked">
          <Switch
            label={t("check.blockedOnly")}
            value={blockedOnly}
            onChange={setBlockedOnly}
          />
          {t("check.blockedOnly")}
        </label>
      )}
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
