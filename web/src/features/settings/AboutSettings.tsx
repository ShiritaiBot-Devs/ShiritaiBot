import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../../api/client";
import { WorkspaceWordmark } from "../../components/WorkspaceWordmark";
import { desktop } from "../../components/DesktopTitleBar";
import { formatDateTime } from "../../lib/utils";
import { WelcomeAvatar } from "../chat/avatar/WelcomeAvatar";
import { UpdateAction } from "../updates/UpdateAction";
import type { SystemActions } from "./SystemSettings";
import "./about.css";

declare const __WEB_BUILD_TIME__: string | null;

export function AboutSettings({
  client,
  system,
}: {
  client: ApiClient;
  system: SystemActions;
}) {
  const { t } = useTranslation("settings");
  const { health, busy, restarting, onUpdate } = system;
  const status = useQuery({
    queryKey: ["update", "status", health?.instance_id],
    queryFn: () => client.updateStatus(),
    enabled: !desktop && system.online && !restarting,
    retry: false,
  });
  const deployed = status.data?.current.deployed_at;
  const timestamp = deployed || __WEB_BUILD_TIME__;
  return (
    <div className="about-settings">
      <WelcomeAvatar autoPlay />
      <h1>
        <WorkspaceWordmark />
      </h1>
      <p className="about-tagline">{t("about.tagline")}</p>
      <p className="about-version">
        {health?.version && <span>v{health.version}</span>}
        {timestamp && (
          <span>
            {t(deployed ? "about.updated" : "about.built")}{" "}
            <time dateTime={timestamp}>{formatDateTime(timestamp)}</time>
          </span>
        )}
      </p>
      <UpdateAction busy={busy || restarting} onUpdate={onUpdate} />
      <p className="about-license">{t("about.license")}</p>
      <p className="about-credit">
        {t("about.developBy")}{" "}
        <a
          href="https://github.com/ShiritaiBot-Devs/"
          target="_blank"
          rel="noreferrer noopener"
        >
          ShiritaiBot Devs
        </a>
      </p>
    </div>
  );
}
