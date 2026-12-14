import { Check, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { ApprovalGrantMode, ApprovalRecord } from "../../api/types";
import type { RefObject } from "react";
import { formatDateTime } from "../../lib/utils";
import { ToolCallIcon } from "./ToolCallIcon";

export function ApprovalBanner({
  approval,
  busy,
  onResolve,
  leaving = false,
  rootRef,
}: {
  approval: ApprovalRecord;
  busy: boolean;
  leaving?: boolean;
  rootRef?: RefObject<HTMLElement | null>;
  onResolve: (allow: boolean, grant?: ApprovalGrantMode) => void;
}) {
  const { t } = useTranslation("chat");
  const grantLabel = approval.grant_label || approval.tool;
  const quickLabel =
    approval.grant_prefix && approval.goal_id
      ? t("approval.allowGoal", { label: grantLabel })
      : t("approval.allowQuick", { label: grantLabel });
  // 与 IM 审批菜单一致：敏感/危险工具的「始终允许」带高危提醒
  const warning =
    approval.risk === "sensitive" || approval.risk === "dangerous"
      ? t("approval.dangerous")
      : "";
  const alwaysLabel = t("approval.allowAlways", {
    label: grantLabel,
    warning,
  });
  const preview =
    typeof approval.args.command === "string"
      ? approval.args.command
      : JSON.stringify(approval.args);
  return (
    <article
      className="thread-review"
      ref={rootRef}
      data-motion-state={leaving ? "closed" : "open"}
      inert={leaving}
      aria-label={t("approval.needsYou", { id: approval.id })}
    >
      <details>
        <summary>
          <ToolCallIcon name={approval.tool} />
          <strong>{approval.tool}</strong>
          <code title={preview}>{preview}</code>
        </summary>
        <div className="grid gap-2 py-2">
          <small>
            {approval.scope} ·{" "}
            {t("approval.validUntil", {
              time: formatDateTime(approval.expires),
            })}
          </small>
          {approval.reason && <span>{approval.reason}</span>}
          <pre>{JSON.stringify(approval.args, null, 2)}</pre>
        </div>
      </details>
      <div className="thread-review-actions">
        <button type="button" onClick={() => onResolve(false)} disabled={busy}>
          <X size={14} />
          {t("approval.deny")}
        </button>
        <button
          type="button"
          className="primary"
          onClick={() => onResolve(true, "once")}
          disabled={busy}
        >
          <Check size={14} />
          {t("approval.allowOnce")}
        </button>
        {approval.can_grant && (
          <>
            <button
              type="button"
              onClick={() => onResolve(true, "quick")}
              disabled={busy}
            >
              {quickLabel}
            </button>
            <button
              type="button"
              onClick={() => onResolve(true, "always")}
              disabled={busy}
            >
              {alwaysLabel}
            </button>
          </>
        )}
      </div>
    </article>
  );
}
