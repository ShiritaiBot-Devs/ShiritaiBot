import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { CollaborationConfig } from "../../../api/types";
import type { ConfigPageProps } from "../../../pages/common";
import { ActionDialog, SettingRow, Switch } from "../../../ui/workspace";
import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { SettingSection, SettingsFields } from "../SettingsFields";

const defaults: CollaborationConfig = {
  paradigm: "pragmatism",
  member_roles: ["admin", "maintainer", "member"],
  include_enabled_groups: false,
  unified_memory_profile: "default",
  unified_knowledge_library: "default",
};

function ParadigmSwitch({
  enabled,
  onChange,
}: {
  enabled: boolean;
  onChange: (next: boolean) => void;
}) {
  const { t } = useTranslation("permissions", { keyPrefix: "collaboration" });
  const id = useId();
  const track = useRef<HTMLSpanElement>(null);
  const gesture = useRef<{
    id: number;
    start: number;
    travel: number;
    moved: boolean;
  } | null>(null);
  const suppressClick = useRef(false);
  const [drag, setDrag] = useState<number | null>(null);
  const progress = drag ?? Number(enabled);
  const source = enabled ? "resurrection" : "pragmatism";
  return (
    <button
      type="button"
      role="switch"
      aria-checked={enabled}
      aria-label={t("title") + " · " + t(source)}
      title={t(source)}
      className="paradigm-toggle"
      onKeyDown={(event) => {
        if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
          event.preventDefault();
          if (!event.repeat) onChange(event.key === "ArrowRight");
        }
      }}
      onPointerDown={(event) => {
        if (!event.isPrimary || event.button !== 0 || !track.current) return;
        suppressClick.current = false;
        event.currentTarget.setPointerCapture(event.pointerId);
        gesture.current = {
          id: event.pointerId,
          start: event.clientX,
          travel: track.current.offsetWidth - track.current.offsetHeight,
          moved: false,
        };
      }}
      onPointerMove={(event) => {
        const gestureState = gesture.current;
        if (!gestureState || gestureState.id !== event.pointerId) return;
        const delta = event.clientX - gestureState.start;
        if (!gestureState.moved && Math.abs(delta) < 4) return;
        gestureState.moved = true;
        setDrag(
          Math.max(
            0,
            Math.min(1, Number(enabled) + delta / gestureState.travel),
          ),
        );
      }}
      onPointerUp={(event) => {
        const gestureState = gesture.current;
        if (!gestureState || gestureState.id !== event.pointerId) return;
        gesture.current = null;
        if (!gestureState.moved) return;
        suppressClick.current = true;
        setDrag(null);
        onChange(
          Number(enabled) +
            (event.clientX - gestureState.start) / gestureState.travel >=
            0.5,
        );
      }}
      onLostPointerCapture={() => {
        gesture.current = null;
        setDrag(null);
      }}
      onClick={(event) => {
        if (event.detail !== 0 && suppressClick.current) {
          suppressClick.current = false;
          return;
        }
        const rect = track.current?.getBoundingClientRect();
        if (event.detail && rect && event.clientX < rect.left) onChange(false);
        else if (event.detail && rect && event.clientX > rect.right)
          onChange(true);
        else onChange(!enabled);
      }}
    >
      <span className="paradigm-left">
        PRAGMATISM
        <span className="paradigm-caption">{t("isolatedMode")}</span>
      </span>
      <span
        ref={track}
        className="paradigm-track"
        data-dragging={drag !== null}
        style={{
          color: `color-mix(in srgb, var(--pragmatism) ${100 * (1 - progress)}%, var(--resurrection))`,
        }}
      >
        <span
          className="paradigm-thumb"
          style={{
            left: `${progress * 100}%`,
            transform: `translateX(${-100 * progress}%) rotate(${90 * progress}deg)`,
          }}
        >
          <svg viewBox="0 0 100 100" aria-hidden="true">
            <defs>
              <linearGradient id={id} x1="0" x2=".25" y1="0" y2="1">
                <stop stopColor="white" stopOpacity=".35" />
                <stop offset=".52" stopColor="white" stopOpacity="0" />
                <stop offset="1" stopColor="#240b2e" stopOpacity=".55" />
              </linearGradient>
            </defs>
            <path d="M50 1 99 50 50 99 1 50Z" fill="currentColor" />
            <path d="M50 1 99 50 50 99 1 50Z" fill={`url(#${id})`} />
            <path
              d="M50 1 30 36 1 50ZM99 50 72 65 50 99ZM50 16 58 42 83 50 50 50Z"
              fill="white"
              opacity=".23"
            />
            <g stroke="white" fill="none">
              <path opacity=".85" strokeWidth="2" d="M50 5 95 50 50 95 5 50Z" />
              {[0, 90, 180, 270].map((angle) => (
                <path
                  key={angle}
                  transform={`rotate(${angle} 50 50)`}
                  opacity=".8"
                  strokeWidth="1.4"
                  d="m26 35 24-24 24 24m-46-2 22-13 22 13m-29-8 7-8 7 8-7 7Z"
                />
              ))}
              <path d="M50 35 65 50 50 65 35 50Z" />
            </g>
          </svg>
        </span>
      </span>
      <span className="paradigm-right">
        RESURRECTION
        <span className="paradigm-caption">{t("teamMode")}</span>
      </span>
    </button>
  );
}

export function CollaborationSettings({ config, setConfig }: ConfigPageProps) {
  const { t } = useTranslation([
    "permissions",
    "adapters",
    "memory",
    "knowledge",
    "common",
  ]);
  const settings = config.collaboration ?? defaults;
  const enabled = settings.paradigm === "resurrection";
  const [confirm, setConfirm] = useState(false);
  const selector = useRef<HTMLDivElement>(null);
  const change = (patch: Partial<CollaborationConfig>) =>
    setConfig({ ...config, collaboration: { ...settings, ...patch } });
  const profiles = {
    default: { name: t("memory:profiles.default") },
    feishu: { name: t("memory:profiles.feishu") },
    ...config.memory.profiles,
  };
  const libraries = {
    default: { name: t("knowledge:defaultLibrary") },
    ...config.knowledge.libraries,
  };
  function close() {
    setConfirm(false);
    requestAnimationFrame(() =>
      selector.current
        ?.querySelector<HTMLButtonElement>('[role="switch"]')
        ?.focus(),
    );
  }
  return (
    <SettingSection
      title={t("collaboration.title")}
      help={t("collaboration.tip")}
    >
      <SettingRow wide label={t("collaboration.mode")}>
        <div className="collaboration-switch" ref={selector}>
          <ParadigmSwitch
            enabled={enabled}
            onChange={(next) => {
              if (next === enabled) return;
              if (next) setConfirm(true);
              else change({ paradigm: "pragmatism" });
            }}
          />
          <div className="paradigm-comparison">
            {(["isolated", "team"] as const).map((mode) => (
              <ul
                key={mode}
                className="paradigm-features"
                aria-label={t(`collaboration.${mode}Mode`)}
              >
                {(["memory", "files", "accounts", "boundary"] as const).map(
                  (topic) => (
                    <li key={topic}>
                      {t(`collaboration.${mode}Features.${topic}`)}
                    </li>
                  ),
                )}
              </ul>
            ))}
          </div>
        </div>
      </SettingRow>
      {enabled && (
        <>
          <SettingsFields
            value={settings}
            onChange={change}
            fields={[
              {
                key: "member_roles",
                kind: "multiselect",
                label: t("collaboration.roles"),
                help: t("collaboration.rolesHelp"),
                options: defaults.member_roles,
                optionLabels: Object.fromEntries(
                  defaults.member_roles.map((role) => [
                    role,
                    t(`adapters:dm.tiers.${role}`),
                  ]),
                ),
              },
            ]}
          />
          <SettingRow
            label={t("collaboration.groups")}
            description={t("collaboration.groupsHint")}
          >
            <Switch
              label={t("collaboration.groups")}
              value={settings.include_enabled_groups}
              onChange={(include_enabled_groups) =>
                change({ include_enabled_groups })
              }
            />
          </SettingRow>
        </>
      )}
      <details className="ui-details" open={enabled}>
        <summary>{t("collaboration.resources")}</summary>
        <SettingRow
          label={t("collaboration.memory")}
          description={t("collaboration.memoryHint")}
        >
          <ChoiceMenu
            label={t("collaboration.memory")}
            value={settings.unified_memory_profile}
            options={Object.entries(profiles).map(([value, p]) => ({
              value,
              label: p.name || value,
              title: value,
            }))}
            onChange={(unified_memory_profile) =>
              change({ unified_memory_profile })
            }
          />
        </SettingRow>
        <SettingRow label={t("collaboration.knowledge")}>
          <ChoiceMenu
            label={t("collaboration.knowledge")}
            value={settings.unified_knowledge_library}
            options={Object.entries(libraries).map(([value, p]) => ({
              value,
              label: p.name || value,
              title: value,
            }))}
            onChange={(unified_knowledge_library) =>
              change({ unified_knowledge_library })
            }
          />
        </SettingRow>
      </details>
      <ActionDialog
        open={confirm}
        onOpenChange={(open) => !open && close()}
        title={t("collaboration.confirmTitle")}
        closeLabel={t("common:close")}
      >
        <div className="collaboration-notice">
          <p>{t("collaboration.confirmIntro")}</p>
          <ul>
            <li>
              {t("collaboration.confirmMemory", {
                name: settings.unified_memory_profile,
              })}
            </li>
            <li>{t("collaboration.confirmFiles")}</li>
            <li>
              {t("collaboration.confirmKnowledge", {
                name: settings.unified_knowledge_library,
              })}
            </li>
            <li>{t("collaboration.confirmRoutines")}</li>
          </ul>
          <p>{t("collaboration.confirmGuard")}</p>
          <footer className="flex justify-end gap-2 flex-wrap">
            <button type="button" onClick={close}>
              {t("common:cancel")}
            </button>
            <button
              type="button"
              className="primary"
              onClick={() => {
                change({ paradigm: "resurrection" });
                close();
              }}
            >
              {t("collaboration.confirm")}
            </button>
          </footer>
        </div>
      </ActionDialog>
    </SettingSection>
  );
}
