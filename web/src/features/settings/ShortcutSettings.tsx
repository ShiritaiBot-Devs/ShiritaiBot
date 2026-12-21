import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  ArrowUpFromLine,
  BotMessageSquare,
  Fullscreen,
  History,
  Mic,
  MessageSquarePlus,
  RotateCcw,
  Save,
  Scan,
  Search,
  Settings,
  Square,
  type LucideIcon,
} from "lucide-react";
import { desktop } from "../../components/DesktopTitleBar";
import {
  accelerator,
  chatActions,
  globalActions,
  mac,
  useShortcuts,
  workspaceActions,
  type ShortcutAction,
  type ShortcutMap,
} from "../../lib/shortcuts";
import { SettingRow } from "../../ui/workspace";
import { SettingSection } from "./SettingsFields";
import "./shortcuts.css";

const icons: Record<ShortcutAction, LucideIcon> = {
  pet: BotMessageSquare,
  voice: Mic,
  region: Scan,
  screen: Fullscreen,
  search: Search,
  newChat: MessageSquarePlus,
  settings: Settings,
  save: Save,
  send: ArrowUpFromLine,
  stop: Square,
  recall: History,
};
const groups = {
  global: globalActions,
  workspace: workspaceActions,
  chat: chatActions,
};
const fixed = {
  submit: "Enter",
  close: "Escape",
  newline: "Shift+Enter",
  complete: "Tab",
  navigate: "↑ ↓",
  rotate: "← ↑ ↓ →",
  pan: "Shift+← ↑ ↓ →",
  zoom: "＋ / −",
  trend: "← →",
};
const labels: Record<string, string> = {
  CommandOrControl: mac ? "⌘" : "Ctrl",
  Control: mac ? "⌃" : "Ctrl",
  Alt: mac ? "⌥" : "Alt",
  Shift: mac ? "⇧" : "Shift",
  Up: "↑",
  Down: "↓",
  Left: "←",
  Right: "→",
  Escape: "Esc",
  Enter: mac ? "↩" : "Enter",
};
function display(value: string) {
  return value
    .split("+")
    .map((part) => labels[part] ?? part)
    .join(mac ? " " : " + ");
}

export function ShortcutSettings() {
  const { t } = useTranslation("settings", { keyPrefix: "shortcuts" });
  const { bindings, initial, changes, save, prefs } = useShortcuts();
  const [editing, setEditing] = useState<ShortcutAction>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{
    action: ShortcutAction;
    message: string;
  }>();
  const tap = useRef({ down: 0, up: 0 });
  const { refetch } = prefs;
  useEffect(() => {
    if (!desktop) return;
    void refetch();
    return desktop.onShortcutStatus?.(() => void refetch());
  }, [refetch]);
  useEffect(() => {
    if (!editing) return;
    const cancel = () => setEditing(undefined);
    desktop?.recordShortcut?.(true);
    window.addEventListener("blur", cancel);
    return () => {
      desktop?.recordShortcut?.(false);
      window.removeEventListener("blur", cancel);
    };
  }, [editing]);

  function fail(action: ShortcutAction, message: string) {
    setEditing(undefined);
    setError({ action, message });
  }
  async function update(actions: readonly ShortcutAction[], value?: string) {
    setEditing(undefined);
    setError(undefined);
    const next: ShortcutMap = { ...changes };
    for (const action of actions) {
      if (value === undefined || initial[action] === value) delete next[action];
      else next[action] = value;
    }
    const merged = { ...initial, ...next };
    for (const action of actions) {
      const conflict = (Object.keys(merged) as ShortcutAction[]).find(
        (other) =>
          action !== other &&
          merged[action] &&
          merged[action] === merged[other],
      );
      if (conflict) return fail(action, t("conflict", { name: t(conflict) }));
    }
    setBusy(true);
    try {
      await save(next);
    } catch {
      fail(actions[0], t("failed"));
    } finally {
      setBusy(false);
    }
  }

  function record(action: ShortcutAction, event: React.KeyboardEvent) {
    if (event.key === "Tab") return;
    event.stopPropagation();
    event.preventDefault();
    if (event.repeat || event.nativeEvent.isComposing) return;
    if (event.key === "Escape") return setEditing(undefined);
    if (event.key === "Backspace" || event.key === "Delete")
      return void update([action], "");
    if (
      event.key === "Alt" &&
      (action === "pet" || action === "voice") &&
      !event.shiftKey &&
      !event.ctrlKey &&
      !event.metaKey
    ) {
      tap.current.down = event.timeStamp;
      return;
    }
    tap.current = { down: 0, up: 0 };
    if (["Control", "Meta", "Shift", "Alt"].includes(event.key)) return;
    const key = accelerator(event.nativeEvent);
    if (!key || key === "Shift+Enter") return fail(action, t("reserved"));
    const plain =
      (action === "send" && key === "Enter") ||
      (action === "recall" && key === "Up");
    if (!plain && !/^(CommandOrControl\+|Control\+|Alt\+|F\d)/.test(key))
      return fail(action, t("invalid"));
    void update([action], key);
  }
  function release(event: React.KeyboardEvent) {
    if ((editing !== "pet" && editing !== "voice") || event.key !== "Alt")
      return;
    event.preventDefault();
    const { down, up } = tap.current;
    if (editing === "voice") {
      if (down && event.timeStamp - down >= 400)
        void update(["voice"], "HoldAlt");
      tap.current = { down: 0, up: 0 };
      return;
    }
    if (down && event.timeStamp - down <= 250) {
      if (up && event.timeStamp - up <= 450) void update(["pet"], "DoubleAlt");
      tap.current.up = event.timeStamp;
    } else tap.current.up = 0;
    tap.current.down = 0;
  }

  return (
    <div className="settings-stack shortcut-settings">
      {prefs.isError && (
        <p className="setting-error" role="alert">
          {t("loadFailed")}
        </p>
      )}
      {(Object.keys(groups) as (keyof typeof groups)[]).map((group) => {
        if (group === "global" && !desktop) return null;
        const actions: readonly ShortcutAction[] = groups[group];
        return (
          <SettingSection
            key={group}
            title={t(group)}
            actions={
              <button
                type="button"
                className="ui-quiet"
                disabled={
                  busy ||
                  !actions.some(
                    (action) => bindings[action] !== initial[action],
                  )
                }
                onClick={() => void update(actions)}
              >
                <RotateCcw size={14} />
                {t("reset")}
              </button>
            }
          >
            {group === "global" && prefs.data && !prefs.data.petEnabled && (
              <a
                className="shortcut-enable"
                href="#/settings/general?field=settings%3Adesktop.pet"
              >
                {t("enable")} →
              </a>
            )}
            {actions.map((action) => {
              const Icon = icons[action];
              const current = bindings[action];
              const active = editing === action;
              const keys =
                current === "DoubleAlt"
                  ? t("double", { key: labels.Alt })
                  : current === "HoldAlt"
                    ? t("hold", { key: labels.Alt })
                    : current
                      ? display(current)
                      : t("off");
              return (
                <SettingRow
                  key={action}
                  label={t(action)}
                  icon={<Icon size={15} aria-hidden />}
                  description={t(`${action}Hint`, {
                    key: mac ? "Option" : "Alt",
                  })}
                  error={
                    error?.action === action
                      ? error.message
                      : !active &&
                        prefs.data?.unavailableShortcuts?.includes(action) &&
                        t("unavailable")
                  }
                >
                  <button
                    type="button"
                    className="ui-control shortcut-recorder"
                    aria-label={t("change", { name: t(action), keys })}
                    aria-pressed={active}
                    aria-disabled={busy || Boolean(desktop && !prefs.data)}
                    onClick={(event) => {
                      if (busy || (desktop && !prefs.data)) return;
                      event.currentTarget.focus();
                      setError(undefined);
                      tap.current = { down: 0, up: 0 };
                      setEditing(active ? undefined : action);
                    }}
                    onKeyDown={(event) => {
                      if (active) record(action, event);
                    }}
                    onKeyUp={release}
                    onBlur={() => {
                      if (active) setEditing(undefined);
                    }}
                  >
                    <kbd aria-live="polite">{active ? t("record") : keys}</kbd>
                  </button>
                </SettingRow>
              );
            })}
          </SettingSection>
        );
      })}
      <SettingSection title={t("fixed")}>
        {(Object.keys(fixed) as (keyof typeof fixed)[]).map((action) =>
          !desktop && (action === "submit" || action === "close") ? null : (
            <SettingRow key={action} label={t(action)}>
              <kbd>{display(fixed[action])}</kbd>
            </SettingRow>
          ),
        )}
      </SettingSection>
    </div>
  );
}
