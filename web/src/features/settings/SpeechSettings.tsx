import { useEffect, useRef, useState } from "react";
import { Volume2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { TtsConfig, TtsProvider } from "../../api/voice";
import type { FieldSpec } from "../../config/schema";
import type { ConfigPageProps } from "../../pages/common";
import { ChoiceMenu } from "../../ui/ChoiceMenu";
import { OrderedRoute } from "../../ui/OrderedRoute";
import {
  SettingsCollection,
  useInstanceDraft,
} from "../../ui/SettingsCollection";
import { SettingRow, Switch } from "../../ui/workspace";
import {
  InstanceFields,
  SettingSection,
  SettingsFields,
} from "./SettingsFields";

const presets = {
  openai: {
    protocol: "openai_speech",
    base_url: "https://api.openai.com/v1",
    api_key: "env:OPENAI_API_KEY",
    model: "gpt-4o-mini-tts",
    voice: "alloy",
  },
  deepseek: {
    protocol: "deepseek_tts",
    base_url: "https://api.deepseek.com/v1",
    api_key: "env:DEEPSEEK_API_KEY",
    model: "",
    voice: "stella",
  },
} satisfies Record<
  string,
  Pick<TtsProvider, "protocol" | "base_url" | "api_key" | "model" | "voice">
>;

const fields: FieldSpec[] = [
  { key: "id", label: "settings:voice.id", kind: "text" },
  {
    key: "protocol",
    label: "settings:voice.protocol",
    kind: "select",
    options: ["openai_speech", "deepseek_tts"],
  },
  {
    key: "base_url",
    label: "settings:voice.base_url",
    kind: "text",
    full: true,
  },
  { key: "api_key", label: "settings:voice.api_key", kind: "secret" },
  { key: "model", label: "settings:voice.model", kind: "text" },
  { key: "voice", label: "settings:voice.ttsVoiceName", kind: "text" },
  {
    key: "speed",
    label: "settings:voice.ttsSpeed",
    kind: "number",
    min: 0.25,
    max: 4,
    step: 0.05,
  },
  {
    key: "timeout",
    label: "settings:voice.timeout",
    kind: "number",
    min: 5,
    max: 120,
  },
  { key: "proxy", label: "settings:voice.proxy", kind: "text" },
];

const settingsFields: FieldSpec[] = [
  { key: "enabled", label: "settings:voice.ttsEnabled", kind: "boolean" },
  {
    key: "auto_play",
    label: "settings:voice.ttsAutoPlay",
    kind: "select",
    options: ["off", "voice", "all"],
    optionLabels: {
      off: "settings:voice.ttsOff",
      voice: "settings:voice.ttsVoice",
      all: "settings:voice.ttsAll",
    },
  },
];

export function SpeechSettings({ config, setConfig, client }: ConfigPageProps) {
  const { t } = useTranslation("settings");
  const speech = config.tts;
  const update = (tts: TtsConfig) => setConfig({ ...config, tts });
  const [sample, setSample] = useState("");
  const [error, setError] = useState("");
  const [testing, setTesting] = useState(false);
  const request = useRef<AbortController | undefined>(undefined);
  const draft = useInstanceDraft(
    speech.providers,
    (providers, previous, replacement) => {
      const route = speech.route.flatMap((id) =>
        previous?.id === id ? (replacement ? [replacement.id] : []) : [id],
      );
      update({ ...speech, providers, route });
    },
  );
  useEffect(() => () => request.current?.abort(), []);
  useEffect(
    () => () => {
      if (sample) URL.revokeObjectURL(sample);
    },
    [sample],
  );

  function resetTest() {
    request.current?.abort();
    setTesting(false);
    setSample("");
    setError("");
  }

  async function test(provider: TtsProvider) {
    resetTest();
    const run = new AbortController();
    request.current = run;
    setTesting(true);
    try {
      const audio = await client.testTts(
        provider,
        t("voice.ttsSample"),
        run.signal,
      );
      if (!run.signal.aborted) setSample(URL.createObjectURL(audio));
    } catch (reason) {
      if (!run.signal.aborted)
        setError(
          reason instanceof Error ? reason.message : t("voice.testFailed"),
        );
    } finally {
      if (!run.signal.aborted) setTesting(false);
    }
  }

  function add(preset: string) {
    if (!(preset in presets)) return;
    let id = preset;
    let index = 2;
    while (speech.providers.some((provider) => provider.id === id))
      id = `${preset}-${index++}`;
    resetTest();
    draft.add({
      ...presets[preset as keyof typeof presets],
      id,
      enabled: true,
      speed: 1,
      timeout: 45,
      proxy: "",
    });
  }

  return (
    <div className="settings-stack">
      <SettingsCollection
        title={t("voice.ttsTitle")}
        icon={Volume2}
        empty={t("voice.ttsEmpty")}
        items={speech.providers.map((p) => ({
          id: p.id,
          subtitle: `${p.protocol} · ${p.voice}`,
          status: {
            tone: p.enabled ? "online" : "neutral",
            label: t(p.enabled ? "voice.on" : "voice.off"),
          },
        }))}
        index={draft.index}
        onSelect={(index) => {
          resetTest();
          draft.selectIndex(index);
        }}
        open={draft.open}
        onOpenChange={(open) => {
          resetTest();
          draft.setOpen(open);
        }}
        onRemove={draft.remove}
        actions={
          draft.item && (
            <Switch
              label={t("voice.ttsEnabled")}
              value={draft.item.enabled}
              onChange={(enabled) => draft.edit({ ...draft.item, enabled })}
            />
          )
        }
        add={
          <ChoiceMenu
            label={t("voice.add")}
            value=""
            onChange={add}
            options={[
              { value: "", label: "+ " + t("voice.add"), disabled: true },
              { value: "openai", label: "OpenAI" },
              { value: "deepseek", label: "DeepSeek" },
            ]}
          />
        }
      >
        {draft.item && (
          <>
            <InstanceFields
              fields={fields.filter(
                (field) =>
                  draft.item.protocol !== "deepseek_tts" ||
                  !["model", "speed"].includes(field.key),
              )}
              value={draft.item}
              onChange={draft.edit}
            />
            <SettingRow label={t("voice.ttsTest")} error={error || undefined}>
              <button
                type="button"
                className="ui-control"
                disabled={testing}
                onClick={() => void test(draft.item)}
              >
                {t(testing ? "voice.testing" : "voice.ttsTest")}
              </button>
            </SettingRow>
            {sample && (
              <SettingRow label={t("voice.ttsSampleLabel")} wide>
                <audio
                  className="voice-preview"
                  controls
                  src={sample}
                  aria-label={t("voice.ttsSampleLabel")}
                />
              </SettingRow>
            )}
          </>
        )}
      </SettingsCollection>
      <SettingSection title={t("voice.routes")}>
        <SettingsFields
          fields={settingsFields}
          value={speech}
          onChange={update}
        />
        <SettingRow label={t("voice.routeOrder")}>
          <ChoiceMenu
            label={t("voice.routeOrder")}
            value=""
            onChange={(id) =>
              update({ ...speech, route: [...speech.route, id] })
            }
            options={[
              { value: "", label: "+ " + t("voice.add"), disabled: true },
              ...speech.providers
                .filter((provider) => !speech.route.includes(provider.id))
                .map((provider) => ({
                  value: provider.id,
                  label: provider.id,
                  disabled: !provider.enabled,
                })),
            ]}
          />
        </SettingRow>
        <OrderedRoute
          ids={speech.route}
          label={t("voice.routeOrder")}
          onChange={(route) => update({ ...speech, route })}
          name={(id) => id}
        />
      </SettingSection>
    </div>
  );
}
