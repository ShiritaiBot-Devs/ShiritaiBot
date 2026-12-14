import { createHighlighterCore } from "@shikijs/core";
import { createJavaScriptRegexEngine } from "@shikijs/engine-javascript";
import { transformerColorizedBrackets } from "@shikijs/colorized-brackets";
import type { CodeThemeId } from "../../lib/codeThemes";
import type { SyntaxLanguage } from "./syntaxLanguages";

const grammars = {
  typescript: () => import("@shikijs/langs/typescript"),
  javascript: () => import("@shikijs/langs/javascript"),
  tsx: () => import("@shikijs/langs/tsx"),
  jsx: () => import("@shikijs/langs/jsx"),
  python: () => import("@shikijs/langs/python"),
  json: () => import("@shikijs/langs/json"),
  jsonc: () => import("@shikijs/langs/jsonc"),
  html: () => import("@shikijs/langs/html"),
  css: () => import("@shikijs/langs/css"),
  shellscript: () => import("@shikijs/langs/shellscript"),
  powershell: () => import("@shikijs/langs/powershell"),
  yaml: () => import("@shikijs/langs/yaml"),
  toml: () => import("@shikijs/langs/toml"),
  ini: () => import("@shikijs/langs/ini"),
  sql: () => import("@shikijs/langs/sql"),
  go: () => import("@shikijs/langs/go"),
  rust: () => import("@shikijs/langs/rust"),
  java: () => import("@shikijs/langs/java"),
  c: () => import("@shikijs/langs/c"),
  cpp: () => import("@shikijs/langs/cpp"),
  csharp: () => import("@shikijs/langs/csharp"),
  diff: () => import("@shikijs/langs/diff"),
  markdown: () => import("@shikijs/langs/markdown"),
  docker: () => import("@shikijs/langs/docker"),
  xml: () => import("@shikijs/langs/xml"),
} satisfies Record<SyntaxLanguage, () => Promise<unknown>>;

const themes = {
  "light-plus": () => import("@shikijs/themes/light-plus"),
  "dark-plus": () => import("@shikijs/themes/dark-plus"),
  "github-light": () => import("@shikijs/themes/github-light"),
  "github-dark": () => import("@shikijs/themes/github-dark"),
  "tokyo-night": () => import("@shikijs/themes/tokyo-night"),
  dracula: () => import("@shikijs/themes/dracula"),
  "one-dark-pro": () => import("@shikijs/themes/one-dark-pro"),
};

// CSS variables let an edited palette recolor existing tokens without registering
// another theme or sending the source back through the worker.
function paletteTheme(name: string, accessible: boolean) {
  return {
    name,
    fg: "var(--code-foreground)",
    bg: "var(--code-background)",
    tokenColors: [
      {
        scope: ["keyword", "storage", "constant.language", "entity.name.tag"],
        settings: {
          foreground: "var(--code-keyword)",
          fontStyle: accessible ? "bold" : "",
        },
      },
      {
        scope: ["string", "markup.inline.raw"],
        settings: { foreground: "var(--code-string)" },
      },
      {
        scope: ["comment", "punctuation.definition.comment"],
        settings: { foreground: "var(--code-comment)", fontStyle: "italic" },
      },
      {
        scope: "constant.numeric",
        settings: { foreground: "var(--code-number)" },
      },
      {
        scope: [
          "entity.name.function",
          "support.function",
          "variable.function",
          "entity.name.type",
        ],
        settings: { foreground: "var(--code-function)" },
      },
    ],
  };
}

const highlighter = createHighlighterCore({
  themes: [paletteTheme("palette", false), paletteTheme("accessible", true)],
  langs: [],
  engine: createJavaScriptRegexEngine({ forgiving: true }),
});
const brackets = transformerColorizedBrackets();
export type HighlightRequest = {
  id: number;
  language: SyntaxLanguage;
  source: string;
  theme: CodeThemeId;
};
export type HighlightReply = { id: number; html: string | null };

self.onmessage = async ({
  data: { id, language, source, theme },
}: MessageEvent<HighlightRequest>) => {
  let html: string | null = null;
  try {
    const syntax = await highlighter;
    const name =
      theme === "accessible-dark" || theme === "accessible-light"
        ? "accessible"
        : theme === "custom" || theme === "tokyo-light"
          ? "palette"
          : theme;
    const builtin = name !== "accessible" && name !== "palette";
    if (builtin && !syntax.getLoadedThemes().includes(name))
      await syntax.loadTheme((await themes[name]()).default);
    if (!syntax.getLoadedLanguages().includes(language))
      await syntax.loadLanguage((await grammars[language]()).default);
    html = syntax.codeToHtml(source, {
      lang: language,
      theme: name,
      structure: "inline",
      transformers: [
        ...(builtin ? [brackets] : []),
        {
          root(node) {
            // Keep newlines as text inside our existing <pre>, including when selecting across lines.
            node.children = node.children.map((child) =>
              child.type === "element" && child.tagName === "br"
                ? { type: "text", value: "\n" }
                : child,
            );
          },
        },
      ],
    });
  } catch {
    // The caller already displays the source when a grammar cannot be loaded.
  }
  self.postMessage({ id, html } satisfies HighlightReply);
};
