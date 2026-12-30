import { Collapse } from "../../ui/Collapse";
import { ChevronRight } from "lucide-react";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { FieldSpec } from "../../config/schema";
import { Control, localized } from "../../ui/FieldControl";
import { SecretControl } from "../../ui/SecretControl";
import { TextFieldList } from "../../components/TextFieldList";
import { HelpPopover, SettingRow, Switch } from "../../ui/workspace";
import { EnumControl } from "../../ui/SegmentedControl";
import { SectionHeader } from "../../ui/primitives";

export function AdvancedSettings({ children }: { children: ReactNode }) {
  const { t } = useTranslation("shell");
  const [open, setOpen] = useState(() =>
    new URLSearchParams(location.hash.split("?")[1]).has("field"),
  );
  return (
    <section className="settings-advanced">
      <button
        className="collection-back"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
      >
        <ChevronRight className="work-chevron" size={15} />
        {t("workspace.advanced")}
      </button>
      <Collapse open={open}>{children}</Collapse>
    </section>
  );
}
export function SettingSection({
  title,
  help,
  actions,
  children,
}: {
  title: string;
  help?: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="settings-group">
      <SectionHeader
        title={
          <>
            {title}
            {help && <HelpPopover label={title}>{help}</HelpPopover>}
          </>
        }
        actions={actions}
      />
      <div className="settings-rows">{children}</div>
    </section>
  );
}
export function SettingsFields<T extends object>({
  value,
  fields,
  onChange,
}: {
  value: T;
  fields: FieldSpec[];
  onChange: (next: T) => void;
}) {
  const { t } = useTranslation(["fields", "common"]);
  return fields.map((raw) => {
    const spec = localized(raw);
    const current = value[spec.key as keyof T];
    const description =
      spec.description ||
      (spec.help && spec.help.length <= 100 && !spec.help.includes("\n")
        ? spec.help
        : undefined);
    const extraHelp = description === spec.help ? undefined : spec.help;
    const change = (next: unknown) => onChange({ ...value, [spec.key]: next });
    const options = spec.options ?? [];
    if (spec.key === "command" && spec.kind === "list") {
      const argv = Array.isArray(current) ? current.map(String) : [];
      const argsLabel = t("common:commandArgs");
      return (
        <div key={spec.key} className="command-fields">
          <SettingRow label={spec.label} help={t("common:commandHelp")}>
            <input
              aria-label={spec.label}
              type="text"
              value={argv[0] ?? ""}
              onChange={(e) => change([e.target.value, ...argv.slice(1)])}
            />
          </SettingRow>
          <SettingRow label={argsLabel} wide>
            <TextFieldList
              label={argsLabel}
              value={argv.slice(1)}
              onChange={(args) => change([argv[0] ?? "", ...args])}
            />
          </SettingRow>
        </div>
      );
    }
    return (
      <SettingRow
        key={spec.key}
        label={spec.label}
        description={description}
        help={
          spec.kind === "secret"
            ? [extraHelp, t("common:secret.help")].filter(Boolean).join(" ")
            : extraHelp
        }
        wide={["list", "textarea", "json", "multiselect"].includes(spec.kind)}
      >
        {spec.kind === "secret" || spec.kind === "write-only" ? (
          <SecretControl
            label={spec.label}
            placeholder={spec.placeholder}
            value={String(current ?? "")}
            onChange={change}
          />
        ) : spec.kind === "multiselect" ? (
          <div
            className="flex flex-wrap gap-1"
            role="group"
            aria-label={spec.label}
          >
            {options.map((option) => {
              const selected: unknown[] = Array.isArray(current) ? current : [];
              return (
                <button
                  key={option}
                  type="button"
                  className="settings-choice"
                  aria-pressed={selected.includes(option)}
                  onClick={() =>
                    change(
                      selected.includes(option)
                        ? selected.filter((item) => item !== option)
                        : [...selected, option],
                    )
                  }
                >
                  {spec.optionLabels?.[option] ?? option}
                </button>
              );
            })}
          </div>
        ) : spec.kind === "boolean" ? (
          <Switch
            label={spec.label}
            value={Boolean(current)}
            onChange={change}
          />
        ) : spec.kind === "select" ? (
          <EnumControl
            label={spec.label}
            value={String(current ?? "")}
            options={options.map((item) => ({
              value: item,
              label: spec.optionLabels?.[item] ?? item,
            }))}
            onChange={change}
          />
        ) : (
          <Control
            spec={raw}
            value={current}
            disabled={
              spec.enabledBy !== undefined && !value[spec.enabledBy as keyof T]
            }
            onChange={change}
          />
        )}
      </SettingRow>
    );
  });
}

const advancedKeys = new Set([
  "timeout",
  "max_retries",
  "extra_body",
  "env",
  "add_dirs",
]);
export function InstanceFields<T extends object>({
  fields,
  ...props
}: {
  fields: FieldSpec[];
  value: T;
  onChange: (next: T) => void;
}) {
  const basic = fields.filter((f) => !advancedKeys.has(f.key)),
    advanced = fields.filter((f) => advancedKeys.has(f.key));
  return (
    <div className="settings-stack">
      {basic.length > 0 && (
        <div className="settings-rows">
          <SettingsFields {...props} fields={basic} />
        </div>
      )}
      {advanced.length > 0 && (
        <AdvancedSettings>
          <div className="settings-rows">
            <SettingsFields {...props} fields={advanced} />
          </div>
        </AdvancedSettings>
      )}
    </div>
  );
}
