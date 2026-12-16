import { CloudDownload } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNotice } from "../../hooks/useNotice";
import { useWorkspaceDraft } from "../../providers/ConfigDraftProvider";
import {
  desktop,
  type DesktopUpdateState,
} from "../../components/DesktopTitleBar";

export function UpdateAction({
  busy,
  onUpdate,
}: {
  busy: boolean;
  onUpdate: () => void;
}) {
  const { t } = useTranslation("shell");
  if (desktop) return <DesktopUpdateAction busy={busy} />;
  return (
    <button
      type="button"
      className="ui-control"
      aria-label={t("header.checkUpdate")}
      onClick={onUpdate}
    >
      <CloudDownload size={14} aria-hidden="true" />
      {t("header.checkUpdate")}
    </button>
  );
}

function DesktopUpdateAction({ busy }: { busy: boolean }) {
  const { t } = useTranslation("shell");
  const { succeed, fail, warn } = useNotice();
  const { dirty } = useWorkspaceDraft();
  const [state, setState] = useState<DesktopUpdateState>({ phase: "idle" });
  useEffect(() => {
    if (!desktop) return;
    let received = false;
    const unsubscribe = desktop.onUpdateState((next) => {
      received = true;
      setState(next);
    });
    void desktop
      .updateState()
      .then((next) => {
        if (!received) setState(next);
      })
      .catch(console.warn);
    return () => {
      received = true;
      unsubscribe();
    };
  }, []);
  const { phase, version, percent } = state;
  const available = phase === "available";
  const label = available
    ? t("desktop.installUpdate", { version })
    : phase === "downloading"
      ? t("desktop.downloading", { percent })
      : phase === "installing"
        ? t("desktop.installing")
        : phase === "checking"
          ? t("desktop.checking")
          : t("header.checkUpdate");
  async function click() {
    if (!desktop) return;
    if (phase === "manual") return desktop.action("releases");
    try {
      if (available) {
        if (dirty || busy)
          return warn(t(dirty ? "config.unsaved" : "busy.wait"));
        await desktop.installUpdate();
      } else {
        const next = await desktop.checkUpdate();
        if (next.phase === "current") succeed(t("desktop.current"));
        if (next.phase === "manual") desktop.action("releases");
      }
    } catch (error) {
      console.warn(error);
      fail(t(available ? "desktop.downloadFailed" : "desktop.checkFailed"));
    }
  }
  return (
    <button
      type="button"
      className="ui-control"
      aria-label={label}
      onClick={() => void click()}
      disabled={["checking", "downloading", "installing"].includes(phase)}
    >
      <CloudDownload size={14} aria-hidden="true" />
      {label}
    </button>
  );
}
