import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Mic } from "lucide-react";
import { useTranslation } from "react-i18next";
import { currentLocale } from "../../i18n";
import type { SttConfig, SttProvider } from "../../api/voice";
import type { FieldSpec } from "../../config/schema";
import { useVoiceInput } from "../../hooks/useVoiceInput";
import type { ConfigPageProps } from "../../pages/common";
import { ChoiceMenu } from "../../ui/ChoiceMenu";
import { OrderedRoute } from "../../ui/OrderedRoute";
import { SegmentedControl } from "../../ui/SegmentedControl";
import {
  SettingsCollection,
  useInstanceDraft,
} from "../../ui/SettingsCollection";
import { SettingRow, Switch } from "../../ui/workspace";
import { SpeechSettings } from "./SpeechSettings";
import { VoiceButton, VoiceCaption } from "../chat/VoiceCaption";
import {
  InstanceFields,
  SettingSection,
  SettingsFields,
} from "./SettingsFields";

const presets = [
  {
    id: "deepgram",
    name: "Deepgram Nova-3",
    protocol: "deepgram_ws",
    base_url: "https://api.deepgram.com/v1",
    api_key: "env:DEEPGRAM_API_KEY",
    model: "nova-3",
  },
  {
    id: "volcengine",
    name: "Volcengine Seed ASR",
    protocol: "volcengine_ws",
    base_url: "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async",
    api_key: "env:VOLCENGINE_ASR_API_KEY",
    model: "bigmodel",
  },
  {
    id: "sherpa",
    name: "sherpa-onnx",
    protocol: "sherpa_onnx_ws",
    base_url: "ws://127.0.0.1:6006",
    api_key: "",
    model: "Zipformer",
  },
  {
    id: "deepseek",
    name: "DeepSeek",
    protocol: "deepseek_asr",
    base_url: "https://api.deepseek.com/v1",
    api_key: "env:DEEPSEEK_API_KEY",
    model: "deepseek-asr",
  },
  {
    id: "bailian",
    name: "Alibaba Cloud Fun-ASR",
    protocol: "dashscope_ws",
    base_url: "wss://dashscope.aliyuncs.com/api-ws/v1/inference",
    api_key: "env:DASHSCOPE_API_KEY",
    model: "fun-asr-realtime",
  },
  {
    id: "siliconflow",
    name: "SiliconFlow SenseVoice",
    protocol: "openai_audio",
    base_url: "https://api.siliconflow.cn/v1",
    api_key: "env:SILICONFLOW_API_KEY",
    model: "FunAudioLLM/SenseVoiceSmall",
  },
  {
    id: "openai-realtime",
    name: "OpenAI Realtime",
    protocol: "openai_realtime",
    base_url: "https://api.openai.com/v1",
    api_key: "env:OPENAI_API_KEY",
    model: "gpt-live-transcribe",
  },
  {
    id: "openai",
    name: "OpenAI Whisper",
    protocol: "openai_audio",
    base_url: "https://api.openai.com/v1",
    api_key: "env:OPENAI_API_KEY",
    model: "whisper-1",
  },
  {
    id: "groq",
    name: "Groq Whisper Turbo",
    protocol: "openai_audio",
    base_url: "https://api.groq.com/openai/v1",
    api_key: "env:GROQ_API_KEY",
    model: "whisper-large-v3-turbo",
  },
  {
    id: "local",
    name: "Local OpenAI-compatible",
    protocol: "openai_audio",
    base_url: "http://127.0.0.1:8000/v1",
    api_key: "",
    model: "whisper-1",
  },
] satisfies (Pick<
  SttProvider,
  "id" | "protocol" | "base_url" | "api_key" | "model"
> & { name: string })[];

const providerFields: FieldSpec[] = [
  { key: "id", label: "settings:voice.id", kind: "text" },
  {
    key: "protocol",
    label: "settings:voice.protocol",
    kind: "select",
    options: [...new Set(presets.map((p) => p.protocol))],
  },
  {
    key: "base_url",
    label: "settings:voice.base_url",
    kind: "text",
    full: true,
  },
  { key: "api_key", label: "settings:voice.api_key", kind: "secret" },
  { key: "model", label: "settings:voice.model", kind: "text" },
  {
    key: "language",
    label: "settings:voice.language",
    kind: "text",
    placeholder: "zh / en",
  },
  {
    key: "prompt",
    label: "settings:voice.prompt",
    kind: "textarea",
    full: true,
  },
  { key: "extra", label: "settings:voice.extra", kind: "json", full: true },
  {
    key: "timeout",
    label: "settings:voice.timeout",
    kind: "number",
    min: 5,
    max: 300,
  },
  { key: "proxy", label: "settings:voice.proxy", kind: "text" },
  {
    key: "currency",
    label: "settings:voice.currency",
    kind: "select",
    options: ["USD", "CNY"],
  },
  {
    key: "price_per_minute",
    label: "settings:voice.price_per_minute",
    kind: "number",
    min: 0,
    max: 100,
    step: 0.0001,
  },
];

const interactionFields: FieldSpec[] = [
  ...(
    [
      "enabled",
      "auto_send",
      "pet_default_voice",
      "post_polish",
      "transcribe_im_voice",
    ] as const
  ).map((key) => ({
    key,
    kind: "boolean" as const,
    label: "settings:voice." + key,
  })),
  {
    key: "language",
    label: "settings:voice.language",
    kind: "select",
    options: ["", "zh", "en", "ja", "ko"],
    optionLabels: { "": "settings:voice.automatic" },
  },
  {
    key: "silence_auto_stop_ms",
    label: "settings:voice.silence_auto_stop_ms",
    kind: "number",
    min: 0,
    max: 10000,
    step: 100,
    description: "settings:voice.silenceHelp",
  },
  {
    key: "max_duration_seconds",
    label: "settings:voice.max_duration_seconds",
    kind: "number",
    min: 5,
    max: 600,
  },
  {
    key: "max_audio_mb",
    label: "settings:voice.max_audio_mb",
    kind: "number",
    min: 1,
    max: 100,
  },
];

function streams(provider: SttProvider) {
  return (
    provider.protocol !== "openai_audio" && provider.protocol !== "deepseek_asr"
  );
}

function isBatch(provider: SttProvider) {
  return (
    !streams(provider) ||
    (provider.protocol === "deepgram_ws" && !provider.model.startsWith("flux"))
  );
}

export function VoiceSettings(props: ConfigPageProps) {
  const { config, setConfig, client } = props;
  const { t } = useTranslation("settings");
  const [tab, setTab] = useState<"providers" | "routes" | "tts">(() => {
    const field =
      new URLSearchParams(location.hash.split("?")[1]).get("field") ?? "";
    if (field.startsWith("settings:voice.tts")) return "tts";
    if (interactionFields.some(({ label }) => label === field)) return "routes";
    return "providers";
  });
  const voiceConfig = config.stt;
  const update = (stt: SttConfig) => setConfig({ ...config, stt });
  const [result, setResult] = useState("");
  const [testing, setTesting] = useState(false);
  const status = useQuery({
    queryKey: ["stt-status"],
    queryFn: () => client.sttStatus(),
    refetchInterval: 5000,
  }).data;
  const trial = useVoiceInput(client, status, setResult, tab);
  const draft = useInstanceDraft(
    voiceConfig.providers,
    (providers, previous, replacement) => {
      const routes = { ...voiceConfig.routes };
      if (previous && previous.id !== replacement?.id) {
        for (const key of ["batch", "realtime"] as const)
          routes[key] = routes[key].flatMap((id) =>
            id === previous.id ? (replacement ? [replacement.id] : []) : [id],
          );
      }
      update({ ...voiceConfig, providers, routes });
    },
  );
  function add(id: string) {
    const preset = presets.find((p) => p.id === id);
    const llm = config.providers.find((p) => "llm:" + p.id === id);
    if (!preset && !llm) return;
    const base = preset?.id ?? llm?.id ?? "stt";
    let next = base;
    let suffix = 2;
    while (voiceConfig.providers.some((p) => p.id === next))
      next = `${base.slice(0, 120)}-${suffix++}`;
    draft.add({
      enabled: true,
      id: next,
      protocol: preset?.protocol ?? "openai_audio",
      base_url: preset?.base_url ?? llm?.base_url ?? "",
      api_key: preset?.api_key ?? llm?.api_key ?? "",
      model: preset?.model ?? "whisper-1",
      language: "",
      prompt: "",
      extra: {},
      timeout: 60,
      proxy: llm?.proxy ?? "",
      currency: "USD",
      price_per_minute: 0,
    });
    setResult("");
  }
  async function test(provider: SttProvider) {
    setTesting(true);
    setResult("");
    try {
      const response = await client.testStt(provider);
      setResult(response.text || t("voice.testOk"));
    } catch (error) {
      setResult(error instanceof Error ? error.message : t("voice.testFailed"));
    } finally {
      setTesting(false);
    }
  }
  const label = (p: SttProvider) => `${p.id} · ${p.model}`;
  return (
    <div className="settings-stack">
      <SegmentedControl
        label={t("voice.title")}
        value={tab}
        options={[
          { value: "providers", label: t("voice.providers") },
          { value: "routes", label: t("voice.routes") },
          { value: "tts", label: t("voice.ttsTitle") },
        ]}
        onChange={(value) => {
          trial.cancel();
          setResult("");
          setTab(value);
        }}
      />
      {tab === "tts" ? (
        <SpeechSettings {...props} />
      ) : tab === "providers" ? (
        <>
          <SettingsCollection
            title={t("voice.providers")}
            items={voiceConfig.providers.map((p) => ({
              id: p.id,
              name: p.id,
              subtitle: `${p.protocol} · ${p.model}`,
              status: {
                tone: p.enabled ? "online" : "neutral",
                label: t(p.enabled ? "voice.on" : "voice.off"),
              },
            }))}
            icon={Mic}
            empty={t("voice.empty")}
            open={draft.open}
            onOpenChange={(open) => {
              setResult("");
              draft.setOpen(open);
            }}
            index={draft.index}
            onSelect={(index) => {
              setResult("");
              draft.selectIndex(index);
            }}
            onRemove={draft.remove}
            actions={
              draft.item && (
                <Switch
                  label={t("voice.enabled")}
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
                  ...presets.map((p) => ({
                    value: p.id,
                    label: p.name,
                    group: t("voice.presets"),
                  })),
                  ...config.providers
                    .filter((p) =>
                      ["chat_completions", "responses"].includes(p.protocol),
                    )
                    .map((p) => ({
                      value: "llm:" + p.id,
                      label: p.id,
                      group: t("voice.reuse"),
                    })),
                ]}
              />
            }
          >
            {draft.item && (
              <>
                <InstanceFields
                  fields={providerFields}
                  value={draft.item}
                  onChange={draft.edit}
                />
                <SettingRow
                  label={t("voice.test")}
                  description={t("voice.testHint")}
                >
                  <button
                    type="button"
                    className="ui-control"
                    disabled={testing}
                    onClick={() => void test(draft.item)}
                  >
                    {t(testing ? "voice.testing" : "voice.test")}
                  </button>
                </SettingRow>
              </>
            )}
          </SettingsCollection>
          <SettingSection title={t("voice.trial")} help={t("voice.trialHint")}>
            <SettingRow
              label={t("voice.trial")}
              description={
                !status?.ready ? t("voice.trialUnavailable") : undefined
              }
            >
              <VoiceButton voice={trial} disabled={!status?.ready} />
            </SettingRow>
            <VoiceCaption voice={trial} />
          </SettingSection>
          {result && (
            <p
              role="status"
              className="voice-caption-text"
              lang={currentLocale()}
            >
              {result}
            </p>
          )}
        </>
      ) : (
        <>
          <SettingSection title={t("voice.routes")}>
            <SettingsFields
              fields={interactionFields}
              value={voiceConfig}
              onChange={update}
            />
          </SettingSection>
          <SettingSection title={t("voice.routeOrder")}>
            {(["realtime", "batch"] as const).map((key) => {
              const ids = voiceConfig.routes[key];
              const change = (next: string[]) =>
                update({
                  ...voiceConfig,
                  routes: { ...voiceConfig.routes, [key]: next },
                });
              return (
                <div key={key} className="model-route">
                  <SettingRow
                    label={t(`voice.${key}`)}
                    description={t(`voice.${key}Hint`)}
                  >
                    <ChoiceMenu
                      label={t(`voice.${key}`)}
                      value=""
                      onChange={(id) => change([...ids, id])}
                      options={[
                        {
                          value: "",
                          label: "+ " + t("voice.add"),
                          disabled: true,
                        },
                        ...voiceConfig.providers
                          .filter(
                            (p) =>
                              !ids.includes(p.id) &&
                              (key !== "batch" || isBatch(p)),
                          )
                          .map((p) => ({
                            value: p.id,
                            label: `${label(p)} · ${t(key === "realtime" && streams(p) ? "voice.streamMode" : "voice.batchMode")}`,
                            disabled: !p.enabled,
                          })),
                      ]}
                    />
                  </SettingRow>
                  <OrderedRoute
                    ids={ids}
                    label={t(`voice.${key}`)}
                    onChange={change}
                    name={(id) => {
                      const p = voiceConfig.providers.find((p) => p.id === id);
                      return p ? label(p) : id;
                    }}
                  />
                </div>
              );
            })}
          </SettingSection>
        </>
      )}
    </div>
  );
}
