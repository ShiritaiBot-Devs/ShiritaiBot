import {
  CloudDownload,
  LogOut,
  Monitor,
  Moon,
  RotateCw,
  Settings,
  Sun,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { desktop } from "../components/DesktopTitleBar";
import { DesktopUpdateAction } from "../features/updates/DesktopUpdateAction";
import type { Theme } from "../hooks/useAppearance";
import { IconButton } from "../ui/workspace";
export interface SystemRailProps {
  theme: Theme;
  onTheme: (theme: Theme) => void;
  online: boolean;
  version: string;
  restartDisabled: boolean;
  restarting: boolean;
  updateAvailable: boolean;
  updateBusy: boolean;
  onRestart: () => void;
  onUpdate: () => void;
  onLogout: () => void;
  openSettings: () => void;
}
export function SystemRail({
  theme,
  onTheme,
  online,
  restarting,
  updateAvailable,
  updateBusy,
  version,
  restartDisabled,
  onRestart,
  onUpdate,
  onLogout,
  openSettings,
}: SystemRailProps) {
  const { t } = useTranslation("shell");
  const Icon = { light: Sun, dark: Moon, system: Monitor }[theme];
  const status = t(
    restarting ? "restart.label" : online ? "status.online" : "status.offline",
  );
  return (
    <div className="studio-system" data-web={!desktop}>
      <div title={status} aria-label={status} className="studio-status">
        <i
          data-status={
            restarting ? "restarting" : online ? "online" : "offline"
          }
        />
        <small>{version}</small>
      </div>
      <IconButton
        label={t(`workspace.${theme}`)}
        onClick={() =>
          onTheme(
            theme === "light" ? "dark" : theme === "dark" ? "system" : "light",
          )
        }
      >
        <Icon size={20} />
      </IconButton>
      <IconButton label={t("pages.settings.label")} onClick={openSettings}>
        <Settings size={20} />
      </IconButton>
      {!desktop && (
        <IconButton
          label={t("restart.label")}
          onClick={onRestart}
          disabled={restartDisabled}
        >
          <RotateCw size={20} />
        </IconButton>
      )}
      {desktop ? (
        <DesktopUpdateAction busy={updateBusy} />
      ) : (
        <IconButton label={t("header.checkUpdate")} onClick={onUpdate}>
          <CloudDownload size={20} />
          {updateAvailable && <i className="studio-dirty" />}
        </IconButton>
      )}
      {!desktop && (
        <IconButton label={t("header.logout")} onClick={onLogout}>
          <LogOut size={20} />
        </IconButton>
      )}
    </div>
  );
}
