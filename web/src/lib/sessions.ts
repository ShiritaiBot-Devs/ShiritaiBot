import type { AdapterConfig, DirectUser, TurnRecord } from "../api/types";
import { accessInstanceKey } from "./access";
import i18n from "../i18n";
import { dateFormat } from "./utils";

export function isMainSession(value: string): boolean {
  return /^(?:web:[^:\s]{1,128}|sess:[0-9A-HJKMNP-TV-Z]{26}|(?:group|private):[A-Za-z0-9_-]{1,64}:[^:\s]{1,256})$/.test(
    value,
  );
}

export type SessionGroupKey =
  | "pinned"
  | "local"
  | "private"
  | "group"
  | "feishu-private"
  | "feishu-group"
  | "unresolved"
  | "background";

export interface SessionItem {
  id: string;
  title: string;
  pinned?: boolean;
  workspace?: string | null;
  user?: { id: string; label: string };
  channel?: string;
  number?: number;
}

export interface SessionGroup {
  key: SessionGroupKey;
  label: string;
  items: SessionItem[];
}

const GROUP_ORDER: SessionGroupKey[] = [
  "pinned",
  "local",
  "private",
  "group",
  "feishu-private",
  "feishu-group",
  "unresolved",
  "background",
];

const GROUP_LABELS: Record<SessionGroupKey, string> = {
  get pinned() {
    return i18n.t("sessions:groups.pinned");
  },
  get local() {
    return i18n.t("sessions:groups.local");
  },
  get private() {
    return i18n.t("sessions:groups.private");
  },
  get group() {
    return i18n.t("sessions:groups.group");
  },
  get "feishu-private"() {
    return i18n.t("sessions:groups.feishuPrivate");
  },
  get "feishu-group"() {
    return i18n.t("sessions:groups.feishuGroup");
  },
  get unresolved() {
    return i18n.t("sessions:groups.unresolved");
  },
  get background() {
    return i18n.t("sessions:groups.background");
  },
};

const QQ_OFFICIAL_SESSION =
  /^(private|group):[^:]+:qqofficial\.[0-9]+\/([A-Za-z0-9_-]+)$/;

const FEISHU_SESSION =
  /^(private|group):[^:]+:(feishu|lark)\.cli_[A-Za-z0-9]+\/((?:ou|oc)_[A-Za-z0-9]+)$/;

export function adapterSessionId(
  adapter: AdapterConfig,
  kind: "private" | "group",
  target: string,
): string {
  const key = accessInstanceKey(adapter);
  return `${kind}:${key}${key === adapter.id ? ":" : "/"}${target}`;
}

export function sessionRole(id: string): SessionGroupKey {
  const feishu = FEISHU_SESSION.exec(id);
  if (feishu)
    return feishu[1] === "private" ? "feishu-private" : "feishu-group";
  if (id.startsWith("private:")) return "private";
  if (id.startsWith("sess:")) return "unresolved";
  if (id.startsWith("group:")) return "group";
  if (id.startsWith("background:")) return "background";
  return "local";
}

function clock(timestamp: number): string {
  const parts = dateFormat({
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(new Date(timestamp));
  const at = (type: string) =>
    parts.find((part) => part.type === type)?.value ?? "";
  return `${at("month")}-${at("day")} ${at("hour")}:${at("minute")}`;
}

function day(timestamp: number): string {
  const parts = dateFormat({
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date(timestamp));
  const at = (type: string) =>
    parts.find((part) => part.type === type)?.value ?? "";
  return `${at("month")}-${at("day")}`;
}

export function sessionTitle(id: string): string {
  if (id === "web:owner") return i18n.t("sessions:defaultChat");
  if (id.startsWith("sess:"))
    return i18n.t("sessions:unknownChat", { id: id.slice(-6) });
  if (id.startsWith("web:")) {
    const rest = id.slice(4);
    if (/^\d+$/.test(rest) && Number.isFinite(new Date(Number(rest)).getTime()))
      return i18n.t("sessions:chat", { name: clock(Number(rest)) });
    return i18n.t("sessions:chat", { name: rest });
  }
  const feishu = FEISHU_SESSION.exec(id);
  if (feishu) {
    const platform = feishu[2] === "lark" ? "Lark" : i18n.t("sessions:feishu");
    return i18n.t(
      feishu[1] === "private"
        ? "sessions:platformPrivate"
        : "sessions:platformGroup",
      { platform, id: feishu[3] },
    );
  }
  const official = QQ_OFFICIAL_SESSION.exec(id);
  if (official)
    return i18n.t(
      official[1] === "private"
        ? "sessions:qqOfficialPrivate"
        : "sessions:qqOfficialGroup",
      { id: official[2] },
    );
  const private_ = /^private:[^:]+:([^:]+)$/.exec(id);
  if (private_) return `QQ ${private_[1]}`;
  const group = /^group:[^:]+:([^:]+)$/.exec(id);
  if (group) return i18n.t("sessions:group", { id: group[1] });
  const background = /^background:proactive:([^:]+)$/.exec(id);
  if (background)
    return i18n.t("sessions:background", { id: background[1].slice(0, 6) });
  return id;
}

export function directSessionItem(
  user: DirectUser,
  session: DirectUser["sessions"][number],
): SessionItem {
  const channel = session.channel_ref;
  const identity = user.identities.find((row) => row.channel_ref === channel);
  const label =
    identity?.nickname_cache?.trim() ||
    user.display_name?.trim() ||
    identity?.platform_user_id ||
    sessionTitle(channel);
  const title =
    session.title.trim() ||
    i18n.t("adapters:dm.untitled", { number: session.number });
  return {
    id: session.id,
    title: session.active
      ? `${title} · ${i18n.t("adapters:dm.active")}`
      : title,
    channel,
    number: session.number,
    user: { id: user.id, label },
  };
}

export function sessionOwner(item: SessionItem): string | undefined {
  if (!item.user || !item.channel) return;
  const platform = sessionTitle(item.channel);
  const { label } = item.user;
  return platform === label || platform.endsWith(" " + label)
    ? platform
    : `${label} · ${platform}`;
}

export function relativeTime(at: number, now: number = Date.now()): string {
  if (!at) return "";
  const elapsed = now - at;
  if (elapsed < 60_000) return i18n.t("sessions:justNow");
  if (elapsed < 3_600_000)
    return i18n.t("sessions:minutesAgo", {
      count: Math.floor(elapsed / 60_000),
    });
  if (elapsed < 86_400_000)
    return i18n.t("sessions:hoursAgo", {
      count: Math.floor(elapsed / 3_600_000),
    });
  return day(at);
}

function turnTime(turn: TurnRecord): number {
  const parsed = Date.parse(turn.started ?? turn.finished ?? "");
  return Number.isNaN(parsed) ? 0 : parsed;
}

export function sessionActivity(turns: TurnRecord[]): Record<string, number> {
  const activity: Record<string, number> = {};
  for (const turn of turns) {
    if (!turn.scope) continue;
    const time = turnTime(turn);
    if (!(turn.scope in activity) || time > activity[turn.scope]) {
      activity[turn.scope] = time;
    }
  }
  return activity;
}

export function runningSessions(turns: TurnRecord[]): Set<string> {
  const running = new Set<string>();
  for (const turn of turns) {
    if (
      turn.scope &&
      ["running", "wrapping_up", "evaluating"].includes(turn.status ?? "")
    )
      running.add(turn.scope);
  }
  return running;
}

export function latestTurnStatus(
  turns: TurnRecord[],
  session: string,
): string | null {
  let latest: TurnRecord | null = null;
  for (const turn of turns) {
    if (turn.scope !== session) continue;
    if (!latest || turnTime(turn) >= turnTime(latest)) latest = turn;
  }
  return latest ? latest.status : null;
}

export function sessionGroups(
  ids: string[],
  activity: Record<string, number>,
  directory?: ReadonlyMap<string, SessionItem>,
): SessionGroup[] {
  const buckets = new Map<SessionGroupKey, SessionItem[]>();
  for (const id of ids) {
    const chat = directory?.get(id);
    const key = chat?.pinned ? "pinned" : sessionRole(chat?.channel ?? id);
    const items = buckets.get(key) ?? [];
    items.push(
      chat ?? {
        id,
        title:
          directory && id.startsWith("web:")
            ? i18n.t("sessions:newChat")
            : sessionTitle(id),
      },
    );
    buckets.set(key, items);
  }
  const groups: SessionGroup[] = [];
  for (const key of GROUP_ORDER) {
    const items = buckets.get(key);
    if (!items || items.length === 0) continue;
    items.sort((a, b) => {
      const diff = (activity[b.id] ?? 0) - (activity[a.id] ?? 0);
      return diff !== 0 ? diff : a.id.localeCompare(b.id);
    });
    groups.push({ key, label: GROUP_LABELS[key], items });
  }
  return groups;
}
