import type { Protocol } from "../api/types";

export interface ProviderPreset {
  id: string;
  label: string;
  logo?:
    "openai" | "anthropic" | "gemini" | "xai" | "deepseek" | "zai" | "paratera";
  protocol: Protocol;
  base_url: string;
}

export const PROVIDER_PRESETS: ProviderPreset[] = [
  {
    id: "openai-compatible",
    label: "models:presets.openaiCompletions",
    protocol: "chat_completions",
    base_url: "",
  },
  {
    id: "responses-compatible",
    label: "models:presets.openaiResponses",
    protocol: "responses",
    base_url: "",
  },
  {
    id: "anthropic-compatible",
    label: "models:presets.anthropic",
    protocol: "anthropic",
    base_url: "",
  },
  { id: "systemone", label: "SystemOne", protocol: "systemone", base_url: "" },
  {
    id: "openai",
    label: "OpenAI API",
    logo: "openai",
    protocol: "responses",
    base_url: "https://api.openai.com/v1",
  },
  {
    id: "openai-subscription",
    label: "OpenAI Subscription",
    logo: "openai",
    protocol: "openai_subscription",
    base_url: "https://api.openai.com/v1",
  },
  {
    id: "anthropic",
    label: "Anthropic API",
    logo: "anthropic",
    protocol: "anthropic",
    base_url: "https://api.anthropic.com/v1",
  },
  {
    id: "gemini",
    label: "Gemini API",
    logo: "gemini",
    protocol: "gemini",
    base_url: "https://generativelanguage.googleapis.com/v1beta",
  },
  {
    id: "gemini-completions",
    label: "Gemini Completions",
    logo: "gemini",
    protocol: "chat_completions",
    base_url: "https://generativelanguage.googleapis.com/v1beta/openai",
  },
  {
    id: "xai",
    label: "Xai Responses",
    logo: "xai",
    protocol: "responses",
    base_url: "https://api.x.ai/v1",
  },
  {
    id: "deepseek",
    label: "Deepseek",
    logo: "deepseek",
    protocol: "chat_completions",
    base_url: "https://api.deepseek.com",
  },
  {
    id: "zai",
    label: "Z.ai",
    logo: "zai",
    protocol: "chat_completions",
    base_url: "https://api.z.ai/api/paas/v4",
  },
  {
    id: "paratera",
    label: "models:presets.paratera",
    logo: "paratera",
    protocol: "chat_completions",
    base_url: "https://llmapi.paratera.com",
  },
];
