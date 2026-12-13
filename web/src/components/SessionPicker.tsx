import { SettingRow, useModernWorkspace } from "../ui/workspace";
import { useQuery } from "@tanstack/react-query";
import { useId } from "react";
import type { ApiClient } from "../api/client";
import type { Settings } from "../api/types";
import { accessRules } from "../lib/access";
import {
  adapterSessionId,
  isMainSession,
  sessionGroups,
} from "../lib/sessions";
import i18n from "../i18n";

export function SessionOptions({
  ids,
  titles,
}: {
  ids: string[];
  titles?: ReadonlyMap<string, string>;
}) {
  return sessionGroups([...new Set(ids)], {}).map((group) => (
    <optgroup key={group.key} label={group.label}>
      {group.items.map(({ id, title }) => (
        <option key={id} value={id} title={id}>
          {titles?.get(id) ?? title}
        </option>
      ))}
    </optgroup>
  ));
}

export function SessionPicker({
  client,
  config,
  suggestions,
  session,
  onChange,
  onReset,
  titles,
}: {
  client: ApiClient;
  config: Pick<Settings, "adapters" | "access">;
  suggestions: string[];
  session: string;
  onChange: (session: string) => void;
  onReset?: () => void;
  titles?: ReadonlyMap<string, string>;
}) {
  const id = useId();
  const modern = useModernWorkspace();
  const observed = useQuery({
    queryKey: ["records", "session"],
    queryFn: () => client.records("session"),
  });
  const configured = config.adapters.flatMap((adapter) => {
    const rules = accessRules(config, adapter);
    return [
      ...[adapter.owner_id, ...rules.friends]
        .filter(Boolean)
        .map((target) => adapterSessionId(adapter, "private", target)),
      ...rules.groups.map((target) =>
        adapterSessionId(adapter, "group", target),
      ),
    ];
  });
  const sessions = [
    "web:owner",
    session,
    ...suggestions,
    ...(titles?.keys() ?? []),
    ...configured,
    ...(observed.data ?? [])
      .filter((row) => !row.background)
      .map((row) => row.id),
  ].filter(isMainSession);

  const controls = (
    <div className="inline">
      <select
        id={id}
        aria-label={i18n.t("common:sessionPicker.session")}
        value={session}
        onChange={(event) => onChange(event.target.value)}
      >
        <SessionOptions ids={sessions} titles={titles} />
      </select>
      {onReset && (
        <button type="button" onClick={onReset}>
          {i18n.t("common:sessionPicker.reset")}
        </button>
      )}
    </div>
  );
  return modern ? (
    <SettingRow label={i18n.t("common:sessionPicker.session")}>
      {controls}
    </SettingRow>
  ) : (
    <div className="field">
      <label className="field-name" htmlFor={id}>
        {i18n.t("common:sessionPicker.session")}
      </label>
      {controls}
    </div>
  );
}
