import clsx from "clsx";
import type { ReactNode } from "react";
import { formatINR, formatSignedINR, pnlTone } from "../../utils/format";

export function Segmented<T extends string>({
  options,
  value,
  onChange,
}: {
  options: readonly { id: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div className="inline-flex min-w-max gap-0.5 rounded-pill border border-border/70 bg-surface-subtle p-0.5">
      {options.map((option) => (
        <button
          key={option.id}
          type="button"
          onClick={() => onChange(option.id)}
          className={clsx(
            "rounded-pill px-3.5 py-1.5 text-xs font-medium transition-colors",
            value === option.id ? "bg-teal text-white" : "text-ink-muted hover:bg-surface hover:text-ink",
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export function Table({ head, children }: { head: ReactNode[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-max text-[13px]">
        <thead>
          <tr className="border-b border-border/70 text-left text-[11px] font-semibold uppercase tracking-[0.08em] text-ink-muted">
            {head.map((h, i) => (
              <th key={i} className={clsx("px-3 py-2.5", i > 0 && "text-right")}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-border/50">{children}</tbody>
      </table>
    </div>
  );
}

export function Td({
  children,
  first,
  className,
}: {
  children: ReactNode;
  first?: boolean;
  className?: string;
}) {
  return (
    <td className={clsx("num whitespace-nowrap px-3 py-2.5", !first && "text-right", className)}>
      {children}
    </td>
  );
}

export function Pct({ value, digits = 2 }: { value: string | number | null | undefined; digits?: number }) {
  if (value == null) return <span className="text-ink-muted">—</span>;
  const n = Number(value);
  return (
    <span className={clsx(n > 0 && "text-positive", n < 0 && "text-negative")}>
      {n.toFixed(digits)}%
    </span>
  );
}

export function SignedMoney({ value }: { value: string | number | null | undefined }) {
  if (value == null) return <span className="text-ink-muted">—</span>;
  const tone = pnlTone(String(value));
  return (
    <span className={clsx(tone === "positive" && "text-positive", tone === "negative" && "text-negative")}>
      {formatSignedINR(value)}
    </span>
  );
}

export function Price({ value }: { value: string | null | undefined }) {
  return <>{value == null ? "—" : formatINR(value).replace("₹", "")}</>;
}

export function Metric({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0 px-4 py-3.5">
      <div className="text-[11px] font-semibold uppercase tracking-[0.1em] text-ink-muted">{label}</div>
      <div className="display num mt-1 text-[17px] font-semibold">{children}</div>
    </div>
  );
}

export function shortDate(iso: string): string {
  return new Date(iso).toLocaleDateString("en-IN", { day: "2-digit", month: "short" });
}

export function shortDateTime(iso: string): string {
  return new Date(iso).toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}
