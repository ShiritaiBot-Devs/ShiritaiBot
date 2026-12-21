export type SttProtocol =
  | "openai_audio"
  | "deepseek_asr"
  | "dashscope_ws"
  | "openai_realtime"
  | "deepgram_ws"
  | "volcengine_ws"
  | "sherpa_onnx_ws";

export interface SttProvider {
  id: string;
  enabled: boolean;
  protocol: SttProtocol;
  base_url: string;
  api_key: string;
  model: string;
  language: string;
  prompt: string;
  extra: Record<string, unknown>;
  timeout: number;
  proxy: string;
  currency: "USD" | "CNY";
  price_per_minute: number;
}

export interface SttConfig {
  enabled: boolean;
  providers: SttProvider[];
  routes: Record<"batch" | "realtime", string[]>;
  language: string;
  auto_send: boolean;
  pet_default_voice: boolean;
  silence_auto_stop_ms: number;
  max_duration_seconds: number;
  max_audio_mb: number;
  post_polish: boolean;
  transcribe_im_voice: boolean;
}

export type VoiceMode = "batch" | "streaming";

export interface VoiceStatus {
  ready: boolean;
  mode: VoiceMode | null;
  auto_send: boolean;
  pet_default_voice: boolean;
  silence_auto_stop_ms: number;
  max_duration_seconds: number;
  max_audio_mb: number;
}

export interface VoiceResult {
  text: string;
  provider: string;
  duration_seconds: number;
  language: string;
}

export type VoiceEvent =
  | ({ type: "ready" } & Pick<
      VoiceStatus,
      "max_duration_seconds" | "max_audio_mb"
    > & { mode: VoiceMode })
  | { type: "partial" | "final"; segment_id: string; text: string }
  | { type: "reset" }
  | ({ type: "done" } & VoiceResult)
  | { type: "error"; code: string; message: string };

export interface TtsProvider {
  id: string;
  enabled: boolean;
  protocol: "openai_speech" | "deepseek_tts";
  base_url: string;
  api_key: string;
  model: string;
  voice: string;
  speed: number;
  timeout: number;
  proxy: string;
}

export interface TtsConfig {
  enabled: boolean;
  providers: TtsProvider[];
  route: string[];
  auto_play: "off" | "voice" | "all";
}
