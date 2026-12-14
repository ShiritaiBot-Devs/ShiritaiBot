import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { useState } from "react";
import {
  keepPreviousData,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Plus, RefreshCw, Users, UserRound, ListChecks } from "lucide-react";
import type { AccessRow, DirectUserTier, DirectUser } from "../../../api/types";
import { LoadingBar } from "../../../components/LoadingBar";
import { PAGE_SIZE, Pagination } from "../../../components/Pagination";
import { QueryErrorNotice } from "../../../components/QueryErrorNotice";
import type { ConfigPageProps } from "../../../pages/common";
import { accessRules } from "../../../lib/access";
import { adapterSessionId } from "../../../lib/sessions";
import { useWorkspaceDraft } from "../../../providers/ConfigDraftProvider";
import { IconButton, Switch } from "../../../ui/workspace";
import { Toolbar } from "../../../ui/primitives";
import {
  accessDraft,
  tiers,
  updateMembership,
  type Membership,
} from "./access";
import { resolveAccessPolicy } from "../permissions/AccessPolicyEditor";
import { SettingsCollection } from "../../../ui/SettingsCollection";
import { AddAccess } from "./AddAccess";
import { AccessDetail, UserAccount } from "./AccessDetail";

type ListProps = ConfigPageProps & {
  kind: AccessRow["kind"];
  adapter: string;
  setAdapter: (id: string) => void;
};

export function AccessList(props: ListProps) {
  const { config, setConfig, client, act, kind, adapter, setAdapter } = props;
  const { t } = useTranslation(["adapters", "approvals", "common"]);
  const cache = useQueryClient();
  const { saved } = useWorkspaceDraft();
  const group = kind === "group";
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [adding, setAdding] = useState(false);
  const [bulk, setBulk] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [detail, setDetail] = useState("");
  const [updating, setUpdating] = useState(false);
  const draft = accessDraft(config);
  const preview =
    !saved ||
    JSON.stringify(draft) !== JSON.stringify(accessDraft(saved.settings));
  const directory = useQuery({
    queryKey: ["access", "directory", saved?.revision],
    queryFn: () => client.accessDirectory(),
    staleTime: 15000,
  });
  const pending = useQuery({
    queryKey: ["access", "preview", draft, directory.dataUpdatedAt],
    queryFn: () => client.accessDirectory(draft),
    enabled: preview && !!directory.data,
    placeholderData: keepPreviousData,
    gcTime: 0,
  });
  const users = useQuery({
    queryKey: ["dm-users"],
    queryFn: () => client.directUsers(),
    refetchInterval: 30000,
    enabled: !group,
  });
  const data = preview ? (pending.data ?? directory.data) : directory.data;
  const accounts = new Map(users.data?.map((user) => [user.id, user]));
  const rules = new Map(
    config.adapters.map((a) => [a.id, accessRules(config, a)]),
  );
  // While preview is loading, cached rows can still refer to a previous app binding.
  const bindings = new Map(config.adapters.map((a) => [a.id, a]));
  const rows = (data?.rows ?? []).filter((row) => {
    const binding = bindings.get(row.adapter_id);
    return (
      binding && row.channel === adapterSessionId(binding, row.kind, row.id)
    );
  });
  const linked = new Set(rows.map((row) => row.user_id));
  const matches = (text: string) =>
    text.toLowerCase().includes(search.trim().toLowerCase());
  const orphans =
    !group && !adapter && !status && data && !directory.isError
      ? users.data?.filter(
          (user) =>
            !linked.has(user.id) &&
            matches(
              [
                user.display_name,
                user.id,
                ...user.identities.map((i) => i.platform_user_id),
              ].join(" "),
            ),
        )
      : [];
  const filtered = rows.filter((row) => {
    const a = rules.get(row.adapter_id);
    if (row.kind !== kind || !a || (adapter && adapter !== row.adapter_id))
      return false;
    if (
      (status === "allowed" && !row.allowed) ||
      (status === "denied" && row.allowed) ||
      (status === "friends" && !a.friends.includes(row.id)) ||
      (status === "ignore_users" && !a.ignore_users.includes(row.id))
    )
      return false;
    return matches(
      [
        row.name,
        row.id,
        row.adapter_id,
        accounts.get(row.user_id)?.display_name,
      ].join(" "),
    );
  });
  const offset =
    (Math.min(page, Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))) - 1) *
    PAGE_SIZE;
  const visible = filtered.slice(offset, offset + PAGE_SIZE);
  const chosen = visible.filter((row) => selected.includes(row.channel));
  const current = rows.find(
    (row) => row.channel === detail && rules.has(row.adapter_id),
  );
  const reset = () => {
    setPage(1);
    setSelected([]);
  };
  const refresh = () =>
    Promise.all(
      ["access", "dm-users"].map((key) =>
        cache.invalidateQueries({ queryKey: [key] }),
      ),
    );
  async function setTiers(targets: DirectUser[], tier: DirectUserTier) {
    setUpdating(true);
    try {
      await act(async () => {
        try {
          for (const user of new Set(targets)) {
            if (user.tier !== "owner" && user.tier !== tier)
              await client.updateDirectUser(user.id, tier);
          }
          setSelected([]);
        } finally {
          await refresh();
        }
      });
    } finally {
      setUpdating(false);
    }
  }
  const change = (list: Membership, add: boolean) => {
    setConfig(updateMembership(config, chosen, list, add));
    setSelected([]);
  };
  const editable = chosen.flatMap((row) => {
    const user = accounts.get(row.user_id);
    return user && user.tier !== "owner" && !row.owner ? [user] : [];
  });
  const title = t(group ? "dm.tabs.group" : "dm.tabs.private");
  const error =
    directory.error || (preview && pending.error) || (!group && users.error);

  const items = (current ? [current] : visible).map((row) => {
    const user = accounts.get(row.user_id);
    const tier = user?.tier || row.tier;
    const name = row.name || user?.display_name || row.id;
    const { profile, source } = resolveAccessPolicy(config, {
      channel: row.channel,
      session: row.session,
      group,
      owner: row.owner,
      tier: tier && tier !== "owner" ? tier : undefined,
      dmPolicies: data?.dm_policies,
    });

    const reason = t(`dm.reasons.${row.reason}`);
    return {
      id: row.channel,
      name,
      subtitle: [row.adapter_id, name !== row.id && row.id]
        .filter(Boolean)
        .join(" · "),
      status: {
        tone: row.allowed
          ? ("online" as const)
          : row.reason === "ignored" || row.reason === "blocked"
            ? ("error" as const)
            : ("neutral" as const),
        label: t(row.allowed ? "dm.allowed" : "dm.denied") + " · " + reason,
      },
      row,
      source,
      mode: profile.mode,
      tier,
      user,
    };
  });
  return (
    <div className="access-directory">
      {error && <QueryErrorNotice message={error.message} />}
      {directory.isPending ? (
        <LoadingBar label={title} />
      ) : (
        <SettingsCollection
          title={title}
          icon={group ? Users : UserRound}
          items={items}
          index={0}
          open={!!current}
          onOpenChange={(open) => {
            if (!open) setDetail("");
          }}
          onSelect={(i) => setDetail(items[i].id)}
          empty={t(
            !config.adapters.length
              ? "empty"
              : search || adapter || status
                ? "dm.noMatches"
                : group
                  ? "dm.noGroups"
                  : "dm.empty",
          )}
          add={
            <div className="instance-tools">
              <IconButton
                disabled={directory.isFetching || pending.isFetching}
                label={t("dm.refresh")}
                onClick={() => void refresh()}
              >
                <RefreshCw size={15} />
              </IconButton>

              <IconButton
                label={t("dm.batch")}
                aria-pressed={bulk}
                onClick={() => {
                  setSelected([]);
                  setBulk(!bulk);
                }}
              >
                <ListChecks size={16} />
              </IconButton>
              <IconButton
                label={t(group ? "dm.addGroup" : "dm.addUser")}
                disabled={!config.adapters.length}
                onClick={() => setAdding(true)}
              >
                <Plus size={16} />
              </IconButton>
            </div>
          }
          toolbar={
            <>
              <Toolbar className="access-toolbar">
                <input
                  className="ui-control"
                  type="search"
                  value={search}
                  aria-label={t("dm.search")}
                  placeholder={t("dm.search")}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    reset();
                  }}
                />
                <ChoiceMenu
                  label={t("dm.adapter")}
                  value={adapter}
                  onChange={(value) => {
                    setAdapter(value);
                    reset();
                  }}
                  options={[
                    { value: "", label: t("dm.allAdapters") },
                    ...config.adapters.map((a) => ({
                      value: a.id,
                      label: a.id,
                    })),
                  ]}
                />
                <ChoiceMenu
                  label={t("dm.status")}
                  value={status}
                  onChange={(value) => {
                    setStatus(value);
                    reset();
                  }}
                  options={[
                    { value: "", label: t("dm.allStatus") },
                    { value: "allowed", label: t("dm.allowed") },
                    { value: "denied", label: t("dm.denied") },
                    ...(!group
                      ? [
                          { value: "friends", label: t("dm.allowlist") },
                          { value: "ignore_users", label: t("dm.ignore") },
                        ]
                      : []),
                  ]}
                />
              </Toolbar>
              {preview && (
                <small className="muted" role="status">
                  {t(
                    pending.isFetching
                      ? "dm.calculating"
                      : pending.isError
                        ? "dm.previewError"
                        : "dm.preview",
                  )}
                </small>
              )}

              {bulk && visible.length > 0 && (
                <label className="access-select">
                  <input
                    type="checkbox"
                    checked={chosen.length === visible.length}
                    onChange={(e) =>
                      setSelected(
                        e.target.checked
                          ? visible.map((row) => row.channel)
                          : [],
                      )
                    }
                  />
                  {t("dm.selectPage")}
                </label>
              )}
              {chosen.length > 0 && (
                <Toolbar className="access-toolbar access-bulk">
                  <strong>{t("dm.selected", { count: chosen.length })}</strong>
                  <button
                    onClick={() => change(group ? "groups" : "friends", true)}
                  >
                    {t(group ? "dm.enable" : "dm.allow")}
                  </button>
                  <button
                    onClick={() => change(group ? "groups" : "friends", false)}
                  >
                    {t(group ? "dm.disable" : "dm.removeAllow")}
                  </button>
                  {!group && (
                    <>
                      <button
                        disabled={chosen.some((row) => row.owner)}
                        onClick={() => change("ignore_users", true)}
                      >
                        {t("dm.ignore")}
                      </button>
                      <button onClick={() => change("ignore_users", false)}>
                        {t("dm.unignore")}
                      </button>
                      <ChoiceMenu
                        label={t("dm.setTier")}
                        value=""
                        disabled={updating || editable.length !== chosen.length}
                        onChange={(tier) => {
                          if (tier) void setTiers(editable, tier);
                        }}
                        options={[
                          { value: "", label: t("dm.setTier"), disabled: true },
                          ...tiers.map((value) => ({
                            value,
                            label: t(`dm.tiers.${value}`),
                          })),
                        ]}
                      />
                    </>
                  )}
                </Toolbar>
              )}
            </>
          }
          rowActions={(i) => {
            const { name, row, mode, source, tier, user } = items[i];
            const a = rules.get(row.adapter_id)!;
            return (
              <>
                <div className="access-summary">
                  <span>
                    {[
                      tier && t(`dm.tiers.${tier}`),
                      mode === "chat" ? "Chat" : "Agent",
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </span>
                  <small>
                    {[
                      t(`approvals:accessSource.${source}`),
                      user &&
                        t("dm.daily", {
                          tokens: user.tokens_today.toLocaleString(),
                        }),
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </small>
                </div>
                {group && (
                  <Switch
                    label={name}
                    value={a.groups.includes(row.id)}
                    onChange={(value) =>
                      setConfig(
                        updateMembership(config, [row], "groups", value),
                      )
                    }
                  />
                )}
                {bulk && (
                  <input
                    type="checkbox"
                    checked={selected.includes(row.channel)}
                    aria-label={t("dm.select", { name })}
                    onChange={(e) =>
                      setSelected(
                        e.target.checked
                          ? [...selected, row.channel]
                          : selected.filter((id) => id !== row.channel),
                      )
                    }
                  />
                )}
              </>
            );
          }}
        >
          {current && (
            <AccessDetail
              {...props}
              key={current.channel}
              row={current}
              rules={rules.get(current.adapter_id)!}
              policies={data?.dm_policies}
              user={accounts.get(current.user_id)}
              disabled={updating}
              changeTier={(tier) => {
                const user = accounts.get(current.user_id);
                if (user) void setTiers([user], tier);
              }}
            />
          )}
        </SettingsCollection>
      )}
      {!current && filtered.length > PAGE_SIZE && (
        <Pagination
          label={title}
          page={page}
          total={filtered.length}
          onChange={(page) => {
            setSelected([]);
            setPage(page);
          }}
        />
      )}
      {!current &&
        orphans?.map((user) => (
          <details className="ui-details" key={user.id}>
            <summary>
              {user.display_name || user.id} · {t("dm.unlinked")}
            </summary>
            <UserAccount
              user={user}
              disabled={updating}
              changeTier={(tier) => void setTiers([user], tier)}
            />
          </details>
        ))}
      {adding && (
        <AddAccess
          adapters={config.adapters}
          adapter={adapter}
          kind={kind}
          close={() => setAdding(false)}
          add={(id, ids, list) => {
            setConfig(
              updateMembership(
                config,
                ids.map((value) => ({ adapter_id: id, id: value })),
                list,
                true,
              ),
            );
            setAdapter(id);
            setStatus("");
            setSearch(ids.length === 1 ? ids[0] : "");
            reset();
            setAdding(false);
          }}
        />
      )}
    </div>
  );
}
