import i18n, { LOCALES, tx } from "../../i18n";
import { settingsGroups } from "../../router/workspaceNavigation";
import { limitSections, limitTabs } from "./limitFields";
import { desktop } from "../../components/DesktopTitleBar";
import {
  chatActions,
  globalActions,
  workspaceActions,
} from "../../lib/shortcuts";

const domains: Record<string, string[]> = {
  general: ["basicSettings"],
  models: ["provider", "model", "embeddingModel", "price", "vision"],
  channels: ["adapterCommon", "onebot", "adapter"],
  agents: ["subagentCommon", "codex", "claude", "dsh", "subagent", "addDirs"],
  persona: [
    "identity",
    "persona",
    "messageMerge",
    "outboundMessage",
    "context",
    "groupContext",
    "simpleInterject",
    "interjectLimit",
    "heartflow",
    "heartflowAdvanced",
    "emotion",
    "proactive",
  ],
  capabilities: ["policy"],
  tooling: ["mcpCommon", "mcpStdio", "mcpHttp", "mcpPolicy"],
  memory: ["memory"],
  knowledge: ["knowledge"],
  memes: ["meme"],
  search: ["webSearch", "webSearchProvider"],
};
const userTabs = {
  private: ["tabs.private", "allowlist", "ignore"],
  group: ["tabs.group"],
  tiers: [
    "tabs.tiers",
    "permissions",
    "quotaTitle",
    "personalMemory",
    "allowedModels",
    "allowGoal",
    "limits.max_sessions",
    "limits.max_routines",
    "limits.max_concurrent_turns",
    "limits.max_requests_per_minute",
    "limits.max_requests_per_day",
    "limits.max_tokens_per_day",
  ],
  access: [
    "tabs.access",
    "autoGroups",
    "mode",
    "defaultTier",
    "autoFriends",
    "welcome_message",
    "reject_reply",
    "autoBank",
    "publicPersonas",
  ],
};
const legacyAccessFields: Record<string, string> = {
  "tabs.group": "groups",
  allowlist: "friends",
  ignore: "ignore_users",
  autoGroups: "auto_enable_new_groups",
};
const extraFields: Record<string, string[]> = {
  voice: [
    "providers",
    "routes",
    "enabled",
    "language",
    "auto_send",
    "pet_default_voice",
    "silence_auto_stop_ms",
    "post_polish",
    "transcribe_im_voice",
    "ttsTitle",
    "max_duration_seconds",
    "api_key",
    "test",
    "trial",
  ].map((key) => "settings:voice." + key),
  shortcuts: [
    ...(desktop ? globalActions : []),
    ...workspaceActions,
    ...chatActions,
  ].map((action) => "settings:shortcuts." + action),
  general: [
    "common:language.label",
    "settings:language.botLabel",
    "settings:language.overridesTitle",
    "settings:desktop.closeBehavior",
    "settings:desktop.notifications",
    "settings:desktop.pet",
    "settings:desktop.launchAtLogin",
    "settings:desktop.dataDirectory",
  ],
  appearance: [
    "shell:workspace.colorMode",
    "shell:style.preset",
    "shell:style.accent",
    "shell:style.background",
    "shell:style.foreground",
    "shell:style.font",
    "shell:style.codeTheme",
  ],
  persona: [
    "fields:basicSettings.persona.label",
    "fields:workPrompt.body.label",
    "settings:persona.default",
    "settings:context.strategy",
    "settings:context.model",
    "settings:context.maxChars",
  ],
  security: [
    "shell:header.checkUpdate",
    "settings:transfer.export",
    "settings:transfer.import",
  ],
  collaboration: [
    "permissions:collaboration.mode",
    "permissions:collaboration.roles",
    "permissions:collaboration.isolatedMode",
    "permissions:collaboration.teamMode",
  ],
  capabilities: [
    "approvals:scope",
    "approvals:preset.configure",
    "approvals:mode.label",
    "approvals:sandbox.label",
    "approvals:preset.label",
    "shell:workspace.toolPolicy",
  ],
  tooling: ["shell:capabilities.mcp", "shell:capabilities.skills"],
  plugins: ["plugins:install.title", "plugins:reloadOne"],
  memory: ["memory:bindings.store", "memory:custom.title"],
  knowledge: ["knowledge:bindings.library", "knowledge:libraries.settings"],
  memes: ["memes:categories.title"],
};
export interface SettingResult {
  id: string;
  path: string;
  label: string;
  keywords: string;
  field?: string;
  tab?: string;
}
export function settingsIndex(): SettingResult[] {
  return settingsGroups.flatMap(({ id, entries }) => {
    const path = entries[0][0];
    const words = (key: string) =>
      LOCALES.map((lng) => i18n.t(key as never, { lng })).join(" ");
    const results: SettingResult[] = [
      {
        id,
        path,
        label: tx("shell:workspace." + id),
        keywords:
          path +
          " " +
          words("shell:workspace." + id) +
          " " +
          words("shell:workspace.intro." + id),
      },
    ];
    if (id === "limits") {
      for (const tab of limitTabs) {
        for (const field of Object.values(limitSections[tab]).flat()) {
          results.push({
            id,
            path,
            field: field.label,
            tab,
            label: tx(field.label),
            keywords: [
              field.key,
              words(field.label),
              words("settings:limits." + tab),
            ].join(" "),
          });
        }
      }
    }
    if (id === "users") {
      for (const [tab, keys] of Object.entries(userTabs)) {
        for (const key of keys) {
          const field = "adapters:dm." + key;
          const legacy = legacyAccessFields[key];
          const aliases = legacy
            ? [legacy, words("fields:onebot." + legacy + ".label")]
            : [];
          if (legacy && key !== "autoGroups")
            aliases.push(words("fields:adapter." + legacy + ".label"));
          results.push({
            id,
            path,
            tab,
            field,
            label: tx(field),
            keywords: [words(field), ...aliases].join(" "),
          });
        }
      }
    }
    for (const field of extraFields[id] ?? []) {
      results.push({
        id,
        path: field === "shell:capabilities.skills" ? "settings/skills" : path,
        field,
        label: tx(field),
        keywords: words(field),
        tab:
          id === "persona"
            ? field.includes("context.")
              ? "context"
              : "identity"
            : undefined,
      });
    }
    for (const domain of domains[id] ?? []) {
      const fields = i18n.getResource(i18n.language, "fields", domain) as
        Record<string, { label?: string }> | undefined;
      for (const [name, field] of Object.entries(fields ?? {})) {
        if (!field.label || (domain === "basicSettings" && name === "persona"))
          continue;
        const key = "fields:" + domain + "." + name + ".label";
        if (
          id === "channels" &&
          Object.values(legacyAccessFields).includes(name)
        )
          continue;
        const tab =
          id === "persona"
            ? ["identity", "persona"].includes(domain)
              ? "identity"
              : ["context", "messageMerge", "outboundMessage"].includes(domain)
                ? "context"
                : ["proactive", "emotion"].includes(domain)
                  ? "proactive"
                  : "groups"
            : undefined;
        results.push({
          id,
          path: domain.startsWith("mcp") ? "settings/mcp" : path,
          label: tx(key),
          field: key,
          tab,
          keywords: [name, domain, words(key)].join(" "),
        });
      }
    }
    return results;
  });
}
