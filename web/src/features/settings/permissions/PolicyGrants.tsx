import { useTranslation } from "react-i18next";
import { TimerReset, Trash2 } from "lucide-react";
import type { ApiClient } from "../../../api/client";
import type { PolicyTarget } from "../../../hooks/usePolicyTarget";
import { useGrants } from "../../../hooks/useGrants";
import { ruleCondition } from "../../../lib/permissions";
import { IconButton } from "../../../ui/workspace";
import { SectionHeader } from "../../../ui/primitives";

/** 展示当前编辑目标的细粒度规则，以及会话内仍有效的临时租约。 */
export function PolicyGrants({
  state,
  client,
}: {
  state: PolicyTarget;
  client: ApiClient;
}) {
  const { t } = useTranslation(["approvals", "permissions", "common"]);
  const { profile, target, session, removeRule } = state;
  const rules = profile.rules ?? [];
  const grants = useGrants(client, target === "session" ? session : undefined);
  return (
    <section className="policy-grants">
      <SectionHeader title={t("rules.title")} />
      <p className="policy-grants-hint">{t("rules.hint")}</p>
      <h3>{t("rules.rulesTitle")}</h3>
      {rules.length ? (
        <ul className="policy-grant-list">
          {rules.map((rule) => (
            <li className="ui-record" key={rule.id}>
              <div className="policy-grant-info">
                <div className="policy-grant-name-row">
                  <span
                    className="policy-pill"
                    data-tone={rule.effect === "deny" ? "danger" : "accent"}
                  >
                    {t(`permissions:short.${rule.effect}`)}
                  </span>
                  <strong>{rule.id}</strong>
                </div>
                <small>{ruleCondition(rule)}</small>
                {rule.note && <small>{rule.note}</small>}
              </div>
              <IconButton
                className="work-danger"
                label={t("rules.remove", { id: rule.id })}
                onClick={() => removeRule(rule.id)}
              >
                <Trash2 size={15} aria-hidden="true" />
              </IconButton>
            </li>
          ))}
        </ul>
      ) : (
        <p className="policy-grant-empty">{t("rules.emptyRules")}</p>
      )}
      <h3>{t("rules.leasesTitle")}</h3>
      {grants.query.error && (
        <p className="policy-grant-empty" role="alert">
          {t("rules.failed", { error: grants.query.error.message })}
        </p>
      )}
      {grants.leases.length ? (
        <ul className="policy-grant-list">
          {grants.leases.map((lease) => (
            <li className="ui-record" key={lease.id}>
              <div className="policy-grant-info">
                <div className="policy-grant-name-row">
                  <span className="policy-pill" data-tone="accent">
                    {t(`rules.scope.${lease.scope_kind}`)}
                  </span>
                  <strong>{lease.label}</strong>
                  <span className="policy-pill">
                    {t("rules.remaining", {
                      seconds: lease.remaining_seconds,
                    })}
                  </span>
                </div>
                <small>
                  {lease.action_prefix || lease.tool || lease.category}
                  {lease.scope ? ` · ${lease.scope}` : ""}
                </small>
              </div>
              <IconButton
                label={t("rules.revoke", { label: lease.label })}
                disabled={grants.revoke.isPending}
                onClick={() =>
                  grants.revoke.mutate({ key: lease.id, scope: lease.scope })
                }
              >
                <TimerReset size={15} aria-hidden="true" />
              </IconButton>
            </li>
          ))}
        </ul>
      ) : (
        !grants.query.error && (
          <p className="policy-grant-empty">{t("rules.emptyLeases")}</p>
        )
      )}
      {grants.revoke.error && (
        <p className="policy-grant-empty" role="alert">
          {t("rules.revokeFailed", { error: grants.revoke.error.message })}
        </p>
      )}
    </section>
  );
}
