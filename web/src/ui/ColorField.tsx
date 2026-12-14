import { useState, type PointerEvent } from "react";
import { useTranslation } from "react-i18next";
import { hexColor } from "../lib/appearance";
import * as Popover from "@radix-ui/react-popover";
import { ArrowRight, Pipette, Check } from "lucide-react";
import { hexToRgb, rgbToHex, hsvToRgb, rgbToHsv, type HSV } from "../lib/color";
import "./color-field.css";
export function ColorField({
  label,
  color,
  valid,
  onChange,
}: {
  label: string;
  color: string;
  valid?: (hex: string) => boolean;
  onChange: (hex: string) => void;
}) {
  const { t } = useTranslation("shell");
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<string>();
  const [error, setError] = useState("");
  const commit = (input: string) => {
    const hex = hexColor(input);
    setDraft(undefined);
    if (!hex) return setError(t("style.invalid"));
    if (valid && !valid(hex)) return setError(t("style.contrast"));
    setError("");
    if (hex !== color) onChange(hex);
  };
  return (
    <div className="ui-color-field">
      <div className="ui-hex">
        <Popover.Root open={open} onOpenChange={setOpen}>
          <Popover.Trigger
            type="button"
            className="ui-color-trigger"
            style={{ background: color }}
            aria-label={t("style.pick", { name: label })}
          />
          <Popover.Portal>
            <Popover.Content
              className="ui-color-popover"
              align="end"
              sideOffset={8}
              collisionPadding={12}
              aria-label={t("style.pick", { name: label })}
            >
              <ColorEditor
                label={label}
                color={color}
                valid={valid}
                onApply={(hex) => {
                  commit(hex);
                  setOpen(false);
                }}
              />
            </Popover.Content>
          </Popover.Portal>
        </Popover.Root>
        <input
          type="text"
          aria-label={label}
          value={draft ?? color.toUpperCase()}
          autoComplete="off"
          spellCheck={false}
          onChange={(event) => {
            setDraft(event.target.value);
            setError("");
          }}
          onFocus={(event) => event.target.select()}
          onBlur={() => {
            if (draft !== undefined) commit(draft);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") event.currentTarget.blur();
            if (event.key === "Escape") {
              setDraft(undefined);
              setError("");
            }
          }}
        />
      </div>
      {error && <small role="alert">{error}</small>}
    </div>
  );
}

const EyeDropper = (
  window as Window & {
    EyeDropper?: new () => { open(): Promise<{ sRGBHex: string }> };
  }
).EyeDropper;
const channels = ["R", "G", "B"];

function ColorEditor({
  label,
  color,
  valid,
  onApply,
}: {
  label: string;
  color: string;
  valid?: (hex: string) => boolean;
  onApply: (hex: string) => void;
}) {
  const { t } = useTranslation(["shell", "common"]);
  const [hsv, setHsv] = useState(() => rgbToHsv(hexToRgb(color)));
  const [draft, setDraft] = useState<{ index: number; value: string }>();
  const [error, setError] = useState("");
  const rgb = hsvToRgb(hsv);
  const hex = rgbToHex(rgb);
  const message = error || (valid && !valid(hex) ? t("style.contrast") : "");

  function update(next: HSV) {
    setHsv(next);
    setDraft(undefined);
    setError("");
  }
  function edit(index: number, value: string) {
    setDraft({ index, value });
    setError("");
    if (index === 3) {
      const next = hexColor(value);
      if (!next) return setError(t("style.invalid"));
      setHsv(rgbToHsv(hexToRgb(next), hsv.h));
    } else {
      if (!/^\d{1,3}$/.test(value) || Number(value) > 255)
        return setError(t("style.rgbInvalid"));
      rgb[index] = Number(value);
      setHsv(rgbToHsv(rgb, hsv.h));
    }
  }
  function move(e: PointerEvent<HTMLDivElement>) {
    const rect = e.currentTarget.getBoundingClientRect();
    const clamp = (n: number) => Math.min(1, Math.max(0, n));
    update({
      ...hsv,
      s: clamp((e.clientX - rect.left) / rect.width),
      v: clamp((rect.bottom - e.clientY) / rect.height),
    });
  }
  async function sample() {
    if (!EyeDropper) return;
    try {
      const picked = await new EyeDropper().open();
      update(rgbToHsv(hexToRgb(picked.sRGBHex), hsv.h));
    } catch (e) {
      if (!(e instanceof DOMException && e.name === "AbortError"))
        setError(t("style.sampleFailed"));
    }
  }
  return (
    <form
      className="ui-color-editor"
      onSubmit={(e) => {
        e.preventDefault();
        e.stopPropagation();
        if (!message) onApply(hex);
      }}
    >
      <header>
        <strong>{label}</strong>
        <div className="ui-comparison">
          <i
            title={t("style.previousColor") + " " + color}
            style={{ background: color }}
          />
          <ArrowRight size={14} />
          <i
            title={t("style.nextColor") + " " + hex}
            style={{ background: hex }}
          />
        </div>
      </header>
      <div
        className="ui-color-plane"
        style={{ backgroundColor: "hsl(" + hsv.h + " 100% 50%)" }}
        onPointerDown={(e) => {
          if (!e.isPrimary || e.button !== 0) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          move(e);
        }}
        onPointerMove={(e) => {
          if (e.currentTarget.hasPointerCapture(e.pointerId)) move(e);
        }}
      >
        <i
          style={{
            left: hsv.s * 100 + "%",
            top: (1 - hsv.v) * 100 + "%",
            background: hex,
          }}
        />
        {(["s", "v"] as const).map((k) => (
          <input
            key={k}
            type="range"
            className="sr-only"
            min={0}
            max={100}
            aria-label={
              k === "s" ? t("style.saturation") : t("style.brightness")
            }
            value={Math.round(hsv[k] * 100)}
            onChange={(e) =>
              update({ ...hsv, [k]: Number(e.target.value) / 100 })
            }
          />
        ))}
      </div>
      <div className="ui-color-bar">
        {EyeDropper && (
          <button
            type="button"
            className="work-icon"
            title={t("style.sample")}
            aria-label={t("style.sample")}
            onClick={sample}
          >
            <Pipette size={16} />
          </button>
        )}
        <input
          className="ui-hue"
          type="range"
          aria-label={t("style.hue")}
          min={0}
          max={360}
          value={hsv.h}
          onChange={(e) => update({ ...hsv, h: Number(e.target.value) })}
        />
      </div>
      <div className="ui-color-channels">
        {[...channels, "HEX"].map((name, index) => (
          <label key={name}>
            {name}
            <input
              type="text"
              autoComplete="off"
              spellCheck={false}
              inputMode={index === 3 ? "text" : "numeric"}
              maxLength={index === 3 ? 7 : 3}
              value={
                draft?.index === index
                  ? draft.value
                  : index === 3
                    ? hex.toUpperCase()
                    : rgb[index]
              }
              onFocus={(e) => e.currentTarget.select()}
              aria-invalid={draft?.index === index && !!error}
              onChange={(e) => edit(index, e.target.value)}
              onBlur={() => {
                if (!error) setDraft(undefined);
              }}
            />
          </label>
        ))}
      </div>
      {message && <small role="alert">{message}</small>}
      <footer>
        <Popover.Close className="ui-quiet" type="button">
          {t("common:cancel")}
        </Popover.Close>
        <button type="submit" disabled={!!message} className="primary ui-apply">
          <Check size={15} />
          {t("style.apply")}
        </button>
      </footer>
    </form>
  );
}
