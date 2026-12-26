import {
  createContext,
  useCallback,
  useContext,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";
import { Toast } from "../components/Toast";
import type { NoticeTone } from "../components/Toast";

export interface Notice {
  id: number;
  text: string;
  tone: NoticeTone;
}

const NoticeContext = createContext<{
  succeed: (text: string) => void;
  fail: (text: string) => void;
  warn: (text: string) => void;
  dismiss: () => void;
} | null>(null);

type DialogTarget = RefObject<HTMLElement | null>;
const DialogNotices = createContext<{
  register: (target: DialogTarget) => (shown?: number) => void;
  target?: DialogTarget;
  id?: number;
  toast: ReactNode;
} | null>(null);

// Render in the modal's own React tree so Radix can loop focus in both directions.
export function DialogNotice({
  submittedFrom,
}: {
  submittedFrom: DialogTarget;
}) {
  const context = useContext(DialogNotices);
  const register = context?.register;
  const active = context?.target === submittedFrom;
  const shown = useRef<number | undefined>(undefined);
  useLayoutEffect(() => {
    shown.current = active ? context.id : undefined;
  }, [active, context]);
  useLayoutEffect(() => {
    const remove = register?.(submittedFrom);
    return () => remove?.(shown.current);
  }, [register, submittedFrom]);
  return active ? context.toast : null;
}

export function NoticeProvider({ children }: { children: ReactNode }) {
  const [notice, setNotice] = useState<
    (Notice & { dialog?: DialogTarget }) | null
  >(null);
  const nextId = useRef(0);
  const dialogs = useRef(new Set<DialogTarget>());
  const register = useCallback((dialog: DialogTarget) => {
    dialogs.current.add(dialog);
    return (shown?: number) => {
      dialogs.current.delete(dialog);
      dialog.current = null;
      setNotice((current) => {
        if (current?.dialog !== dialog) return current;
        // An error raised during navigation (e.g. session expiry) may never have
        // reached this dialog. Keep it on the new page, but don't replay old errors.
        return current.id === shown ? null : { ...current, dialog: undefined };
      });
    };
  }, []);
  const show = useCallback((tone: NoticeTone, text: string) => {
    // Success often closes the submitting dialog in the same render.
    const dialog =
      tone === "success" ? undefined : Array.from(dialogs.current).at(-1);
    setNotice({ id: ++nextId.current, text, tone, dialog });
  }, []);
  const succeed = useCallback((text: string) => show("success", text), [show]);
  const fail = useCallback((text: string) => show("error", text), [show]);
  const warn = useCallback((text: string) => show("warning", text), [show]);
  const dismiss = useCallback(() => setNotice(null), []);

  const toast = notice && (
    <Toast
      key={notice.id}
      message={notice.text}
      tone={notice.tone}
      submittedFrom={notice.dialog}
      onDismiss={() =>
        setNotice((current) => (current === notice ? null : current))
      }
    />
  );

  return (
    <NoticeContext.Provider value={{ succeed, fail, warn, dismiss }}>
      <DialogNotices.Provider
        value={{ register, target: notice?.dialog, id: notice?.id, toast }}
      >
        {children}
      </DialogNotices.Provider>
      {!notice?.dialog && toast}
    </NoticeContext.Provider>
  );
}

export function useNotice() {
  const context = useContext(NoticeContext);
  if (!context) throw new Error("useNotice requires NoticeProvider");
  return context;
}
