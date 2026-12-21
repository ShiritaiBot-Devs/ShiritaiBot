import { Mic, Square, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { useVoiceInput } from "../../hooks/useVoiceInput";
import { StatusDot } from "../../ui/primitives";
import { IconButton } from "../../ui/workspace";
import "./voice.css";

type Voice = ReturnType<typeof useVoiceInput>;

export function VoiceButton({
  voice,
  disabled,
}: {
  voice: Voice;
  disabled?: boolean;
}) {
  const { t } = useTranslation("composer");
  return (
    <IconButton
      className={voice.active ? "voice-mic voice-mic-active" : "voice-mic"}
      label={t(voice.active ? "voice.finish" : "voice.start")}
      disabled={disabled || (voice.active && !voice.canStop)}
      onClick={() => void (voice.active ? voice.stop() : voice.start())}
    >
      {voice.active ? <Square size={14} /> : <Mic size={16} />}
    </IconButton>
  );
}

export function VoiceCaption({
  voice,
  onCancel = voice.cancel,
}: {
  voice: Voice;
  onCancel?: () => void;
}) {
  const { t } = useTranslation("composer");
  if (voice.phase === "idle") return null;
  const seconds = Math.floor(voice.elapsedMs / 1000);
  const elapsed = [Math.floor(seconds / 60), seconds % 60]
    .map((unit) => String(unit).padStart(2, "0"))
    .join(":");
  const label = voice.phase === "listening" ? voice.mode : voice.phase;
  return (
    <div className="voice-caption">
      <div className="voice-caption-bar">
        <StatusDot
          tone={
            voice.error
              ? "danger"
              : voice.phase === "listening"
                ? "success"
                : "muted"
          }
        >
          <span role={voice.error ? "alert" : "status"}>
            {voice.error
              ? t("voice." + voice.error, { defaultValue: voice.error })
              : t(`voice.${label}`)}
          </span>
        </StatusDot>
        {voice.active && (
          <>
            <span className="voice-level" aria-hidden="true">
              {[0.6, 0.85, 1, 0.75, 0.5].map((weight) => (
                <i
                  key={weight}
                  style={{ height: 3 + 12 * voice.level * weight }}
                />
              ))}
            </span>
            <time>{elapsed}</time>
          </>
        )}
        <IconButton
          className="ui-quiet"
          label={t("voice.cancel")}
          onClick={onCancel}
        >
          <X size={15} />
        </IconButton>
      </div>
      {(voice.committed || voice.interim) && (
        <div className="voice-caption-text">
          {voice.committed} <span>{voice.interim}</span>
        </div>
      )}
    </div>
  );
}
