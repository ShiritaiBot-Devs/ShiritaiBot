import { AlertCircle, CheckCircle2, TriangleAlert, X } from "lucide-react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type RefObject,
  type TouchEvent,
} from "react";
import { createPortal } from "react-dom";
import i18n from "../i18n";
import { ScrollArea } from "../ui/ScrollArea";

export type NoticeTone = "success" | "error" | "warning";

type PauseReason = "pointer" | "touch" | "focus" | "hidden";
type ToastState = "open" | "paused" | "fading" | "closed";

const LONG_READING_TIME = 4500;

function readingTime(text: HTMLElement, tone: NoticeTone) {
  // Use the rendered lines so narrow screens and translated text get more time.
  const lineHeight = parseFloat(getComputedStyle(text).lineHeight);
  if (Math.round(text.scrollHeight / lineHeight) > 2) return LONG_READING_TIME;
  return tone === "success" ? 2000 : 3000;
}

export function Toast({
  message,
  tone = "success",
  onDismiss,
  submittedFrom,
}: {
  message: string;
  tone?: NoticeTone;
  onDismiss: () => void;
  submittedFrom?: RefObject<HTMLElement | null>;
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

  useLayoutEffect(() => {
    if (!submittedFrom) return;
    // The top layer keeps an in-dialog notification clear of transformed, scrolling panels.
    root.current!.showPopover?.();
    const field = submittedFrom.current;
    submittedFrom.current = null;
    if (
      field?.isConnected &&
      (document.activeElement === field ||
        document.activeElement === document.body)
    ) {
      opener.current = field;
      text.current!.focus();
    }
  }, [submittedFrom]);

  useEffect(() => {
    const sync = () => pause("hidden", document.hidden);
    sync();
    document.addEventListener("visibilitychange", sync);
    return () => document.removeEventListener("visibilitychange", sync);
  }, [pause]);

  useLayoutEffect(() => {
    if (state !== "open") return;
    const content = text.current!;
    const started = performance.now();
    const duration = readingTime(content, tone);
    const fade = () => {
      // The next notice can appear beneath a stationary mouse.
      if (
        matchMedia("(hover: hover)").matches &&
        root.current?.matches(":hover")
      ) {
        pause("pointer", true);
      } else if (!holds.current.size) {
        setState("fading");
      }
    };
    let timer = window.setTimeout(fade, duration);
    // Reflow may need the longer reading time, but resizing must not restart the clock.
    const observer = new ResizeObserver(() => {
      const next = readingTime(content, tone);
      if (next <= duration) return;
      observer.disconnect();
      clearTimeout(timer);
      timer = window.setTimeout(fade, next - (performance.now() - started));
    });
    if (duration < LONG_READING_TIME) observer.observe(content);
    return () => {
      observer.disconnect();
      clearTimeout(timer);
    };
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
  const toast = (
    <div
      popover={submittedFrom ? "manual" : undefined}
      ref={root}
      role={tone === "success" ? "status" : "alert"}
      className={`toast toast--${tone}`}
      aria-atomic="true"
      inert={state === "closed"}
      data-motion-state={state}
      // A toast above a modal must not count as a click outside that modal.
      onPointerDown={
        submittedFrom ? undefined : (event) => event.stopPropagation()
      }
      onPointerOver={(event) => {
        if (event.pointerType !== "touch") pause("pointer", true);
      }}
      onPointerLeave={(event) => {
        if (event.pointerType !== "touch") pause("pointer", false);
      }}
      onTouchStart={syncTouches}
      onTouchEnd={syncTouches}
      onTouchCancel={syncTouches}
      onFocus={(event) => {
        const from = event.relatedTarget;
        if (
          submittedFrom &&
          from instanceof HTMLElement &&
          !event.currentTarget.contains(from)
        ) {
          opener.current = from;
        }
        pause("focus", event.target.matches(":focus-visible"));
      }}
      onBlur={() => pause("focus", false)}
    >
      <Icon size={18} aria-hidden="true" className="toast-icon" />
      <ScrollArea
        className="toast-message"
        tabIndex={submittedFrom ? 0 : undefined}
        ref={text}
        onWheel={(event) => event.stopPropagation()}
        onTouchMove={(event) => event.stopPropagation()}
      >
        {message}
      </ScrollArea>
      <button
        type="button"
        tabIndex={0}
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
    </div>
  );
  return submittedFrom ? toast : createPortal(toast, document.body);
}
