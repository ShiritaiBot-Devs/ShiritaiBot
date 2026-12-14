import { useTranslation } from "react-i18next";
import type { PluginSettingSchema } from "../../../api/types";
import { inferFieldSpec, type FieldSpec } from "../../../config/schema";
import { schemaLabel } from "../../../lib/pluginSchema";
import { SettingsFields } from "../SettingsFields";
import { SettingRow, HelpPopover } from "../../../ui/workspace";
import {
  DictField,
  TemplateListField,
} from "../../../components/PluginSchemaCollections";
import { JsonSetting } from "../../../components/PluginJsonSetting";

interface FieldsProps {
  properties: Record<string, PluginSettingSchema>;
  value: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
}
export function PluginFields({ properties, value, onChange }: FieldsProps) {
  return (
    <>
      {[...new Set([...Object.keys(properties), ...Object.keys(value)])]
        .filter((key) => key !== "__template_key")
        .map((key) => (
          <PluginField
            key={key}
            name={key}
            schema={properties[key] ?? {}}
            value={value[key]}
            onChange={(next) => onChange({ ...value, [key]: next })}
          />
        ))}
    </>
  );
}

function PluginField({
  name,
  schema,
  value,
  onChange,
}: {
  name: string;
  schema: PluginSettingSchema;
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  const { t } = useTranslation("plugins");
  if (schema["x-invisible"]) return null;
  const current = value === undefined ? schema.default : value;
  const type =
    schema.type ?? (Array.isArray(current) ? "array" : typeof current);
  const widget = schema["x-widget"],
    label = schemaLabel(name, schema);
  const record =
    current && typeof current === "object" && !Array.isArray(current)
      ? (current as Record<string, unknown>)
      : {};
  if (type === "object" && widget === "dict" && schema["x-template-schema"])
    return (
      <SettingRow wide label={label} help={schema.description}>
        <DictField
          label={label}
          schema={schema}
          value={record}
          onChange={onChange}
          Field={PluginField}
        />
      </SettingRow>
    );
  if (type === "array" && widget === "template_list")
    return (
      <SettingRow wide label={label} help={schema.description}>
        <TemplateListField
          label={label}
          schema={schema}
          value={current}
          onChange={onChange}
          Field={PluginField}
          Fields={PluginFields}
        />
      </SettingRow>
    );
  if (
    type === "object" &&
    schema.properties &&
    Object.keys(schema.properties).length
  )
    return (
      <details className="ui-details plugin-subfields">
        <summary>
          {label}
          {schema.description && (
            <HelpPopover label={label}>{schema.description}</HelpPopover>
          )}
        </summary>
        <PluginFields
          properties={schema.properties}
          value={record}
          onChange={onChange}
        />
      </details>
    );
  const strings =
    schema.items?.type === "string" ||
    (!schema.type &&
      Array.isArray(current) &&
      current.every((v) => typeof v === "string"));
  if (
    type === "object" ||
    (type === "array" && !schema.items?.enum && !strings)
  )
    return (
      <JsonSetting
        label={label}
        value={
          type === "array" ? (Array.isArray(current) ? current : []) : record
        }
        onChange={onChange}
        help={
          schema.description && (
            <HelpPopover label={label}>{schema.description}</HelpPopover>
          )
        }
      />
    );
  if (widget === "editor")
    return (
      <SettingRow label={label} wide help={schema.description}>
        <small>{schema["x-editor"]?.language ?? "text"}</small>
        <textarea
          aria-label={label}
          className="font-mono"
          rows={8}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          value={String(current ?? "")}
          onChange={(e) => onChange(e.target.value)}
        />
      </SettingRow>
    );
  const choices = type === "array" ? schema.items?.enum : schema.enum;
  const labels = schema["x-labels"] ?? [],
    subtitles = schema["x-subtitles"] ?? [];
  const options = choices?.map(String);
  const kind: FieldSpec["kind"] = choices
    ? type === "array"
      ? "multiselect"
      : "select"
    : schema.writeOnly
      ? "secret"
      : type === "boolean"
        ? "boolean"
        : widget === "slider"
          ? "slider"
          : type === "integer" || type === "number"
            ? "number"
            : type === "array"
              ? "list"
              : widget === "textarea"
                ? "textarea"
                : type === "string"
                  ? "text"
                  : inferFieldSpec(name, current).kind;
  const spec: FieldSpec = {
    key: name,
    label,
    kind,
    min: schema.minimum,
    max: schema.maximum,
    step: schema["x-step"] ?? (type === "integer" ? 1 : undefined),
    help: [
      schema.description,
      ...(choices ?? []).flatMap((v, i) =>
        subtitles[i] ? [(labels[i] ?? String(v)) + " · " + subtitles[i]] : [],
      ),
    ]
      .filter(Boolean)
      .join("\n"),
    options,
    optionLabels:
      options &&
      Object.fromEntries(options.map((key, i) => [key, labels[i] ?? key])),
  };
  let invalid = false;
  if (schema.pattern && typeof current === "string" && current) {
    try {
      invalid = !new RegExp(schema.pattern, "u").test(current);
    } catch {
      /* An unsupported plugin pattern cannot validate input. */
    }
  }
  const decode = (key: unknown) =>
    choices?.find((v) => String(v) === key) ?? key;
  return (
    <>
      <SettingsFields
        value={{
          [name]:
            choices && Array.isArray(current) ? current.map(String) : current,
        }}
        fields={[spec]}
        onChange={(next) => {
          const v = next[name];
          onChange(
            choices ? (Array.isArray(v) ? v.map(decode) : decode(v)) : v,
          );
        }}
      />
      {invalid && (
        <small role="alert">
          {t("schema.patternMismatch")}
          <code>{schema.pattern}</code>
        </small>
      )}
    </>
  );
}
