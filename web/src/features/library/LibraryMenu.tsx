import { useTranslation } from "react-i18next";
import { useWorkspaceDraft } from "../../providers/ConfigDraftProvider";
import { useNotice } from "../../hooks/useNotice";
import { ChoiceMenu } from "../../ui/ChoiceMenu";
import { LibraryCreateDialog, type LibraryKind } from "./LibraryCreateDialog";

export function LibraryMenu({
  kind,
  ...props
}: {
  kind: LibraryKind;
  label: string;
  value: string;
  options: { value: string; label: string }[];
  onChange: (id: string) => void;
}) {
  const { t } = useTranslation(["memory", "knowledge", "shell", "common"]);
  const { saved, dirty, saveLibrary } = useWorkspaceDraft();
  const { warn } = useNotice();
  if (!saved) return <ChoiceMenu {...props} />;
  return (
    <LibraryCreateDialog
      kind={kind}
      config={saved.settings}
      menu={(open, triggerId) => (
        <ChoiceMenu
          {...props}
          id={triggerId}
          action={{
            label:
              kind === "memory"
                ? t("custom.create")
                : t("knowledge:libraries.create"),
            onSelect: () => (dirty ? warn(t("shell:config.unsaved")) : open()),
          }}
        />
      )}
      onCreate={async (settings, id) => {
        const result = await saveLibrary(settings);
        if (!result) throw new Error(t("shell:config.unsaved"));
        if (result.warnings?.length)
          warn(
            t("shell:config.savedWithWarnings", {
              warnings: result.warnings.join(t("common:listSeparator")),
            }),
          );
        props.onChange(id);
      }}
    />
  );
}
