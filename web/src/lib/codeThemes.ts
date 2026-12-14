export const codeKeys = [
  "background",
  "foreground",
  "keyword",
  "string",
  "comment",
  "number",
  "function",
] as const;
export type CodeColors = Record<(typeof codeKeys)[number], string>;

function colors(
  background: string,
  foreground: string,
  keyword: string,
  string: string,
  comment: string,
  number: string,
  fn: string,
): CodeColors {
  return {
    background,
    foreground,
    keyword,
    string,
    comment,
    number,
    function: fn,
  };
}

// The first seven palettes mirror the editor colors and sample tokens of the
// bundled Shiki themes so customizing them doesn't load the worker in the UI.
export const codePalettes = {
  "dark-plus": colors(
    "#1e1e1e",
    "#d4d4d4",
    "#569cd6",
    "#ce9178",
    "#6a9955",
    "#b5cea8",
    "#dcdcaa",
  ),
  "light-plus": colors(
    "#ffffff",
    "#000000",
    "#0000ff",
    "#a31515",
    "#008000",
    "#098658",
    "#795e26",
  ),
  "github-light": colors(
    "#ffffff",
    "#24292e",
    "#d73a49",
    "#032f62",
    "#6a737d",
    "#005cc5",
    "#6f42c1",
  ),
  "github-dark": colors(
    "#24292e",
    "#e1e4e8",
    "#f97583",
    "#9ecbff",
    "#6a737d",
    "#79b8ff",
    "#b392f0",
  ),
  "tokyo-night": colors(
    "#1a1b26",
    "#a9b1d6",
    "#bb9af7",
    "#9ece6a",
    "#51597d",
    "#ff9e64",
    "#7aa2f7",
  ),
  dracula: colors(
    "#282a36",
    "#f8f8f2",
    "#ff79c6",
    "#f1fa8c",
    "#6272a4",
    "#bd93f9",
    "#50fa7b",
  ),
  "one-dark-pro": colors(
    "#282c34",
    "#abb2bf",
    "#c678dd",
    "#98c379",
    "#7f848e",
    "#d19a66",
    "#61afef",
  ),
  "tokyo-light": colors(
    "#e1e2e7",
    "#343b58",
    "#5a4a78",
    "#485e30",
    "#676e84",
    "#965027",
    "#2959aa",
  ),
  "accessible-light": colors(
    "#ffffff",
    "#18212b",
    "#004f91",
    "#914200",
    "#525c66",
    "#724899",
    "#00645f",
  ),
  "accessible-dark": colors(
    "#121924",
    "#f4f7fb",
    "#76caff",
    "#ffc363",
    "#a8b5c6",
    "#d6b0ff",
    "#6be3da",
  ),
};
export type CodeThemeId = keyof typeof codePalettes | "custom";
export type CodeTheme = { id: CodeThemeId; colors: CodeColors };
export type CodeSettings = { theme: CodeThemeId | "auto"; custom?: CodeColors };
