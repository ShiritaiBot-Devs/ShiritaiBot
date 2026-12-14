import { ChoiceMenu } from "../ui/ChoiceMenu";
import { IconButton, SettingRow, useModernWorkspace } from "../ui/workspace";
import { RotateCcw } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useId } from "react";
import type { ApiClient } from "../api/client";
import type { Settings } from "../api/types";
import { accessRules } from "../lib/access";
import { useSessionDirectory } from "../hooks/useSessionDirectory";
import {
  adapterSessionId,
  isMainSession,
  sessionGroups,
  sessionOwner,
  sessionTitle,
  type SessionItem,
} from "../lib/sessions";
import i18n from "../i18n";

export function sessionOptions({
  ids,
  directory,
  showOwner = true,
}: {
  ids: string[];
  directory: ReadonlyMap<string, SessionItem>;
  showOwner?: boolean;
}) {
  const items = new Map(
    [...new Set(ids)].map((id) => [
      id,
      directory.get(id) ?? { id, title: sessionTitle(id) },
    ]),
  );
  // Keep the existing platform and owner grouping.
  return sessionGroups([...items.keys()], {}, items).flatMap((group) => {
    const buckets = new Map<string, SessionItem[]>();
    for (const item of group.items) {
      const key = item.channel ?? group.key;
      const rows = buckets.get(key) ?? [];
      rows.push(item);
      buckets.set(key, rows);
    }
    return [...buckets.values()].flatMap((rows) => {
      const owner = sessionOwner(rows[0]);
      if (owner) rows.sort((a, b) => (a.number ?? 0) - (b.number ?? 0));
      const counts = new Map<string, number>();
      for (const row of rows)
        counts.set(row.title, (counts.get(row.title) ?? 0) + 1);
      return rows.map(({ id, title, number }) => ({
        value: id,
        title: id,
        group: owner ?? group.label,
        label:
          (number && counts.get(title)! > 1 ? `${title} · #${number}` : title) +
          (owner && showOwner ? ` · ${owner}` : ""),
      }));
    });
  });
}

export function SessionPicker({
  client,
  config,
  suggestions,
  session,
  onChange,
  onReset,
}: {
  client: ApiClient;
  config: Pick<Settings, "adapters" | "access">;
  suggestions: string[];
  session: string;
  onChange: (session: string) => void;
  onReset?: () => void;
}) {
  const id = useId();
  const modern = useModernWorkspace();
  const { directory, names, error } = useSessionDirectory(client);
  const selected = directory.get(session);
  const owner = selected && sessionOwner(selected);
  const label = i18n.t("common:sessionPicker.session");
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
    ...directory.keys(),
    ...configured,
    ...(observed.data ?? [])
      .filter((row) => !row.background)
      .map((row) => row.id),
  ].filter(isMainSession);

  const controls = (
    <div className={modern ? "flex min-w-0 items-center gap-1" : "inline"}>
      <ChoiceMenu
        id={id}
        className={modern ? "min-w-0 flex-1" : undefined}
        title={names.get(session) ?? sessionTitle(session)}
        label={label}
        value={session}
        onChange={onChange}
        options={sessionOptions({ ids: sessions, directory, showOwner: false })}
      />
      {onReset && (
        <IconButton
          label={i18n.t("common:sessionPicker.reset")}
          onClick={onReset}
        >
          <RotateCcw size={14} />
        </IconButton>
      )}
    </div>
  );
  const failure = error ?? observed.error;
  return (
    <>
      {modern ? (
        <SettingRow label={owner ? `${label} · ${owner}` : label} wide>
          {controls}
        </SettingRow>
      ) : (
        <div className="field">
          <label className="field-name" htmlFor={id}>
            {label}
          </label>
          {owner && <small>{owner}</small>}
          {controls}
        </div>
      )}
      {failure && <p role="alert">{failure.message}</p>}
    </>
  );
}
