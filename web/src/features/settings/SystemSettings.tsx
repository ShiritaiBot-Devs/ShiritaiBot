import { CloudDownload, LogOut, RotateCw } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { Health } from "../../api/types";
import { ConfigTransfer } from "../../components/ConfigTransfer";
import { desktop } from "../../components/DesktopTitleBar";
import type { PageProps } from "../../pages/common";
import { useWorkspaceDraft } from "../../providers/ConfigDraftProvider";
import { StatusDot } from "../../ui/primitives";
import { SettingRow } from "../../ui/workspace";
import { DesktopUpdateAction } from "../updates/DesktopUpdateAction";
import { SettingSection } from "./SettingsFields";

export interface SystemActions {
  health?: Health;
  online: boolean;
  busy: boolean;
  restarting: boolean;
  updateAvailable: boolean;
  onRestart: () => void;
  onUpdate: () => void;
}

export function SystemSettings({
  client,
  act,
  health,
  online,
  busy,
  restarting,
  updateAvailable,
  onRestart,
  onUpdate,
  onLogout,
}: PageProps & SystemActions & { onLogout: () => void }) {
  const { t } = useTranslation(["shell", "update"]);
  const draft = useWorkspaceDraft();
  const restartUnsupported = health?.restart_available === false;
  return (
    <div className="settings-stack">
      <SettingSection
        title="ShiritaiBot"
        actions={
          <StatusDot
            tone={restarting ? "warning" : online ? "success" : "danger"}
          >
            {t(
              restarting
                ? "status.restarting"
                : online
                  ? "status.online"
                  : "status.offline",
            )}
          </StatusDot>
        }
      >
        <SettingRow
          label={t("update:currentVersion")}
          description={
            <>
              {health?.version && `v${health.version}`}
              {updateAvailable && ` · ${t("header.updateAvailable")}`}
            </>
          }
        >
          {desktop ? (
            <DesktopUpdateAction busy={busy || restarting} />
          ) : (
            <button
              type="button"
              className="ui-control"
              aria-label={t("header.checkUpdate")}
              onClick={onUpdate}
            >
              <CloudDownload size={14} aria-hidden="true" />
              {t("header.checkUpdate")}
            </button>
          )}
        </SettingRow>
        {!desktop && (
          <>
            <SettingRow
              label={t("restart.hint")}
              description={
                restartUnsupported
                  ? t("restart.unsupported")
                  : draft.dirty
                    ? t("config.unsaved")
                    : undefined
              }
            >
              <button
                type="button"
                className="ui-control"
                disabled={
                  busy ||
                  draft.dirty ||
                  restarting ||
                  !online ||
                  restartUnsupported
                }
                onClick={onRestart}
              >
                <RotateCw size={14} aria-hidden="true" />
                {t(restarting ? "restart.busy" : "restart.label")}
              </button>
            </SettingRow>
            <SettingRow label={t("header.webSession")}>
              <button type="button" className="ui-control" onClick={onLogout}>
                <LogOut size={14} aria-hidden="true" />
                {t("header.logout")}
              </button>
            </SettingRow>
          </>
        )}
      </SettingSection>
      {draft.config && (
        <ConfigTransfer
          client={client}
          act={act}
          dirty={draft.dirty}
          revision={draft.saved?.revision}
        />
      )}
    </div>
  );
}
