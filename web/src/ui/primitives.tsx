import type { ComponentPropsWithoutRef, ReactNode } from "react";
import { clsx } from "clsx";
import "./primitives.css";

export function PageHeader({
  title,
  description,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <header className="ui-page-header">
      <h2>{title}</h2>
      {description && <p>{description}</p>}
      {children}
    </header>
  );
}

export function SectionHeader({
  title,
  actions,
  className,
}: {
  title: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <header className={clsx("ui-section-header", className)}>
      <h3>{title}</h3>
      {actions && <div className="ui-section-actions">{actions}</div>}
    </header>
  );
}

type ContainerProps = ComponentPropsWithoutRef<"div">;

export function Toolbar({ className, ...props }: ContainerProps) {
  return <div className={clsx("ui-toolbar", className)} {...props} />;
}

/** One direct child per metric, with a label and strong value. */
export function MetricStrip({ className, ...props }: ContainerProps) {
  return <div className={clsx("ui-metrics", className)} {...props} />;
}

export function StatusDot({
  tone = "muted",
  children,
}: {
  tone?: "success" | "warning" | "danger" | "muted";
  children: ReactNode;
}) {
  return (
    <span className="ui-status" data-tone={tone}>
      {children}
    </span>
  );
}
