import {
  useEffect,
  useLayoutEffect,
  useState,
  useMemo,
  useSyncExternalStore,
} from "react";
import {
  palette,
  parseAppearance,
  resolveCodeTheme,
  styleVariables,
  type Style,
} from "../lib/appearance";
import type { CodeSettings } from "../lib/codeThemes";
import {
  desktop,
  type DesktopPreferences,
} from "../components/DesktopTitleBar";

export type Theme = DesktopPreferences["theme"];
type Preferences = Pick<DesktopPreferences, "theme" | "appearance">;
const system = matchMedia("(prefers-color-scheme: dark)");
function subscribe(listener: () => void) {
  system.addEventListener("change", listener);
  return () => system.removeEventListener("change", listener);
}

function browserAppearance(): Preferences {
  try {
    const theme = localStorage.getItem("shiritaibot-theme");
    return {
      theme: theme === "dark" || theme === "light" ? theme : "system",
      appearance: localStorage.getItem("shiritaibot-appearance") ?? undefined,
    };
  } catch {
    return { theme: "system" };
  }
}

export function useAppearance(
  onError: (message: string) => void,
  authenticated: boolean,
) {
  const [prefs, setPrefs] = useState<Preferences | null>(() =>
    desktop ? null : browserAppearance(),
  );
  useEffect(() => {
    if (!desktop || !authenticated) return;
    let active = true;
    desktop
      .preferences()
      .then((value) => {
        if (!value) throw new Error("Desktop preferences are unavailable");
        if (active) setPrefs(value);
      })
      .catch((error) => {
        if (active) {
          onError(String(error));
          setPrefs(browserAppearance());
        }
      });
    return () => {
      active = false;
    };
  }, [authenticated, onError]);

  const dark = useSyncExternalStore(subscribe, () => system.matches);
  const scheme =
    !prefs || prefs.theme === "system"
      ? dark
        ? "dark"
        : "light"
      : prefs.theme;
  const appearance = useMemo(
    () => parseAppearance(prefs?.appearance),
    [prefs?.appearance],
  );
  const codeTheme = useMemo(
    () => resolveCodeTheme(scheme, appearance),
    [scheme, appearance],
  );

  useLayoutEffect(() => {
    if (!authenticated || !prefs) return;
    const root = document.documentElement;
    const vars = styleVariables(scheme, appearance[scheme]);
    for (const [key, value] of Object.entries(codeTheme.colors))
      vars["--code-" + key] = value;
    root.dataset.codeTheme = codeTheme.id;
    // Settle theme colors in the same paint, including controls mid-hover.
    root.dataset.themeChanging = "";
    root.dataset.workspaceTheme = scheme;
    for (const [key, value] of Object.entries(vars))
      root.style.setProperty(key, value);
    void root.offsetWidth;
    delete root.dataset.themeChanging;
    return () => {
      delete root.dataset.workspaceTheme;
      delete root.dataset.codeTheme;
      for (const key of Object.keys(vars)) root.style.removeProperty(key);
    };
  }, [prefs, authenticated, scheme, appearance, codeTheme]);

  async function change<K extends keyof Preferences>(
    key: K,
    value: DesktopPreferences[K] & string,
  ) {
    try {
      if (desktop) {
        const saved = await desktop.savePreference(key, value);
        if (!saved || saved[key] !== value)
          throw new Error("Desktop preference could not be saved");
      } else localStorage.setItem("shiritaibot-" + key, value);
      setPrefs((prev) => prev && { ...prev, [key]: value });
      return true;
    } catch (error) {
      onError(String(error));
      return false;
    }
  }
  function setStyle(style: Style) {
    // The native title bar also needs the resolved preset colors.
    const selected = desktop ? { ...style, ...palette(scheme, style) } : style;
    return change(
      "appearance",
      JSON.stringify({ ...appearance, [scheme]: selected }),
    );
  }
  function setCode(code: CodeSettings) {
    return change("appearance", JSON.stringify({ ...appearance, code }));
  }
  return { prefs, change, scheme, appearance, setStyle, codeTheme, setCode };
}
