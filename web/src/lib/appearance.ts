import {
  codePalettes,
  codeKeys,
  type CodeColors,
  type CodeSettings,
  type CodeTheme,
} from "./codeThemes";

export type Scheme = "light" | "dark";
export type ColorKey = "accent" | "background" | "foreground";

export const fonts = {
  default: "",
  system: "system-ui, sans-serif",
  serif: 'Georgia, "Noto Serif SC", "Songti SC", SimSun, serif',
  mono: 'ui-monospace, "SFMono-Regular", Consolas, "Liberation Mono", monospace',
};

type Palette = Record<ColorKey, string> & { font: keyof typeof fonts };

export const presets = {
  shiritai: {
    light: {
      background: "#ffffff",
      foreground: "#242426",
      accent: "#4d6bfe",
      font: "default",
    },
    dark: {
      background: "#121214",
      foreground: "#ececef",
      accent: "#5b7bff",
      font: "default",
    },
  },
  accessible: {
    light: {
      background: "#ffffff",
      foreground: "#18212b",
      accent: "#005a9c",
      font: "system",
    },
    dark: {
      background: "#121924",
      foreground: "#f4f7fb",
      accent: "#76caff",
      font: "system",
    },
  },
  graphite: {
    light: {
      background: "#fafafa",
      foreground: "#202020",
      accent: "#282828",
      font: "system",
    },
    dark: {
      background: "#181818",
      foreground: "#ffffff",
      accent: "#f4f4f4",
      font: "system",
    },
  },
  mint: {
    light: {
      background: "#f4fbf8",
      foreground: "#183731",
      accent: "#087864",
      font: "system",
    },
    dark: {
      background: "#101e1b",
      foreground: "#e2f6f0",
      accent: "#5fd5b7",
      font: "system",
    },
  },
  iris: {
    light: {
      background: "#f8f7fe",
      foreground: "#2f2942",
      accent: "#7451ce",
      font: "default",
    },
    dark: {
      background: "#1b1827",
      foreground: "#f0edfc",
      accent: "#b09af8",
      font: "default",
    },
  },
  paper: {
    light: {
      background: "#fcf7eb",
      foreground: "#392e25",
      accent: "#aa492e",
      font: "serif",
    },
    dark: {
      background: "#211d18",
      foreground: "#f4ebd8",
      accent: "#f2a47b",
      font: "serif",
    },
  },
} satisfies Record<string, Record<Scheme, Palette>>;

export type Style = { preset: keyof typeof presets } & Partial<Palette>;
export type Appearance = Record<Scheme, Style> & { code: CodeSettings };

export function palette(scheme: Scheme, style: Style): Palette {
  return { ...presets[style.preset][scheme], ...style };
}

export function hexColor(input: string) {
  const value = input.trim().replace(/^#/, "").toLowerCase();
  if (/^[a-f0-9]{6}$/.test(value)) return "#" + value;
  if (/^[a-f0-9]{3}$/.test(value)) return "#" + value.replace(/./g, "$&$&");
}

function luminance(hex: string) {
  const [r, g, b] = [1, 3, 5].map((index) => {
    const c = parseInt(hex.slice(index, index + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return r * 0.2126 + g * 0.7152 + b * 0.0722;
}

export function readable({
  background,
  foreground,
}: Pick<Palette, "background" | "foreground">) {
  const a = luminance(background);
  const b = luminance(foreground);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05) >= 3;
}

export function styleVariables(scheme: Scheme, style: Style) {
  const colors = palette(scheme, style);
  const defaults = presets.shiritai[scheme];
  const vars: Record<string, string> = {};
  const { background, foreground, accent, font } = colors;
  if (font !== "default") vars["font-family"] = fonts[font];
  if (style.preset === "accessible") {
    const light = scheme === "light";
    vars["--success"] = vars["--success-solid"] = light ? "#00659f" : "#71c6ff";
    vars["--danger"] = light ? "#9b4200" : "#ffbf6a";
    vars["--danger-bg"] = light ? "#fff1de" : "#392919";
    vars["--danger-border"] = vars["--danger"];
    vars["--chart-incoming"] = vars["--chart-input"] = vars["--success"];
    vars["--chart-outgoing"] = vars["--chart-output"] = vars["--danger"];
  }
  if (
    background !== defaults.background ||
    foreground !== defaults.foreground
  ) {
    vars["--bg"] = background;
    vars["--text"] = foreground;
    vars["--text-strong"] = foreground;
    const tint = (percent: number) =>
      `color-mix(in srgb, var(--text) ${percent}%, var(--bg))`;
    vars["--muted"] = tint(70);
    vars["--bg-raised"] = tint(4);
    vars["--panel"] = scheme === "light" ? background : tint(6);
    vars["--panel-strong"] = tint(10);
    vars["--border"] = tint(14);
    vars["--border-strong"] = tint(24);
    vars["--sidebar-active"] = tint(12);
  }
  if (accent !== defaults.accent || background !== defaults.background) {
    vars["--accent"] = accent;
    const darkInk = luminance(accent) > 0.179;
    vars["--accent-ink"] = darkInk ? "#000" : "#fff";
    vars["--accent-strong"] =
      `color-mix(in srgb, var(--accent) 88%, ${darkInk ? "white" : "black"})`;
    vars["--accent-soft"] =
      "color-mix(in srgb, var(--accent) 12%, var(--panel))";
    vars["--sidebar-active"] = "var(--accent-soft)";
    vars["--focus"] = accent;
    vars["--focus-ring"] = "color-mix(in srgb, var(--accent) 20%, transparent)";
  }
  return vars;
}

function parseStyle(scheme: Scheme, data?: Style): Style {
  const preset =
    typeof data?.preset === "string" && Object.hasOwn(presets, data.preset)
      ? data.preset
      : "shiritai";
  const style: Style = { preset };
  if (typeof data?.font === "string" && Object.hasOwn(fonts, data.font))
    style.font = data.font;
  for (const key of ["accent", "background", "foreground"] as const) {
    const raw = data?.[key];
    const color = typeof raw === "string" && hexColor(raw);
    if (color) style[key] = color;
  }
  return readable(palette(scheme, style)) ? style : { preset };
}

function parseCodeSettings(data?: CodeSettings): CodeSettings {
  const settings: CodeSettings = { theme: "auto" };
  if (
    typeof data?.theme === "string" &&
    Object.hasOwn(codePalettes, data.theme)
  )
    settings.theme = data.theme;
  if (data?.custom) {
    const colors = {} as CodeColors;
    for (const key of codeKeys) {
      const raw = data.custom[key];
      const color = typeof raw === "string" && hexColor(raw);
      if (!color) return settings;
      colors[key] = color;
    }
    if (readable(colors)) {
      settings.custom = colors;
      if (data.theme === "custom") settings.theme = "custom";
    }
  }
  return settings;
}

export function resolveCodeTheme(
  scheme: Scheme,
  appearance: Appearance,
): CodeTheme {
  const { theme, custom } = appearance.code;
  const id =
    theme !== "auto"
      ? theme
      : appearance[scheme].preset === "accessible"
        ? (`accessible-${scheme}` as const)
        : scheme === "light"
          ? "light-plus"
          : "dark-plus";
  return { id, colors: id === "custom" ? custom! : codePalettes[id] };
}

export function parseAppearance(json: string | null | undefined): Appearance {
  let data: Partial<Appearance> | undefined;
  try {
    if (json) data = JSON.parse(json);
  } catch {
    // Ignore damaged preferences without affecting the saved color mode.
  }
  return {
    light: parseStyle("light", data?.light),
    dark: parseStyle("dark", data?.dark),
    code: parseCodeSettings(data?.code),
  };
}
