import clsx from "clsx";
import { ArrowDown, ArrowUp } from "lucide-react";
import type { ReactNode } from "react";
import { formatINR, formatPercent, formatSignedINR, pnlTone } from "../../utils/format";

const TONE_CLASS = {
  positive: "text-positive",
  negative: "text-negative",
  neutral: "text-ink-secondary",
} as const;

export function PnlValue({
  value,
  percent,
  className,
}: {
  value: string | null;
  percent?: string | null;
  className?: string;
}) {
  const tone = pnlTone(value);
  return (
    <span className={clsx("num", TONE_CLASS[tone], className)}>
      {formatSignedINR(value)}
      {percent != null && (
        <span className="ml-1.5 text-[0.85em] opacity-90">{formatPercent(percent)}</span>
      )}
    </span>
  );
}

export function Money({ value, className }: { value: string | null; className?: string }) {
  return <span className={clsx("num", className)}>{formatINR(value)}</span>;
}

export function StatusPill({ status }: { status: string }) {
  const styles: Record<string, { dot: string; text: string; label: string }> = {
    connected: { dot: "bg-positive", text: "text-positive", label: "Connected" },
    syncing: { dot: "bg-teal", text: "text-teal", label: "Syncing" },
    needs_reconnect: { dot: "bg-warning", text: "text-warning", label: "Needs reconnect" },
    error: { dot: "bg-negative", text: "text-negative", label: "Error" },
    disabled: { dot: "bg-ink-muted", text: "text-ink-muted", label: "Disabled" },
  };
  const s = styles[status] ?? styles.disabled!;
  return (
    <span className={clsx("inline-flex items-center gap-1.5 rounded-pill px-2 py-0.5 text-xs font-medium", s.text)}>
      <span className={clsx("h-1.5 w-1.5 rounded-full", s.dot)} />
      {s.label}
    </span>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={clsx("animate-pulse rounded bg-border/70", className)} />;
}

export function EmptyState({
  title,
  body,
  action,
}: {
  title: string;
  body: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center py-20 text-center">
      <div className="display text-[19px] font-semibold">{title}</div>
      <p className="mt-1.5 max-w-sm text-[13px] leading-relaxed text-ink-secondary">{body}</p>
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}

export function SectionHeading({ children }: { children: ReactNode }) {
  return (
    <h2 className="display mb-3 text-[18px] font-semibold tracking-tight text-ink">{children}</h2>
  );
}

/** Clickable table header showing the current sort direction. */
export function SortTh({
  label,
  active,
  dir,
  onClick,
  align = "left",
}: {
  label: ReactNode;
  active: boolean;
  dir: "asc" | "desc";
  onClick: () => void;
  align?: "left" | "right";
}) {
  return (
    <th
      onClick={onClick}
      aria-sort={active ? (dir === "asc" ? "ascending" : "descending") : "none"}
      className={clsx(
        "cursor-pointer select-none px-3 py-3 text-[11px] font-semibold uppercase tracking-[0.1em] hover:text-ink",
        align === "right" ? "text-right" : "text-left",
        active ? "text-ink" : "text-ink-muted",
      )}
    >
      <span className={clsx("inline-flex items-center gap-1", align === "right" && "flex-row-reverse")}>
        {label}
        {active && (dir === "asc" ? <ArrowUp size={11} /> : <ArrowDown size={11} />)}
      </span>
    </th>
  );
}
