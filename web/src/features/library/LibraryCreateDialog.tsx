import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Plus } from "lucide-react";
import type { MemoryProfileConfig, Settings } from "../../api/types";
import { ActionDialog, SettingRow } from "../../ui/workspace";
import { EnumControl } from "../../ui/SegmentedControl";

export type LibraryKind = "memory" | "knowledge";

export function LibraryCreateDialog({
  kind,
  config,
  onCreate,
  menu,
}: {
  kind: LibraryKind;
  config: Settings;
  onCreate: (settings: Settings, id: string) => void | Promise<void>;
  menu?: (open: () => void, triggerId: string) => ReactNode;
}) {
  const { t } = useTranslation(["memory", "knowledge", "common"]);
  const [open, setOpen] = useState(false);
  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [audience, setAudience] =
    useState<MemoryProfileConfig["audience"]>("personal");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const memory = kind === "memory";
  const triggerId = "library-selector-" + kind;
  const title = memory ? t("custom.add") : t("knowledge:libraries.add");
  const valid =
    /^[a-z][a-z0-9_-]{0,63}$/.test(id) &&
    id !== "default" &&
    id !== (memory ? "feishu" : "disabled") &&
    !Object.hasOwn(
      (memory ? config.memory.profiles : config.knowledge.libraries) ?? {},
      id,
    );
  function changeOpen(next: boolean) {
    if (saving) return;
    setOpen(next);
    if (!next) {
      setId("");
      setName("");
      setAudience("personal");
      setError("");
    }
  }
  async function create() {
    if (saving || !valid || !name.trim()) return;
    const row = { name: name.trim() };
    const next = memory
      ? {
          ...config,
          memory: {
            ...config.memory,
            profiles: { ...config.memory.profiles, [id]: { ...row, audience } },
          },
        }
      : {
          ...config,
          knowledge: {
            ...config.knowledge,
            libraries: { ...config.knowledge.libraries, [id]: row },
          },
        };
    setSaving(true);
    setError("");
    try {
      await onCreate(next, id);
      changeOpen(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }
  return (
    <>
      {menu?.(() => changeOpen(true), triggerId)}
      <ActionDialog
        onCloseAutoFocus={
          menu
            ? (event) => {
                event.preventDefault();
                document.getElementById(triggerId)?.focus();
              }
            : undefined
        }
        open={open}
        onOpenChange={changeOpen}
        title={title}
        closeLabel={t("common:close")}
        trigger={
          menu ? undefined : (
            <button className="work-icon" aria-label={title} title={title}>
              <Plus size={16} />
            </button>
          )
        }
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void create();
          }}
        >
          <label>
            {memory ? t("custom.id") : t("knowledge:libraries.idLabel")}
            <input
              required
              maxLength={64}
              disabled={saving}
              value={id}
              onChange={(e) => setId(e.target.value)}
              placeholder={
                memory
                  ? t("custom.idPlaceholder")
                  : t("knowledge:libraries.idPlaceholder")
              }
            />
          </label>
          {id && !valid && (
            <small>
              {memory ? t("custom.idHint") : t("knowledge:libraries.idHint")}
            </small>
          )}
          <label>
            {memory ? t("custom.name") : t("knowledge:libraries.nameLabel")}
            <input
              required
              maxLength={80}
              disabled={saving}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          {memory && (
            <SettingRow label={t("custom.audience")}>
              <EnumControl
                disabled={saving}
                label={t("custom.audience")}
                value={audience}
                onChange={setAudience}
                options={[
                  { value: "personal", label: t("audience.personal") },
                  { value: "shared", label: t("audience.session") },
                ]}
              />
            </SettingRow>
          )}
          {error && <small role="alert">{error}</small>}
          <button
            className="primary"
            disabled={saving || !valid || !name.trim()}
          >
            {title}
          </button>
        </form>
      </ActionDialog>
    </>
  );
}
