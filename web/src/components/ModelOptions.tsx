import type { ModelConfig } from "../api/types";
import { configuredModelName, groupModels } from "../lib/models";
import i18n from "../i18n";

export function modelOptions(models: ModelConfig[]) {
  return [...groupModels(models)].flatMap(([provider, group]) =>
    group.map((model) => ({
      group: provider || i18n.t("unknownProvider"),
      value: model.id,
      label: group.some((item) => item !== model && item.model === model.model)
        ? i18n.t("withDetail", {
            label: configuredModelName(model),
            detail: model.id,
          })
        : configuredModelName(model),
    })),
  );
}
