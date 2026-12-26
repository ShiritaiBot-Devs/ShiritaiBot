import { AlertCircle, CheckCircle2, TriangleAlert, X } from "lucide-react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type TouchEvent,
} from "react";
import { createPortal } from "react-dom";
import i18n from "../i18n";
import { ScrollArea } from "../ui/ScrollArea";

export type NoticeTone = "success" | "error" | "warning";

type PauseReason = "pointer" | "touch" | "focus" | "hidden";
type ToastState = "open" | "paused" | "fading" | "closed";

function readingTime(text: HTMLElement, tone: NoticeTone) {
  // Use the rendered lines so narrow screens and translated text get more time.
  const lineHeight = parseFloat(getComputedStyle(text).lineHeight);
  if (Math.round(text.scrollHeight / lineHeight) > 2) return 4500;
  return tone === "success" ? 2000 : 3000;
}

export function Toast({
  message,
  tone = "success",
  onDismiss,
}: {
  message: string;
  tone?: NoticeTone;
  onDismiss: () => void;
}) {
  const root = useRef<HTMLDivElement>(null);
  const text = useRef<HTMLDivElement>(null);
  const opener = useRef(document.activeElement);
  const [state, setState] = useState<ToastState>("open");
  const holds = useRef(new Set<PauseReason>());
  const pause = useCallback((reason: PauseReason, active: boolean) => {
    // Record the interaction synchronously, even on the last frame of a fade.
    if (active) holds.current.add(reason);
    else holds.current.delete(reason);
    const next = holds.current.size ? "paused" : "open";
    setState((current) => (current === "closed" ? current : next));
  }, []);

  useEffect(() => {
    const sync = () => pause("hidden", document.hidden);
    sync();
    document.addEventListener("visibilitychange", sync);
    return () => document.removeEventListener("visibilitychange", sync);
  }, [pause]);

  useLayoutEffect(() => {
    if (state !== "open") return;
    const timer = setTimeout(
      () => {
        // The next notice can appear beneath a stationary mouse.
        if (
          matchMedia("(hover: hover)").matches &&
          root.current?.matches(":hover")
        ) {
          pause("pointer", true);
        } else if (!holds.current.size) {
          setState("fading");
        }
      },
      readingTime(text.current!, tone),
    );
    return () => clearTimeout(timer);
  }, [state, tone, pause]);

  useLayoutEffect(() => {
    if (state !== "fading" && state !== "closed") return;
    // Keep the whole toast interactive until its actual opacity transition ends.
    const fade = root
      .current!.getAnimations()
      .find(
        (animation) =>
          animation instanceof CSSTransition &&
          animation.transitionProperty === "opacity",
      );
    if (!fade) {
      onDismiss();
      return;
    }
    let active = true;
    const finish = () => {
      if (active && (state === "closed" || !holds.current.size)) onDismiss();
    };
    void fade.finished.then(finish, finish);
    return () => {
      active = false;
    };
  }, [state, onDismiss]);

  function syncTouches(event: TouchEvent<HTMLDivElement>) {
    const touching = Array.from(event.touches).some(
      ({ target }) =>
        target instanceof Node && event.currentTarget.contains(target),
    );
    pause("touch", touching);
  }

  const Icon =
    tone === "error"
      ? AlertCircle
      : tone === "warning"
        ? TriangleAlert
        : CheckCircle2;
  return createPortal(
    <div
      ref={root}
      role={tone === "success" ? "status" : "alert"}
      className={`toast toast--${tone}`}
      aria-atomic="true"
      inert={state === "closed"}
      data-motion-state={state}
      // A toast above a modal must not count as a click outside that modal.
      onPointerDown={(event) => event.stopPropagation()}
      onPointerOver={(event) => {
        if (event.pointerType !== "touch") pause("pointer", true);
      }}
      onPointerLeave={(event) => {
        if (event.pointerType !== "touch") pause("pointer", false);
      }}
      onTouchStart={syncTouches}
      onTouchEnd={syncTouches}
      onTouchCancel={syncTouches}
      onFocus={(event) =>
        pause("focus", event.target.matches(":focus-visible"))
      }
      onBlur={() => pause("focus", false)}
    >
      <Icon size={18} aria-hidden="true" className="toast-icon" />
      <ScrollArea
        className="toast-message"
        ref={text}
        onWheel={(event) => event.stopPropagation()}
        onTouchMove={(event) => event.stopPropagation()}
      >
        {message}
      </ScrollArea>
      <button
        type="button"
        aria-label={i18n.t("toast.dismiss")}
        onClick={(event) => {
          setState("closed");
          if (
            event.detail === 0 &&
            opener.current instanceof HTMLElement &&
            opener.current.isConnected
          )
            opener.current.focus({ preventScroll: true });
        }}
      >
        <X size={16} />
      </button>
    </div>,
    document.body,
  );
}
