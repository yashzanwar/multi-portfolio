import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Eye, EyeOff, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { EmptyState, Skeleton } from "../components/common/primitives";
import { HoldingDetailDrawer } from "../components/holdings/HoldingDetailDrawer";
import { HoldingsTable } from "../components/holdings/HoldingsTable";
import { api } from "../services/api";
import { formatINRCompact, formatPercent, formatSignedINR, pnlTone } from "../utils/format";

const FILTERS = [
  { id: "all", label: "All" },
  { id: "profitable", label: "Profitable" },
  { id: "loss", label: "Loss-making" },
] as const;
const MASKED_VALUE = "••••••";

function SummaryMetric({
  label,
  value,
  percent,
  masked,
  signed = false,
}: {
  label: string;
  value: string | null | undefined;
  percent?: string | null;
  masked: boolean;
  signed?: boolean;
}) {
  const tone = masked || !signed ? "neutral" : pnlTone(value);
  return (
    <div className="min-w-0 px-4 py-4 md:px-5">
      <div className="text-[11px] font-semibold uppercase tracking-[0.1em] text-ink-muted">
        {label}
      </div>
      <div
        className={clsx(
          "display num mt-1 truncate text-[19px] font-semibold",
          tone === "positive" && "text-positive",
          tone === "negative" && "text-negative",
          tone === "neutral" && "text-ink",
        )}
      >
        {masked ? MASKED_VALUE : signed ? formatSignedINR(value) : formatINRCompact(value)}
      </div>
      {percent != null && (
        <div
          className={clsx(
            "num mt-0.5 text-xs",
            masked || tone === "neutral"
              ? "text-ink-muted"
              : tone === "positive"
                ? "text-positive"
                : "text-negative",
          )}
        >
          {masked ? MASKED_VALUE : formatPercent(percent)}
        </div>
      )}
    </div>
  );
}

export function Holdings() {
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<(typeof FILTERS)[number]["id"]>("all");
  const [selected, setSelected] = useState<string | null>(null);
  const [masked, setMasked] = useState(() => localStorage.getItem("portfolio-masked") === "true");

  useEffect(() => {
    localStorage.setItem("portfolio-masked", String(masked));
  }, [masked]);

  const params = useMemo(() => {
    const p: Record<string, string> = {};
    if (query) p.q = query;
    if (filter === "profitable") p.profitable = "true";
    if (filter === "loss") p.profitable = "false";
    return p;
  }, [query, filter]);

  const { data, isLoading } = useQuery({
    queryKey: ["holdings", params],
    queryFn: () => api.holdings(params),
  });
  const { data: dashboard, isLoading: summaryLoading } = useQuery({
    queryKey: ["dashboard"],
    queryFn: api.dashboard,
  });
  return (
    <div className="mx-auto max-w-6xl">
      <div className="mb-5 flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <div className="flex items-center gap-2">
          <h1 className="display text-[26px] font-semibold tracking-tight">Holdings</h1>
          <button
            type="button"
            onClick={() => setMasked((value) => !value)}
            className="rounded-card p-2 text-ink-muted transition-colors hover:bg-surface hover:text-ink"
            title={masked ? "Show portfolio values" : "Hide portfolio values"}
            aria-label={masked ? "Show portfolio values" : "Hide portfolio values"}
          >
            {masked ? <Eye size={17} /> : <EyeOff size={17} />}
          </button>
        </div>
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
          <div className="relative">
            <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-ink-muted" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search stocks…"
              className="w-full rounded-pill border border-border bg-surface px-4 py-2 pl-8 text-[13px] outline-none transition-colors placeholder:text-ink-muted focus:border-teal sm:w-64"
            />
          </div>
          <div className="inline-flex w-fit gap-0.5 rounded-pill border border-border/70 bg-surface-subtle p-0.5">
            {FILTERS.map((f) => (
              <button
                key={f.id}
                onClick={() => setFilter(f.id)}
                className={clsx(
                  "rounded-pill px-3 py-1.5 text-xs font-medium transition-colors",
                  filter === f.id
                    ? "bg-teal text-white"
                    : "text-ink-muted hover:bg-surface hover:text-ink",
                )}
              >
                {f.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      <section className="surface-strong mb-5 overflow-hidden">
        {summaryLoading || !dashboard ? (
          <div className="grid grid-cols-2 gap-px bg-border/60 md:grid-cols-4">
            {Array.from({ length: 4 }, (_, index) => (
              <div key={index} className="bg-surface p-4 md:p-5">
                <Skeleton className="h-3 w-20" />
                <Skeleton className="mt-2 h-6 w-28" />
              </div>
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-2 divide-x divide-y divide-border/60 md:grid-cols-4 md:divide-y-0">
            <SummaryMetric
              label="Total invested"
              value={dashboard.summary.invested_value}
              masked={masked}
            />
            <SummaryMetric
              label="Current value"
              value={dashboard.summary.current_value}
              masked={masked}
            />
            <SummaryMetric
              label="Total profit"
              value={dashboard.summary.unrealized_pnl}
              percent={dashboard.summary.pnl_percent}
              masked={masked}
              signed
            />
            <SummaryMetric
              label="Day profit / loss"
              value={dashboard.summary.day_pnl}
              percent={dashboard.summary.day_pnl_percent}
              masked={masked}
              signed
            />
          </div>
        )}
      </section>

      <section className="surface-strong overflow-hidden">
        <div className="border-b border-border/60 px-4 py-3">
          <h2 className="display text-[16px] font-semibold text-ink">Delivery holdings</h2>
        </div>
        {isLoading ? (
          <div className="space-y-2 p-5">
            {Array.from({ length: 6 }, (_, i) => (
              <Skeleton key={i} className="h-10 w-full" />
            ))}
          </div>
        ) : !data || data.length === 0 ? (
          <EmptyState
            title="No holdings found."
            body="Your account is connected, but there are currently no holdings to display."
          />
        ) : (
          <HoldingsTable holdings={data} onSelect={setSelected} masked={masked} />
        )}
      </section>

      <HoldingDetailDrawer symbol={selected} onClose={() => setSelected(null)} masked={masked} />
    </div>
  );
}
