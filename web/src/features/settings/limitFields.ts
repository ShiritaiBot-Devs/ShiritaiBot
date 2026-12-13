import type { RuntimeLimits, WatchConfig } from "../../api/types";
import type { FieldSpec } from "../../config/schema";

type Key =
  | keyof RuntimeLimits
  | keyof Pick<
      WatchConfig,
      | "max_active_per_session"
      | "max_active_total"
      | "concurrency"
      | "max_errors"
      | "max_l2_calls_per_day"
      | "script_timeout_ms"
      | "script_max_steps"
      | "max_state_bytes"
    >;

function number(key: Key, min = 1, max?: number): FieldSpec {
  const path = "fields:runtimeLimits." + key;
  return {
    key,
    kind: "number",
    min,
    max,
    step: 1,
    label: path + ".label",
    help: [
      "web_attachments",
      "web_attachment_mb",
      "memory_search_results",
      "knowledge_search_results",
      "directory_entries",
    ].includes(key)
      ? undefined
      : path + ".help",
  };
}

export const limitTabs = ["tasks", "chat", "retrieval", "watch"] as const;
export const limitSections = {
  tasks: {
    agents: [number("subagent_concurrency"), number("subagent_capacity")],
    execution: [
      number("session_queue"),
      number("goal_continuations"),
      number("tool_repeats"),
      number("tool_timeout_seconds"),
    ],
    routines: [number("routine_retention_days"), number("routine_batch_size")],
  },
  chat: {
    web: [
      number("web_history"),
      number("web_attachments"),
      number("web_attachment_mb"),
    ],
    group: [number("group_messages")],
  },
  retrieval: {
    memory: [
      number("short_term_days"),
      number("short_term_candidates"),
      number("memory_search_results"),
    ],
    files: [number("knowledge_search_results"), number("directory_entries")],
  },
  watch: {
    sampling: [
      number("max_active_per_session"),
      number("max_active_total"),
      number("concurrency", 1, 100),
      number("max_errors"),
      number("max_l2_calls_per_day", 0),
    ],
    script: [
      number("script_timeout_ms", 1, 5000),
      number("script_max_steps", 1, 100000),
      number("max_state_bytes", 2, 131072),
    ],
  },
};
