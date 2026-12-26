import { ChoiceMenu } from "../../ui/ChoiceMenu";
import { SettingRow } from "../../ui/workspace";
import { SectionHeader } from "../../ui/primitives";
import { ColorField } from "../../ui/ColorField";
import { CodeAppearance } from "./CodeAppearance";
import { Monitor, Moon, RotateCcw, Sun } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useWorkspaceAppearance } from "../../providers/ThemeProvider";
import {
  fonts,
  palette,
  presets,
  readable,
  type Appearance,
  type Scheme,
  type Style,
} from "../../lib/appearance";
import "./appearance.css";

const modes = [
  { value: "system", Icon: Monitor },
  { value: "light", Icon: Sun },
  { value: "dark", Icon: Moon },
] as const;

function Preview({
  scheme,
  appearance,
}: {
  scheme: Scheme;
  appearance: Appearance;
}) {
  const { background, foreground, accent } = palette(
    scheme,
    appearance[scheme],
  );
  return (
    <span
      className="appearance-window"
      style={{ background, color: foreground }}
    >
      <span>
        <img src="/icon.png" alt="" />
      </span>
      <i style={{ background: accent }} />
      <i />
      <i />
      <b style={{ color: accent }} />
    </span>
  );
}

const swatches = {
  light: ["#4d6bfe", "#7952cb", "#c03d7b", "#c75923", "#087864"],
  dark: ["#5b7bff", "#b09af8", "#f280b1", "#ff9e63", "#5fd5b7"],
};

export function AppearanceSettings() {
  const { t } = useTranslation("shell");
  const { prefs, change, appearance, scheme, setStyle } =
    useWorkspaceAppearance();
  const style = appearance[scheme];
  const colors = palette(scheme, style);
  const defaults = presets.shiritai[scheme];
  const isDefault =
    style.preset === "shiritai" &&
    (Object.keys(defaults) as (keyof typeof defaults)[]).every(
      (key) => colors[key] === defaults[key],
    );

  return (
    <>
      <section className="appearance-settings">
        <SectionHeader
          title={t("style.title")}
          actions={
            <button
              className="ui-quiet"
              type="button"
              disabled={isDefault}
              onClick={() => void setStyle({ preset: "shiritai" })}
            >
              <RotateCcw size={14} />
              {t("style.reset")}
            </button>
          }
        />
        <SettingRow
          label={t("workspace.colorMode")}
          description={t("style.modeHint", { mode: t(`workspace.${scheme}`) })}
        >
          <div
            className="appearance-modes"
            role="group"
            aria-label={t("workspace.colorMode")}
          >
            {modes.map(({ value, Icon }) => (
              <button
                type="button"
                key={value}
                data-cua-theme={value}
                aria-pressed={value === prefs?.theme}
                onClick={() => void change("theme", value)}
              >
                <span className="appearance-preview" aria-hidden>
                  {value !== "dark" && (
                    <Preview scheme="light" appearance={appearance} />
                  )}
                  {value !== "light" && (
                    <Preview scheme="dark" appearance={appearance} />
                  )}
                </span>
                <span>
                  <Icon size={13} />
                  {t(`workspace.${value}`)}
                </span>
              </button>
            ))}
          </div>
        </SettingRow>
        <SettingRow
          label={t("style.preset")}
          description={t("style.presetHint")}
        >
          <ChoiceMenu
            separateFirst
            label={t("style.preset")}
            value={style.preset}
            options={(Object.keys(presets) as Style["preset"][]).map((key) => ({
              value: key,
              label: t(`style.presets.${key}`),
            }))}
            onChange={(preset) => void setStyle({ preset })}
          >
            <span
              aria-hidden
              style={{ color: colors.accent, background: colors.background }}
            >
              Aa
            </span>
          </ChoiceMenu>
        </SettingRow>
        {(["accent", "background", "foreground"] as const).map((name) => (
          <SettingRow
            key={name}
            label={t(`style.${name}`)}
            description={t(`style.${name}Hint`)}
          >
            <div className="appearance-pickers">
              {name === "accent" && (
                <div className="appearance-swatches">
                  {swatches[scheme].map((hex) => (
                    <button
                      key={hex}
                      type="button"
                      aria-label={hex.toUpperCase()}
                      aria-pressed={colors.accent === hex}
                      onClick={() => void setStyle({ ...style, accent: hex })}
                    >
                      <span style={{ background: hex }} />
                    </button>
                  ))}
                </div>
              )}
              <ColorField
                key={scheme + style.preset}
                label={t(`style.${name}`)}
                color={colors[name]}
                valid={(hex) => readable({ ...colors, [name]: hex })}
                onChange={(hex) => void setStyle({ ...style, [name]: hex })}
              />
            </div>
          </SettingRow>
        ))}
        <SettingRow label={t("style.font")} description={t("style.fontHint")}>
          <ChoiceMenu
            separateFirst
            label={t("style.font")}
            value={colors.font}
            options={(Object.keys(fonts) as (keyof typeof fonts)[]).map(
              (key) => ({
                value: key,
                label: t(`style.fonts.${key}`),
                fontFamily: fonts[key],
              }),
            )}
            onChange={(font) => void setStyle({ ...style, font })}
          />
        </SettingRow>
      </section>
      <CodeAppearance />
    </>
  );
}
