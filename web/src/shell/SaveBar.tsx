import { useTranslation } from "react-i18next";
import { AnimatedItems } from "../ui/AnimatedItems";
const saveAction = [{ id: "save" }];

export function SaveBar({
  busy,
  visible,
  onDiscard,
  onSave,
}: {
  busy: boolean;
  visible: boolean;
  onDiscard: () => void;
  onSave: () => void;
}) {
  const { t } = useTranslation("common");
  return (
    <AnimatedItems items={visible ? saveAction : []}>
      {(_, leaving, ref) => (
        <section
          ref={ref}
          inert={leaving}
          data-motion-state={leaving ? "closed" : "open"}
          className="studio-save"
          aria-label={t("saveBar.region")}
        >
          <span>{t("saveBar.message")}</span>
          <button className="ui-quiet" disabled={busy} onClick={onDiscard}>
            {t("saveBar.discard")}
          </button>
          <button
            className="primary ui-control"
            disabled={busy}
            onClick={onSave}
          >
            {t("saveBar.save")}
          </button>
        </section>
      )}
    </AnimatedItems>
  );
}
