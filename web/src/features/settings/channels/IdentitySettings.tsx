import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { DirectUser, UserPointer } from "../../../api/types";
import type { PageProps } from "../../../pages/common";
import { ActionDialog, SettingRow } from "../../../ui/workspace";
import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { LoadingBar } from "../../../components/LoadingBar";
import { QueryErrorNotice } from "../../../components/QueryErrorNotice";
import { SettingSection } from "../SettingsFields";

import { useAccountAction, userLabel } from "./useAccountAction";

export type IdentityProps = PageProps & { accounts: Map<string, DirectUser> };

function moment(timestamp: number) {
  return new Date(timestamp * (timestamp < 1e12 ? 1000 : 1));
}

function MergeUser({
  accounts,
  source,
  groupActor,
  ...props
}: IdentityProps & { source: string; groupActor?: string }) {
  const { t } = useTranslation(["adapters", "common"]);
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState("");
  const { busy, run, client } = useAccountAction(props);
  const user = accounts.get(source);
  if (!source || source === "owner" || user?.tier === "owner") return null;
  const target = accounts.get(selected);
  const label = t(groupActor ? "identity.assign" : "identity.merge");
  return (
    <ActionDialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        setSelected("");
      }}
      title={label}
      closeLabel={t("common:close")}
      trigger={
        <button
          className="ui-quiet"
          type="button"
          aria-label={label + " · " + (groupActor || source)}
        >
          {label}
        </button>
      }
    >
      {open && (
        <div className="identity-dialog">
          <p>
            {t("identity.mergeWarning", {
              source: user ? userLabel(user) : source,
            })}
          </p>
          <ChoiceMenu
            value={selected}
            label={t("identity.target")}
            onChange={setSelected}
            options={[
              { value: "", label: t("identity.target"), disabled: true },
              ...Array.from(accounts.values())
                .filter((u) => u.id !== source)
                .map((u) => ({
                  value: u.id,
                  label: userLabel(u),
                  group: t(`dm.tiers.${u.tier}`),
                }))
                .sort((a, b) =>
                  a.value === "owner"
                    ? -1
                    : b.value === "owner"
                      ? 1
                      : a.group.localeCompare(b.group),
                ),
            ]}
          />
          {target && (
            <strong>
              {t(
                target.tier === "owner"
                  ? "identity.ownerWarning"
                  : "identity.confirmTarget",
                { target: userLabel(target) },
              )}
            </strong>
          )}
          <footer className="flex flex-wrap gap-2 justify-end">
            <button type="button" onClick={() => setOpen(false)}>
              {t("common:cancel")}
            </button>
            <button
              type="button"
              className="danger"
              disabled={!target || busy}
              onClick={() =>
                void run(async () => {
                  await client.mergeUsers(selected, source);
                  setOpen(false);
                })
              }
            >
              {t("identity.confirmMerge")}
            </button>
          </footer>
        </div>
      )}
    </ActionDialog>
  );
}

function Unlink({ pointer, ...props }: PageProps & { pointer: UserPointer }) {
  const { t } = useTranslation(["adapters", "common"]);
  const [open, setOpen] = useState(false);
  const { busy, run, client } = useAccountAction(props);
  if (pointer.source === "owner_config")
    return <small className="muted">{t("identity.configured")}</small>;
  return (
    <ActionDialog
      title={t("identity.unlink")}
      closeLabel={t("common:close")}
      open={open}
      onOpenChange={setOpen}
      trigger={
        <button
          type="button"
          className="ui-quiet"
          aria-label={t("identity.unlink") + " · " + pointer.actor_id}
        >
          {t("identity.unlink")}
        </button>
      }
    >
      <div className="identity-dialog">
        <p>
          {t("identity.unlinkWarning", {
            actor: pointer.actor_id,
            scope: pointer.binding + " · " + pointer.scope,
          })}
        </p>
        <footer className="flex flex-wrap gap-2 justify-end">
          <button type="button" onClick={() => setOpen(false)}>
            {t("common:cancel")}
          </button>
          <button
            type="button"
            className="danger"
            disabled={busy}
            onClick={() =>
              void run(async () => {
                await client.unlinkPointer(pointer);
                setOpen(false);
              })
            }
          >
            {t("identity.unlink")}
          </button>
        </footer>
      </div>
    </ActionDialog>
  );
}

function LinkCode({ client, act, user }: PageProps & { user: DirectUser }) {
  const { t, i18n } = useTranslation(["adapters", "common"]);
  const [result, setResult] = useState<{ code: string; expires_at: number }>();
  const [waiting, setWaiting] = useState(false);
  return (
    <ActionDialog
      title={t("identity.link")}
      closeLabel={t("common:close")}
      open={!!result}
      onOpenChange={(open) => {
        if (!open) {
          setResult(undefined);
          return;
        }
        setWaiting(true);
        void act(async () => {
          const code = await client.userLinkCode(user.id);
          setWaiting(false);
          setResult(code);
        }, "").finally(() => setWaiting(false));
      }}
      trigger={
        <button type="button" className="ui-quiet" disabled={waiting}>
          {t("identity.link")}
        </button>
      }
    >
      {result && (
        <div className="identity-dialog">
          <p>{t("identity.linkHint", { user: userLabel(user) })}</p>
          <code className="identity-code">/link {result.code}</code>
          <p>
            {t("identity.expires", {
              time: moment(result.expires_at).toLocaleTimeString(i18n.language),
            })}
          </p>
        </div>
      )}
    </ActionDialog>
  );
}

export function IdentitySettings({
  user,
  ...props
}: IdentityProps & { user: DirectUser }) {
  const { t } = useTranslation("adapters");
  const { busy, run, client } = useAccountAction(props);
  return (
    <>
      <SettingSection
        title={t("identity.title")}
        actions={<LinkCode {...props} user={user} />}
      >
        <SettingRow label={user.id} description={user.display_name}>
          <MergeUser source={user.id} {...props} />
        </SettingRow>
        {user.pointers?.map((pointer) => (
          <SettingRow
            key={JSON.stringify([
              pointer.binding,
              pointer.scope,
              pointer.actor_id,
            ])}
            label={pointer.nickname || pointer.actor_id}
            description={[
              pointer.binding,
              pointer.scope,
              pointer.nickname && pointer.actor_id,
            ]
              .filter(Boolean)
              .join(" · ")}
          >
            <Unlink pointer={pointer} {...props} />
          </SettingRow>
        ))}
        {user.identities.length > 0 && (
          <SettingRow
            label={t("identity.preferred")}
            description={t("identity.preferredHint")}
          >
            <ChoiceMenu
              label={t("identity.preferred")}
              value={user.preferred_channel ?? ""}
              disabled={busy}
              onChange={(preferred_channel) =>
                void run(() =>
                  client.updateDirectUser(user.id, { preferred_channel }),
                )
              }
              options={[
                { value: "", label: t("identity.auto") },
                ...user.identities.map((row) => ({
                  value: row.channel_ref,
                  label: [
                    row.adapter_id,
                    row.platform_user_id,
                    row.reachable === false && t("identity.unreachable"),
                  ]
                    .filter(Boolean)
                    .join(" · "),
                  disabled: row.reachable === false,
                })),
              ]}
            />
          </SettingRow>
        )}
      </SettingSection>
    </>
  );
}

export function GroupPointers({
  session,
  inspect,
  ...props
}: IdentityProps & {
  session: string;
  inspect: (id: string, actor: string) => void;
}) {
  const { t, i18n } = useTranslation(["adapters", "common"]);
  const { data, error, isPending } = useQuery({
    queryKey: ["access", "group-pointers", session],
    queryFn: () => props.client.groupPointers(session),
    refetchInterval: 30000,
  });
  return (
    <SettingSection
      title={t("identity.recent")}
      help={t("identity.recentHelp")}
    >
      {isPending ? (
        <LoadingBar label={t("identity.recent")} />
      ) : error ? (
        <QueryErrorNotice message={error.message} />
      ) : !data.length ? (
        <p className="muted">{t("common:empty")}</p>
      ) : (
        data.map((pointer) => {
          const user = props.accounts.get(pointer.user_id);
          return (
            <SettingRow
              key={JSON.stringify([
                pointer.binding,
                pointer.scope,
                pointer.actor_id,
              ])}
              label={pointer.nickname || pointer.actor_id}
              description={[
                pointer.nickname && pointer.actor_id,
                user ? userLabel(user) : pointer.user_id,
                pointer.last_seen > 0 &&
                  moment(pointer.last_seen).toLocaleString(i18n.language),
              ]
                .filter(Boolean)
                .join(" · ")}
            >
              <div className="grant-actions">
                {user && (
                  <button
                    type="button"
                    className="ui-quiet"
                    onClick={() => inspect(user.id, pointer.actor_id)}
                  >
                    {t("dm.permissions")}
                  </button>
                )}
                {pointer.user_id === "owner" ? (
                  t("dm.tiers.owner")
                ) : (
                  <MergeUser
                    source={pointer.user_id}
                    groupActor={pointer.actor_id}
                    {...props}
                  />
                )}
              </div>
            </SettingRow>
          );
        })
      )}
    </SettingSection>
  );
}
