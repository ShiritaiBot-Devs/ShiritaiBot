import { Fragment, type ReactNode } from "react";
import { clsx } from "clsx";
import "./primitives.css";
import * as Menu from "@radix-ui/react-dropdown-menu";
import { Check, ChevronDown } from "lucide-react";

export function ChoiceMenu<T extends string>({
  label,
  value,
  options,
  onChange,
  children,
  disabled,
  action,
  separateFirst,
  id,
  className,
  title,
}: {
  label?: string;
  id?: string;
  className?: string;
  title?: string;
  value: T;
  options: readonly {
    value: T;
    label: string;
    group?: string;
    disabled?: boolean;
    className?: string;
    title?: string;
    lang?: string;
    fontFamily?: string;
  }[];
  onChange: (choice: T) => void;
  children?: ReactNode;
  disabled?: boolean;
  action?: { label: string; onSelect: () => void };
  separateFirst?: boolean;
}) {
  const selected = options.find((item) => item.value === value)?.label ?? value;
  return (
    <Menu.Root modal={false}>
      <Menu.Trigger
        disabled={disabled || !options.length}
        type="button"
        id={id}
        title={title ?? selected}
        className={clsx("ui-select ui-control", className)}
        aria-label={label ? label + " · " + selected : undefined}
      >
        {children}
        {selected}
        <ChevronDown size={15} />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content
          className="ui-menu"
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
            {options.map(
              (
                {
                  value: key,
                  label: text,
                  fontFamily,
                  group,
                  disabled,
                  title,
                  className,
                  lang,
                },
                index,
              ) => (
                <Fragment key={key}>
                  {group && options[index - 1]?.group !== group && (
                    <Menu.Label className="ui-menu-group">{group}</Menu.Label>
                  )}
                  <Menu.RadioItem
                    title={title}
                    disabled={disabled}
                    className={className}
                    lang={lang}
                    value={key}
                    textValue={text}
                    style={{ fontFamily }}
                    data-first={(separateFirst && index === 0) || undefined}
                    onSelect={() => {
                      if (value !== key) onChange(key);
                    }}
                  >
                    {text}
                    <Menu.ItemIndicator>
                      <Check size={17} />
                    </Menu.ItemIndicator>
                  </Menu.RadioItem>
                </Fragment>
              ),
            )}
          </Menu.RadioGroup>
          {action && (
            <>
              <Menu.Separator className="ui-menu-divider" />
              <Menu.Item onSelect={action.onSelect}>{action.label}</Menu.Item>
            </>
          )}
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
}
