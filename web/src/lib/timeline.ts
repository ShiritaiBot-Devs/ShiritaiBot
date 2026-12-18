import type { HistoryMessage, ToolCall } from "../api/types";

export function messageText(message: HistoryMessage) {
  if (message.role !== "user") return message.content ?? "";
  return (
    message._display_content ??
    message._original_content ??
    message.content?.split("\n<context")[0] ??
    ""
  );
}

export function messageCopyText(message: HistoryMessage) {
  const text = messageText(message);
  const media = message._media;
  // Plugin content normally already contains the caption and localized media line.
  if (media) {
    const caption =
      media.caption?.trim() && !text.includes(media.caption)
        ? media.caption
        : "";
    return [caption, text, !text.includes(media.name) && media.name]
      .filter(Boolean)
      .join("\n");
  }
  return [text, ...(message._attachments ?? []).map((file) => file.name)]
    .filter(Boolean)
    .join("\n");
}

export interface ToolItem {
  call: ToolCall;
  result?: HistoryMessage;
}

export type TimelineEntry =
  | { kind: "user"; message: HistoryMessage }
  | { kind: "assistant"; message: HistoryMessage; steps?: TimelineEntry[] }
  | { kind: "tools"; items: ToolItem[]; seq?: number };

function displayedCall(call: ToolCall): ToolCall {
  if (call.function.name !== "tool_call") return call;
  try {
    const target = JSON.parse(call.function.arguments);
    if (typeof target?.name !== "string") return call;
    const args = target.arguments ?? {};
    return {
      ...call,
      function: {
        name: target.name,
        arguments: typeof args === "string" ? args : JSON.stringify(args),
      },
    };
  } catch {
    return call;
  }
}

export function buildTimeline(history: HistoryMessage[]): TimelineEntry[] {
  const entries: TimelineEntry[] = [];
  let turn: string | undefined;
  let start = 0;
  for (const message of history) {
    if (message._turn_id !== turn) {
      turn = message._turn_id;
      start = entries.length;
    }
    if (message.role === "user") {
      entries.push({ kind: "user", message });
      start = entries.length;
      continue;
    }
    const last = entries.length > start ? entries.at(-1) : undefined;
    if (message.role === "assistant") {
      if (message.content?.trim() || message._media) {
        // A cancelled turn may have elapsed time on a tool request, with no final reply.
        const final =
          message._elapsed_seconds !== undefined && !message.tool_calls?.length;
        const steps =
          final &&
          !message._help_image &&
          !message._media &&
          !message._proactive_trace
            ? entries.splice(start)
            : undefined;
        entries.push({ kind: "assistant", message, steps });
        if (
          message._elapsed_seconds !== undefined ||
          message._help_image ||
          message._media ||
          message._proactive_trace
        )
          start = entries.length;
      }
      if (!message.tool_calls?.length) continue;
      const items = message.tool_calls.map((call) => ({
        call: displayedCall(call),
      }));
      if (last?.kind === "tools" && !message.content?.trim()) {
        last.items.push(...items);
      } else {
        entries.push({ kind: "tools", items, seq: message._seq });
      }
      continue;
    }
    if (message.role === "tool") {
      if (last?.kind !== "tools" || !message.tool_call_id) continue;
      const item = last.items.find(
        (candidate) =>
          candidate.call.id === message.tool_call_id && !candidate.result,
      );
      if (item) item.result = message;
    }
  }
  return entries;
}

export function toolFailure(result: HistoryMessage | undefined): boolean {
  if (!result) return false;
  try {
    const parsed: unknown = JSON.parse(result.content ?? "");
    return (
      typeof parsed === "object" &&
      parsed !== null &&
      !Array.isArray(parsed) &&
      "error" in parsed
    );
  } catch {
    return false;
  }
}

export function toolSummary(items: ToolItem[]): {
  count: number;
  names: string;
} {
  const counts = new Map<string, number>();
  for (const item of items) {
    const name = item.call.function.name;
    counts.set(name, (counts.get(name) ?? 0) + 1);
  }
  const names = [...counts]
    .map(([name, count]) => (count > 1 ? `${name} ×${count}` : name))
    .join(", ");
  return { count: items.length, names };
}
