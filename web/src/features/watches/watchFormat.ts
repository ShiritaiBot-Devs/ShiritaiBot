import type { TFunction } from "i18next";
import type { WatchRecord } from "../../api/client";
import { sessionTitle } from "../../lib/sessions";

const QQ_OFFICIAL_SESSION =
  /^(private|group):[^:]+:qqofficial\.[0-9]+\/([A-Za-z0-9_-]+)$/;
const FEISHU_SESSION =
  /^(private|group):[^:]+:(feishu|lark)\.cli_[A-Za-z0-9]+\/((?:ou|oc)_[A-Za-z0-9]+)$/;
const PRIVATE_SESSION = /^private:[^:]+:([^:]+)$/;
const GROUP_SESSION = /^group:[^:]+:([^:]+)$/;
const BACKGROUND_SESSION = /^background:proactive:([^:]+)$/;

export interface FormattedScope {
  kind: "group" | "private" | "web" | "background" | "other";
  badge: string;
  label: string;
  full: string;
}

export function formatWatchScope(
  scope: string,
  names: ReadonlyMap<string, string>,
  t: TFunction<"watches">,
): FormattedScope {
  const customName = names.get(scope);

  if (scope.startsWith("web:")) {
    const badge = t("scopeTypes.web");
    const label = customName || sessionTitle(scope);
    return { kind: "web", badge, label, full: `${badge} · ${label}` };
  }

  const feishu = FEISHU_SESSION.exec(scope);
  if (feishu) {
    const isPrivate = feishu[1] === "private";
    const isLark = feishu[2] === "lark";
    const badge = t(
      isLark
        ? isPrivate
          ? "scopeTypes.larkPrivate"
          : "scopeTypes.larkGroup"
        : isPrivate
          ? "scopeTypes.feishuPrivate"
          : "scopeTypes.feishuGroup",
    );
    const label = customName || feishu[3];
    return {
      kind: isPrivate ? "private" : "group",
      badge,
      label,
      full: `${badge} · ${label}`,
    };
  }

  const official = QQ_OFFICIAL_SESSION.exec(scope);
  if (official) {
    const isPrivate = official[1] === "private";
    const badge = t(
      isPrivate ? "scopeTypes.qqOfficialPrivate" : "scopeTypes.qqOfficialGroup",
    );
    const label = customName || official[2];
    return {
      kind: isPrivate ? "private" : "group",
      badge,
      label,
      full: `${badge} · ${label}`,
    };
  }

  const priv = PRIVATE_SESSION.exec(scope);
  if (priv) {
    const badge = t("scopeTypes.qqPrivate");
    const label = customName || priv[1];
    return { kind: "private", badge, label, full: `${badge} · ${label}` };
  }

  const grp = GROUP_SESSION.exec(scope);
  if (grp) {
    const badge = t("scopeTypes.qqGroup");
    const label = customName || grp[1];
    return { kind: "group", badge, label, full: `${badge} · ${label}` };
  }

  const bg = BACKGROUND_SESSION.exec(scope);
  if (bg) {
    const badge = t("scopeTypes.background");
    const label = bg[1].slice(0, 6);
    return { kind: "background", badge, label, full: `${badge} · ${label}` };
  }

  return {
    kind: "other",
    badge: "",
    label: customName || scope,
    full: customName || scope,
  };
}

export function formatDuration(
  seconds: number,
  t: TFunction<"watches">,
): string {
  if (seconds >= 86400 && seconds % 86400 === 0) {
    return t("details.duration.days", { count: seconds / 86400 });
  }
  if (seconds >= 3600 && seconds % 3600 === 0) {
    return t("details.duration.hours", { count: seconds / 3600 });
  }
  if (seconds >= 60 && seconds % 60 === 0) {
    return t("details.duration.minutes", { count: seconds / 60 });
  }
  return t("details.duration.seconds", { count: seconds });
}

export function formatProbeType(type: string, t: TFunction<"watches">): string {
  if (type.startsWith("plugin:")) {
    return t("probeTypes.plugin", { name: type.slice("plugin:".length) });
  }
  const known = [
    "http",
    "process",
    "file",
    "command",
    "tool",
    "event",
    "webhook",
  ] as const;
  if ((known as readonly string[]).includes(type)) {
    return t(`probeTypes.${type as (typeof known)[number]}`);
  }
  return type;
}

export function formatProbeSummary(probe: WatchRecord["probe"]): string {
  const p = probe.params ?? {};
  switch (probe.type) {
    case "http": {
      const method = typeof p.method === "string" ? p.method : "GET";
      const url = typeof p.url === "string" ? p.url : "";
      return url ? `${method} ${url}` : "";
    }
    case "file": {
      const path = typeof p.path === "string" ? p.path : "";
      const mode = typeof p.mode === "string" ? ` (${p.mode})` : "";
      return path ? `${path}${mode}` : "";
    }
    case "process": {
      if (typeof p.name === "string") return p.name;
      if (typeof p.pid === "number") return `PID ${p.pid}`;
      return "";
    }
    case "command":
      return typeof p.command === "string" ? p.command : "";
    case "tool":
      return typeof p.tool_name === "string" ? p.tool_name : "";
    case "event": {
      const parts = [p.source, p.kind, p.sender_id].filter(
        (v): v is string => typeof v === "string" && v.length > 0,
      );
      return parts.join(" · ");
    }
    default:
      return "";
  }
}

export function formatProbeParams(
  probe: WatchRecord["probe"],
  t: TFunction<"watches">,
): { label: string; value: string }[] {
  const params = probe.params ?? {};
  const entries = Object.entries(params).filter(
    ([, v]) => v !== null && v !== undefined && v !== "",
  );
  return entries.map(([key, val]) => {
    const label = t(`details.paramLabels.${key}` as never, {
      defaultValue: key,
    }) as string;
    let value: string;
    if (key === "timeout" && typeof val === "number") {
      value = formatDuration(val, t);
    } else if (typeof val === "object") {
      const pairs = Object.entries(val as Record<string, unknown>);
      value =
        pairs.length === 0
          ? "—"
          : pairs
              .map(([k, v]) =>
                typeof v === "string"
                  ? `${k}: ${v}`
                  : `${k}: ${JSON.stringify(v)}`,
              )
              .join(", ");
    } else {
      value = String(val);
    }
    return { label, value };
  });
}

export function formatSchedule(
  row: WatchRecord,
  t: TFunction<"watches">,
): string {
  const isPush =
    row.probe.type === "event" ||
    row.probe.type === "webhook" ||
    (!row.schedule?.cron && !row.schedule?.interval && !row.min_interval);
  if (isPush) return t("details.pushMode");
  if (row.schedule?.cron) {
    return t("details.cronSchedule", {
      cron: row.schedule.cron,
      timezone: row.schedule.timezone || "Asia/Shanghai",
    });
  }
  const interval = row.schedule?.interval || row.min_interval;
  if (interval) {
    return t("details.everyInterval", {
      duration: formatDuration(interval, t),
    });
  }
  return t("details.pushMode");
}

export function formatPolicy(
  row: WatchRecord,
  t: TFunction<"watches">,
): string {
  const parts: string[] = [];
  parts.push(
    row.repeat === "every" ? t("details.repeatEvery") : t("details.repeatOnce"),
  );
  if (row.cooldown && row.cooldown > 0) {
    parts.push(
      t("details.cooldown", { duration: formatDuration(row.cooldown, t) }),
    );
  }
  if (row.max_fires) {
    parts.push(t("details.maxFires", { count: row.max_fires }));
  }
  if (row.fire_on_initial) {
    parts.push(t("details.fireOnInitial"));
  }
  return parts.join(" · ");
}

export function formatNotification(
  row: WatchRecord,
  t: TFunction<"watches">,
): string {
  const notify =
    row.notify === "judge"
      ? t("details.notifyJudge")
      : t("details.notifyAlways");
  const urgency = t(`details.urgency.${row.urgency ?? "normal"}` as const);
  return `${notify} · ${urgency}`;
}

export function watchStatusTone(
  status: WatchRecord["status"],
): "success" | "warning" | "danger" | "muted" {
  switch (status) {
    case "active":
      return "success";
    case "paused":
      return "warning";
    case "error":
      return "danger";
    default:
      return "muted";
  }
}
