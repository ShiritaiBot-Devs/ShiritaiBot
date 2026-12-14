import { useState } from "react";
import { useTranslation } from "react-i18next";
import { CodeXml, RotateCcw } from "lucide-react";
import { useWorkspaceAppearance } from "../../providers/ThemeProvider";
import { readable } from "../../lib/appearance";
import { codeKeys, type CodeSettings } from "../../lib/codeThemes";
import { SegmentedControl } from "../../ui/SegmentedControl";
import { DiffCode } from "../chat/DiffCode";
import { HighlightedCode } from "../chat/HighlightedCode";
import { ChoiceMenu } from "../../ui/ChoiceMenu";
import { SettingRow } from "../../ui/workspace";
import { SectionHeader } from "../../ui/primitives";
import { ColorField } from "../../ui/ColorField";
import "../chat/thread-messages.css";

const samples = {
  typescript: `// Daily reminder
function remind(name: string, hour = 9) {
  const message = "Good morning, " + name;
  return { message, hour };
}`,
  python: `# Daily reminder
def remind(name: str, hour=9):
    message = "Good morning, " + name
    return message, hour`,
  diff: `@@ -1,3 +1,3 @@
 function remind(name: string) {
-  return "Hello " + name;
+  return "Good morning, " + name;
 }`,
};

export function CodeAppearance() {
  const { t } = useTranslation("shell");
  const { appearance, codeTheme, setCode } = useWorkspaceAppearance();
  const { theme, custom } = appearance.code;
  const [sample, setSample] = useState<keyof typeof samples>("typescript");
  const titles = {
    auto: t("style.auto"),
    "dark-plus": "VS Code Dark+",
    "light-plus": "VS Code Light+",
    "tokyo-light": "Tokyo Light",
    "tokyo-night": "Tokyo Night",
    "github-light": "GitHub Light",
    "github-dark": "GitHub Dark",
    dracula: "Dracula",
    "one-dark-pro": "One Dark Pro",
    "accessible-light": t("style.accessibleLight"),
    "accessible-dark": t("style.accessibleDark"),
    custom: t("style.custom"),
  };
  const colors = codeTheme.colors;
  return (
    <section className="appearance-settings code-appearance">
      <SectionHeader
        title={t("style.code")}
        actions={
          <button
            className="ui-quiet"
            type="button"
            disabled={theme === "auto"}
            onClick={() => void setCode({ theme: "auto", custom })}
          >
            <RotateCcw size={14} />
            {t("style.reset")}
          </button>
        }
      />
      <SettingRow
        label={t("style.codeTheme")}
        description={theme === "auto" ? titles[codeTheme.id] : t("style.fixed")}
      >
        <ChoiceMenu
          separateFirst
          label={t("style.codeTheme")}
          value={theme}
          options={(Object.keys(titles) as CodeSettings["theme"][]).map(
            (key) => ({ value: key, label: titles[key] }),
          )}
          onChange={(next) =>
            void setCode({
              theme: next,
              custom: next === "custom" ? (custom ?? colors) : custom,
            })
          }
        >
          <span
            aria-hidden
            style={{ background: colors.background, color: colors.keyword }}
          >
            <CodeXml size={16} />
          </span>
        </ChoiceMenu>
      </SettingRow>
      <div className="thread-prose">
        <div className="thread-code">
          <div className="code-preview-bar">
            <SegmentedControl
              label={t("style.preview")}
              value={sample}
              onChange={setSample}
              options={[
                { value: "typescript", label: "TypeScript" },
                { value: "python", label: "Python" },
                { value: "diff", label: "Diff" },
              ]}
            />
          </div>
          {sample === "diff" ? (
            <DiffCode patch={samples.diff} path="remind.ts" numbered />
          ) : (
            <pre tabIndex={0}>
              <HighlightedCode source={samples[sample]} label={sample} />
            </pre>
          )}
        </div>
      </div>
      {theme === "custom" && (
        <div className="code-color-grid">
          {codeKeys.map((key) => (
            <div key={key}>
              <span>{t(`style.${key}`)}</span>
              <ColorField
                label={t("style.codeColor", { name: t(`style.${key}`) })}
                color={colors[key]}
                valid={(hex) => readable({ ...colors, [key]: hex })}
                onChange={(hex) =>
                  void setCode({ theme, custom: { ...colors, [key]: hex } })
                }
              />
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
