import { useLayoutEffect, useRef } from "react";
import { useTranslation } from "react-i18next";

export function WelcomeAvatar({ autoPlay = false }: { autoPlay?: boolean }) {
  const { t } = useTranslation("chat");
  const sprite = useRef<HTMLSpanElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  useLayoutEffect(() => {
    const image = sprite.current!;
    const trigger = button.current!;
    const motion = matchMedia("(prefers-reduced-motion: reduce)");
    let entrancePending = !autoPlay;
    let previous: string | undefined;
    const gestures = getComputedStyle(image)
      .getPropertyValue("--avatar-gestures")
      .trim()
      .split(/\s+/);
    const sheet = new Image();
    sheet.src = "/avatar/avatar.png";
    let timer: number | undefined;

    function scheduleIdle() {
      window.clearTimeout(timer);
      if (!image.dataset.clip && !document.hidden && !motion.matches) {
        timer = window.setTimeout(playGesture, autoPlay ? 3_000 : 30_000);
      }
    }

    function play(clip: string) {
      window.clearTimeout(timer);
      image.dataset.clip = clip;
    }

    function playGesture() {
      const choices = gestures.filter((clip) => clip !== previous);
      previous = choices[Math.floor(Math.random() * choices.length)];
      play(previous);
    }

    function sync() {
      delete image.dataset.clip;
      if (
        sheet.complete &&
        sheet.naturalWidth &&
        !document.hidden &&
        entrancePending
      ) {
        entrancePending = false;
        if (!motion.matches) {
          play("appear");
          return;
        }
      }
      scheduleIdle();
    }

    const activity = [
      "pointermove",
      "pointerdown",
      "keydown",
      "wheel",
      "input",
    ];
    const listeners = new AbortController();
    const options = { signal: listeners.signal, passive: true, capture: true };
    if (!autoPlay) {
      for (const event of activity)
        window.addEventListener(event, scheduleIdle, options);
    }
    trigger.addEventListener("click", playGesture, options);
    document.addEventListener("visibilitychange", sync, options);
    motion.addEventListener("change", sync, options);
    image.addEventListener(
      "animationend",
      () => {
        delete image.dataset.clip;
        scheduleIdle();
      },
      options,
    );
    if (!sheet.complete) sheet.addEventListener("load", sync, options);
    sync();
    return () => {
      listeners.abort();
      window.clearTimeout(timer);
      delete image.dataset.clip;
    };
  }, [autoPlay]);

  return (
    <button
      ref={button}
      type="button"
      className="welcome-avatar"
      aria-label={t("workspace.playAvatar")}
    >
      <span ref={sprite} className="pixel-avatar" aria-hidden="true" />
    </button>
  );
}
