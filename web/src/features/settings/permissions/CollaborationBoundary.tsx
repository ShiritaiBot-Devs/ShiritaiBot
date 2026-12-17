import { useState } from "react";
import { useTranslation } from "react-i18next";
import { sessionOptions } from "../../../components/SessionPicker";
import { useSessionDirectory } from "../../../hooks/useSessionDirectory";
import { isMainSession } from "../../../lib/sessions";
import type { ConfigPageProps } from "../../../pages/common";
import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { SettingRow } from "../../../ui/workspace";
import { SettingSection } from "../SettingsFields";
import "./permissions.css";

export function CollaborationBoundary({
  config,
  setConfig,
  id,
}: Pick<ConfigPageProps, "config" | "setConfig"> & { id: string }) {
  const { t } = useTranslation("permissions", { keyPrefix: "collaboration" });
  const legacy = config.policy.sessions[id];
  const boundaries = config.collaboration?.boundaries ?? {};
  const current = boundaries[id] ?? legacy?.collaboration ?? "inherit";
  return (
    <SettingRow label={t("boundary")} description={t("boundaryHint")}>
      <ChoiceMenu
        label={t("boundary")}
        value={current}
        options={(["inherit", "collaborative", "isolated"] as const).map(
          (value) => ({ value, label: t(value) }),
        )}
        onChange={(value) => {
          const next = { ...boundaries };
          if (value === "inherit") delete next[id];
          else next[id] = value;
          const policy = config.policy;
          setConfig({
            ...config,
            collaboration: { ...config.collaboration, boundaries: next },
            policy:
              legacy?.collaboration && legacy.collaboration !== "inherit"
                ? {
                    ...policy,
                    sessions: {
                      ...policy.sessions,
                      [id]: { ...legacy, collaboration: "inherit" },
                    },
                  }
                : policy,
          });
        }}
      />
    </SettingRow>
  );
}
export function SessionBoundaries(props: ConfigPageProps) {
  const { t } = useTranslation(["permissions", "approvals"]);
  const { directory, names } = useSessionDirectory(props.client);
  const [id, setId] = useState("web:owner");
  const ids = [
    "web:owner",
    id,
    ...directory.keys(),
    ...Object.keys(props.config.policy.sessions),
    ...Object.keys(props.config.collaboration?.boundaries ?? {}),
  ].filter(isMainSession);
  return (
    <SettingSection title={t("collaboration.boundaries")}>
      <SettingRow label={t("approvals:session")} description={names.get(id)}>
        <ChoiceMenu
          label={t("approvals:session")}
          value={id}
          onChange={setId}
          options={sessionOptions({ ids, directory, showOwner: false })}
        />
      </SettingRow>
      <CollaborationBoundary {...props} id={id} />
    </SettingSection>
  );
}
