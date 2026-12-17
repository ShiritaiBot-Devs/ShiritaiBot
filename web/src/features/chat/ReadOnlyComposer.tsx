import * as Popover from "@radix-ui/react-popover";
import { useQuery } from "@tanstack/react-query";
import { ArrowUp, ChevronDown, Settings2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../../api/client";
import { PRESETS } from "../../lib/composer";
import { matchPreset } from "../../lib/permissions";
import { ContextGauge } from "./Composer";
import { usersPath } from "../../router/workspaceNavigation";

export function ReadOnlyComposer({
  client,
  session,
  groupEnabled,
}: {
  client: ApiClient;
  session: string;
  groupEnabled?: boolean;
}) {
  const { t } = useTranslation(["composer", "chat", "shell", "adapters"]);
  const { data, error, isPending } = useQuery({
    queryKey: ["session-composer", session],
    queryFn: () => client.sessionComposer(session),
    refetchInterval: 10000,
  });
  const config = data?.config;
  const preset = config && (config.preset ?? matchPreset(config.risks));
  const presetLabel =
    PRESETS.find((item) => item.value === preset)?.label ?? t("custom");
  const routeNames: Record<string, string> = {
    chat: "Chat",
    agent: "Agent Work",
    agent_chat: "Agent Chat",
  };
  const label = t("sessionConfig");
  return (
    <div className="thread-composer">
      {groupEnabled === false && (
        <p className="thread-group-disabled" role="status">
          {t("groupDisabled", {
            adapter: session.split(":")[1],
            id: session.split(":")[2],
          })}{" "}
          <a href={"#/" + usersPath(session.split(":")[1], "group")}>
            {t("shell:workspace.users")} → {t("adapters:dm.tabs.group")}
          </a>
        </p>
      )}
      <textarea
        disabled
        rows={1}
        aria-label={t("message")}
        placeholder={t("readOnly")}
      />
      <div className="thread-composer-bar">
        <Popover.Root>
          <Popover.Trigger
            className="thread-chip"
            aria-label={label}
            title={label}
          >
            <Settings2 size={15} />
            <span>
              {config
                ? Object.values(config.routes)[0]?.[0] || t("defaultRoute")
                : label}
            </span>
            <ChevronDown size={12} />
          </Popover.Trigger>
          <Popover.Portal>
            <Popover.Content
              className="thread-menu thread-context"
              align="start"
              sideOffset={8}
            >
              <strong>{label}</strong>
              {error ? (
                <span role="alert">{error.message}</span>
              ) : config ? (
                <>
                  {Object.entries(config.routes).map(([route, models]) => (
                    <span key={route}>
                      {routeNames[route]} ·{" "}
                      {models.join(" → ") || t("noModels")}
                    </span>
                  ))}
                  <span>
                    {t("reviewMode")} ·{" "}
                    <span data-preset={preset}>{presetLabel}</span>
                  </span>
                  <span>{t("budgetValue", { count: data.budget })}</span>
                </>
              ) : (
                <span>
                  {t(
                    isPending ? "chat:workspace.loading" : "configUnavailable",
                  )}
                </span>
              )}
            </Popover.Content>
          </Popover.Portal>
        </Popover.Root>
        <div className="thread-composer-submit">
          <ContextGauge
            client={client}
            session={session}
            budget={data?.budget}
          />
          <button
            type="button"
            disabled
            className="thread-send"
            aria-label={t("send")}
          >
            <ArrowUp size={18} />
          </button>
        </div>
      </div>
    </div>
  );
}
