import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { hexColor } from "../../lib/appearance";
import * as Menu from "@radix-ui/react-dropdown-menu";
import { Check, ChevronDown } from "lucide-react";

export function AppearanceMenu<T extends string>({
  label,
  value,
  options,
  onChange,
  children,
}: {
  label: string;
  value: T;
  options: { value: T; label: string; fontFamily?: string }[];
  onChange: (choice: T) => void;
  children?: ReactNode;
}) {
  const selected = options.find((item) => item.value === value);
  return (
    <Menu.Root modal={false}>
      <Menu.Trigger
        className="appearance-select"
        aria-label={label + " · " + selected?.label}
      >
        {children}
        {selected?.label}
        <ChevronDown size={15} />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content
          className="appearance-glass"
          align="end"
          sideOffset={6}
          collisionPadding={12}
          aria-label={label}
          ref={(menu) => {
            if (!menu) return;
            const frame = requestAnimationFrame(() => {
              const checked = menu.querySelector<HTMLElement>(
                '[aria-checked="true"]',
              );
              if (checked && menu.scrollHeight > menu.clientHeight)
                menu.scrollTop =
                  checked.offsetTop -
                  (menu.clientHeight - checked.offsetHeight) / 2;
            });
            return () => cancelAnimationFrame(frame);
          }}
        >
          <Menu.RadioGroup value={value}>
            {options.map(({ value: key, label: title, fontFamily }, index) => (
              <Menu.RadioItem
                key={key}
                value={key}
                textValue={title}
                style={{ fontFamily }}
                data-first={index === 0 || undefined}
                onSelect={() => {
                  if (value !== key) onChange(key);
                }}
              >
                {title}
                <Menu.ItemIndicator>
                  <Check size={17} />
                </Menu.ItemIndicator>
              </Menu.RadioItem>
            ))}
          </Menu.RadioGroup>
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
}
export function Row({
  label,
  hint,
  children,
}: {
  label: string;
  hint: string;
  children: ReactNode;
}) {
  return (
    <div className="setting-row">
      <div>
        <div className="setting-label">{label}</div>
        <small>{hint}</small>
      </div>
      {children}
    </div>
  );
}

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
    <div className="appearance-color">
      <div className="appearance-hex">
        <input
          type="color"
          aria-label={t("style.pick", { name: label })}
          ref={(input) => {
            if (!input) return;
            input.value = color;
            // Native change fires on confirmation. React onChange also fires while dragging.
            input.onchange = () => commit(input.value);
            return () => {
              input.onchange = null;
            };
          }}
        />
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
