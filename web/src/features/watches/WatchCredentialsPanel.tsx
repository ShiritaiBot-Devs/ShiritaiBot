import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { WatchRecord } from "../../api/client";
import type { PageProps } from "../../pages/common";
import { ChoiceMenu } from "../../ui/ChoiceMenu";
import { SecretControl } from "../../ui/SecretControl";
import { ActionDialog } from "../../ui/workspace";

export function WatchCredentialsPanel({
  client,
  act,
  watches,
}: PageProps & { watches: WatchRecord[] }) {
  const { t } = useTranslation("watches");
  const [open, setOpen] = useState(false);
  const [name, select] = useState("");
  const [draft, setDraft] = useState("");
  const [token, setToken] = useState("");
  const [id, setId] = useState("");
  const [hosts, setHosts] = useState("");
  const [confirm, setConfirm] = useState(false);
  const credentials = useQuery({
    queryKey: ["watch-credentials"],
    queryFn: () => client.watchCredentials(),
    enabled: open,
  });
  const selected = watches.find((w) => w.id === id);
  const allowed = hosts
    .trim()
    .split(/[\s,]+/)
    .filter(Boolean);
  function clear() {
    setToken("");
    setDraft("");
    setHosts("");
    setId("");
    setConfirm(false);
  }
  function save() {
    const key = name || draft.trim();
    void act(async () => {
      await client.setSecret(key, token);
      clear();
      select(key);
      await credentials.refetch();
    }, t("vault.saved"));
  }
  function grant(watch: string, domains: string[]) {
    void act(async () => {
      await client.grantWatchSecret(watch, name, domains);
      clear();
      await credentials.refetch();
    }, t("vault.saved"));
  }
  return (
    <ActionDialog
      title={t("vault.title")}
      closeLabel={t("vault.close")}
      open={open}
      onOpenChange={(next) => {
        clear();
        setOpen(next);
      }}
      trigger={<button className="ui-quiet">{t("vault.title")}</button>}
    >
      {credentials.isError ? (
        <p role="alert">{t("vault.error")}</p>
      ) : !credentials.data ? (
        <p>{t("loading")}</p>
      ) : (
        <div className="watch-vault">
          <ChoiceMenu
            label={t("vault.title")}
            value={name}
            options={[
              { value: "", label: t("vault.new") },
              ...credentials.data.names.map((value) => ({
                value,
                label: value,
              })),
            ]}
            onChange={(value) => {
              clear();
              select(value);
            }}
          />
          {!name && (
            <input
              aria-label={t("vault.name")}
              placeholder={t("vault.name")}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
            />
          )}
          <SecretControl
            label={t("vault.token")}
            placeholder={t("vault.token")}
            value={token}
            onChange={(value) => {
              setToken(value);
              setConfirm(false);
            }}
          />
          {confirm && <p role="alert">{t("vault.warning")}</p>}
          <button
            className="ui-control"
            disabled={
              !/^[A-Za-z0-9._~+/-]+=*$/.test(token) ||
              (!name &&
                (!/^[A-Za-z0-9_-]{1,80}$/.test(draft) ||
                  credentials.data.names.includes(draft)))
            }
            onClick={() => (name && !confirm ? setConfirm(true) : save())}
          >
            {t(
              confirm
                ? "vault.confirm"
                : name
                  ? "vault.rotate"
                  : "vault.create",
            )}
          </button>
          {name && (
            <>
              <strong>{t("vault.access")}</strong>
              {credentials.data.grants
                .filter((g) => g.secret_id === name)
                .map((g) => {
                  const watch = watches.find((w) => w.id === g.watch_id);
                  return (
                    <div className="ui-record" key={g.watch_id}>
                      <div>
                        {watch?.title || g.watch_id} ·{" "}
                        {g.user_id || watch?.actor || g.scope}
                        <div className="ui-details">
                          {g.scope} · {g.hosts.join(", ")}
                        </div>
                        <div className="ui-details">
                          {t("vault.last")}{" "}
                          {g.last_used
                            ? new Date(g.last_used).toLocaleString()
                            : t("vault.never")}
                        </div>
                      </div>
                      <button
                        className="ui-quiet"
                        onClick={() => grant(g.watch_id, [])}
                      >
                        {t("vault.revoke")}
                      </button>
                    </div>
                  );
                })}
              <ChoiceMenu
                label={t("vault.watch")}
                value={id}
                onChange={(value) => {
                  setId(value);
                  setHosts(
                    credentials.data.grants
                      .find((g) => g.watch_id === value && g.secret_id === name)
                      ?.hosts.join(", ") || "",
                  );
                }}
                options={[
                  { value: "", label: t("vault.watch") },
                  ...watches
                    .filter(
                      (w) =>
                        !["cancelled", "expired", "fired"].includes(w.status),
                    )
                    .map((w) => ({
                      value: w.id,
                      label: w.title + " · " + w.scope + " · " + w.id,
                    })),
                ]}
              />
              <input
                aria-label={t("vault.hosts")}
                placeholder="api.example.com"
                value={hosts}
                onChange={(e) => setHosts(e.target.value)}
              />
              <p className="ui-details">{t("vault.help")}</p>
              <button
                className="ui-control"
                disabled={!selected || !allowed.length}
                onClick={() => grant(id, allowed)}
              >
                {t("vault.approve")}
              </button>
            </>
          )}
        </div>
      )}
    </ActionDialog>
  );
}
