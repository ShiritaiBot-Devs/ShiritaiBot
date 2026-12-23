import { useQuery, useQueryClient } from "@tanstack/react-query";
import { desktop } from "../components/DesktopTitleBar";
import { readValue } from "./composer";

export const mac = desktop
  ? desktop.platform === "darwin"
  : /Mac|iPhone|iPad/.test(navigator.platform);
export const globalActions = ["pet", "voice", "region", "screen"] as const;
export const workspaceActions = [
  "search",
  "newChat",
  "settings",
  "save",
] as const;
export const chatActions = ["send", "stop", "recall"] as const;
export type GlobalAction = (typeof globalActions)[number];
export type ShortcutAction =
  | GlobalAction
  | (typeof workspaceActions)[number]
  | (typeof chatActions)[number];
export type ShortcutMap = Partial<Record<ShortcutAction, string>>;
const defaults = {
  search: "CommandOrControl+K",
  newChat: "CommandOrControl+N",
  settings: "CommandOrControl+,",
  save: "CommandOrControl+S",
  send: "Enter",
  stop: "Escape",
  recall: "Up",
};
const storage = "shiritaibot-shortcuts";
const preferencesKey = ["desktop-preferences"];
const localKey = ["browser-shortcuts"];

function readShortcuts(): ShortcutMap {
  try {
    const saved = JSON.parse(readValue(storage) || "{}");
    return Object.fromEntries(
      Object.keys(defaults)
        .filter((key) => typeof saved[key] === "string")
        .map((key) => [key, saved[key]]),
    );
  } catch {
    return {};
  }
}

export function useShortcuts() {
  const cache = useQueryClient();
  const prefs = useQuery({
    queryKey: preferencesKey,
    queryFn: () => desktop!.preferences(),
    enabled: Boolean(desktop),
    staleTime: Infinity,
  });
  const browser = useQuery({
    queryKey: localKey,
    queryFn: readShortcuts,
    initialData: readShortcuts,
    enabled: !desktop,
    staleTime: Infinity,
  });
  const initial: ShortcutMap = { ...defaults, ...prefs.data?.globalDefaults };
  const changes = desktop ? (prefs.data?.shortcuts ?? {}) : browser.data;
  const bindings = { ...initial, ...changes };
  async function save(next: ShortcutMap) {
    if (desktop) {
      const saved = await desktop.savePreference("shortcuts", next);
      if (
        !saved ||
        !saved.shortcuts ||
        Object.keys(next).length !== Object.keys(saved.shortcuts).length ||
        Object.keys(next).some(
          (key) =>
            saved.shortcuts[key as ShortcutAction] !==
            next[key as ShortcutAction],
        )
      )
        throw new Error();
      cache.setQueryData(preferencesKey, saved);
    } else {
      localStorage.setItem(storage, JSON.stringify(next));
      cache.setQueryData(localKey, next);
    }
  }
  return { bindings, initial, changes, save, prefs };
}

const named: Record<string, string> = {
  " ": "Space",
  ArrowUp: "Up",
  ArrowDown: "Down",
  ArrowLeft: "Left",
  ArrowRight: "Right",
  Escape: "Escape",
  Enter: "Enter",
};
const punctuation: Record<string, string> = {
  Comma: ",",
  Period: ".",
  Slash: "/",
  Semicolon: ";",
  Quote: "'",
  Backquote: "\x60",
  Equal: "=",
  Minus: "-",
};
export function accelerator(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229 || (!mac && event.metaKey))
    return;
  // Option and Shift can change the typed character, but the same physical key
  // should still work in the recorder and the workspace.
  const key =
    named[event.key] ??
    punctuation[event.code] ??
    (/^(Key[A-Z]|Digit\d)$/.test(event.code)
      ? event.code.replace(/^(Key|Digit)/, "")
      : /^(?:[a-z0-9,./;='\x60-]|F(?:[1-9]|1\d|2[0-4]))$/i.test(event.key)
        ? event.key.toUpperCase()
        : undefined);
  if (!key) return;
  return [
    (mac ? event.metaKey : event.ctrlKey) && "CommandOrControl",
    mac && event.ctrlKey && "Control",
    event.altKey && "Alt",
    event.shiftKey && "Shift",
    key,
  ]
    .filter(Boolean)
    .join("+");
}
