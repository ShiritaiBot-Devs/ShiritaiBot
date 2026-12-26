import {
  createContext,
  useContext,
  useId,
  useRef,
  type ComponentPropsWithoutRef,
  type ReactNode,
} from "react";
import { ChevronRight, Info, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import * as Tooltip from "@radix-ui/react-tooltip";
import * as Popover from "@radix-ui/react-popover";
import * as Dialog from "@radix-ui/react-dialog";
import * as Toggle from "@radix-ui/react-switch";
import { DialogNotice } from "../hooks/useNotice";

export const WorkspaceActionsHost = createContext<HTMLDivElement | null>(null);
export const ModernWorkspace = createContext(false);
export const useModernWorkspace = () => useContext(ModernWorkspace);

export function IconButton({
  label,
  children,
  ...props
}: ComponentPropsWithoutRef<"button"> & { label: string }) {
  return (
    <Tooltip.Root>
      <Tooltip.Trigger asChild>
        <button
          type="button"
          aria-label={label}
          {...props}
          className={"work-icon " + (props.className ?? "")}
        >
          {children}
        </button>
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content sideOffset={4} className="work-tooltip">
          {label}
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}
export function OpenSettingsButton({
  name,
  onClick,
}: {
  name: string;
  onClick: () => void;
}) {
  const { t } = useTranslation("shell");
  return (
    <IconButton
      className="settings-forward"
      label={t("workspace.openItem", { name })}
      onClick={onClick}
    >
      <ChevronRight size={16} aria-hidden="true" />
    </IconButton>
  );
}

export function WorkspaceUI({ children }: { children: ReactNode }) {
  return (
    <ModernWorkspace.Provider value>
      <Tooltip.Provider delayDuration={350} skipDelayDuration={250}>
        {children}
      </Tooltip.Provider>
    </ModernWorkspace.Provider>
  );
}
export function HelpPopover({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <button type="button" className="work-info" aria-label={label}>
          <Info size={14} />
        </button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          sideOffset={6}
          collisionPadding={12}
          className="work-help"
          aria-label={label}
        >
          {children}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
export function SettingRow({
  label,
  icon,
  help,
  description,
  error,
  actions,
  wide,
  children,
}: {
  label: string;
  icon?: ReactNode;
  help?: string;
  description?: ReactNode;
  error?: ReactNode;
  actions?: ReactNode;
  wide?: boolean;
  children: ReactNode;
}) {
  const id = useId();
  const describedBy = [
    description && id + "-description",
    error && id + "-error",
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <div
      className={"setting-row" + (wide ? " setting-wide" : "")}
      role="group"
      aria-labelledby={id}
      aria-describedby={describedBy || undefined}
    >
      <div className="setting-copy">
        <div className="setting-label">
          {icon}
          <span id={id}>{label}</span>
          {help && <HelpPopover label={label}>{help}</HelpPopover>}
        </div>
        {description && (
          <small className="setting-description" id={id + "-description"}>
            {description}
          </small>
        )}
      </div>
      <div className="setting-value">
        {children}
        {actions}
        {error && (
          <small role="alert" id={id + "-error"} className="setting-error">
            {error}
          </small>
        )}
      </div>
    </div>
  );
}
export function Switch({
  disabled,
  label,
  value,
  onChange,
}: {
  disabled?: boolean;
  label: string;
  value: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <Toggle.Root
      disabled={disabled}
      className="work-switch"
      aria-label={label}
      checked={value}
      onCheckedChange={onChange}
    >
      <Toggle.Thumb />
    </Toggle.Root>
  );
}
export function ActionDialog({
  title,
  closeLabel,
  open,
  onOpenChange,
  trigger,
  onCloseAutoFocus,
  children,
}: {
  title: string;
  closeLabel: string;
  open: boolean;
  onOpenChange: (next: boolean) => void;
  trigger?: ReactNode;
  onCloseAutoFocus?: (event: Event) => void;
  children: ReactNode;
}) {
  const submittedFrom = useRef<HTMLElement | null>(null);
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      {trigger && <Dialog.Trigger asChild>{trigger}</Dialog.Trigger>}
      <Dialog.Portal>
        <Dialog.Overlay className="work-overlay" />
        <Dialog.Content
          onCloseAutoFocus={onCloseAutoFocus}
          className="work-dialog"
          aria-describedby={undefined}
          onClickCapture={(event) => {
            // Capture Enter submits and keyboard confirmations before the action
            // disables its button. Opening a menu or toggling a switch isn't a submit.
            const field = document.activeElement;
            const button = event.target;
            submittedFrom.current =
              event.detail === 0 &&
              button instanceof HTMLButtonElement &&
              !button.matches("[role], [aria-haspopup], [aria-pressed]") &&
              field instanceof HTMLElement &&
              event.currentTarget.contains(field) &&
              !field.closest(".toast")
                ? field
                : null;
          }}
        >
          <div className="work-dialog-heading">
            <Dialog.Title>{title}</Dialog.Title>
            <Dialog.Close asChild>
              <button
                type="button"
                className="work-icon"
                aria-label={closeLabel}
              >
                <X size={16} />
              </button>
            </Dialog.Close>
          </div>
          {children}
          {open && <DialogNotice submittedFrom={submittedFrom} />}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
