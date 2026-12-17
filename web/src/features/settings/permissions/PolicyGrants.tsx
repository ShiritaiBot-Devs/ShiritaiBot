import { useTranslation } from "react-i18next";
import { Trash2 } from "lucide-react";
import type { PolicyTarget } from "../../../hooks/usePolicyTarget";
import { ruleCondition } from "../../../lib/permissions";
import { IconButton } from "../../../ui/workspace";
import { SectionHeader } from "../../../ui/primitives";

export function PolicyGrants({ state }: { state: PolicyTarget }) {
  const { t } = useTranslation(["approvals", "permissions", "common"]);
  const { profile, removeRule } = state;
  const rules = profile.rules ?? [];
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
    </section>
  );
}
