import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Eye, EyeOff, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { EmptyState, Skeleton } from "../components/common/primitives";
import { PositionsTable } from "../components/positions/PositionsTable";
import { api } from "../services/api";
import { formatSignedINR, pnlTone } from "../utils/format";

const TYPES = [
  { id: "ALL", label: "All" },
  { id: "DELIVERY", label: "Delivery" },
  { id: "INTRADAY", label: "Intraday" },
  { id: "FNO", label: "F&O" },
] as const;
const MASKED_VALUE = "••••••";

type PositionTypeFilter = (typeof TYPES)[number]["id"];

function SummaryMetric({
  label,
  value,
  masked,
}: {
  label: string;
  value: string;
  masked: boolean;
}) {
  const tone = masked ? "neutral" : pnlTone(value);
  return (
    <div className="min-w-0 px-4 py-4 md:px-5">
      <div className="text-[11px] font-semibold uppercase tracking-[0.1em] text-ink-muted">
        {label}
      </div>
      <div
        className={clsx(
          "display num mt-1 whitespace-nowrap text-[17px] font-semibold sm:text-[19px]",
          tone === "positive" && "text-positive",
          tone === "negative" && "text-negative",
          tone === "neutral" && "text-ink",
        )}
      >
        {masked ? MASKED_VALUE : formatSignedINR(value)}
      </div>
    </div>
  );
}

export function Positions() {
  const [query, setQuery] = useState("");
  const [positionType, setPositionType] = useState<PositionTypeFilter>("ALL");
  const [broker, setBroker] = useState("");
  const [accountId, setAccountId] = useState("");
  const [masked, setMasked] = useState(() => localStorage.getItem("portfolio-masked") === "true");

  useEffect(() => {
    localStorage.setItem("portfolio-masked", String(masked));
  }, [masked]);

  const params = useMemo(() => {
    const value: Record<string, string> = {};
    if (query.trim()) value.q = query.trim();
    if (positionType !== "ALL") value.position_type = positionType;
    if (broker) value.broker = broker;
    if (accountId) value.account_id = accountId;
    return value;
  }, [accountId, broker, positionType, query]);

  const positionsQuery = useQuery({
    queryKey: ["positions", params],
    queryFn: () => api.positions(params),
  });
  const accountsQuery = useQuery({ queryKey: ["accounts"], queryFn: api.accounts });

  const accounts = useMemo(
    () =>
      (accountsQuery.data ?? []).filter(
        (account) => !broker || account.broker === broker,
      ),
    [accountsQuery.data, broker],
  );
  const brokers = useMemo(
    () => [...new Set((accountsQuery.data ?? []).map((account) => account.broker))].sort(),
    [accountsQuery.data],
  );

  useEffect(() => {
    if (accountId && !accounts.some((account) => account.id === accountId)) {
      setAccountId("");
    }
  }, [accountId, accounts]);

  const response = positionsQuery.data;
  return (
    <div className="mx-auto max-w-6xl">
      <div className="mb-5 flex flex-col gap-3 xl:flex-row xl:items-start xl:justify-between">
        <div className="flex items-center gap-2">
          <div>
            <h1 className="display text-[26px] font-semibold tracking-tight">Positions</h1>
            <p className="mt-0.5 text-[13px] text-ink-muted">
              Active delivery trades, intraday, futures and options across every account
            </p>
          </div>
          <button
            type="button"
            onClick={() => setMasked((value) => !value)}
            className="rounded-card p-2 text-ink-muted transition-colors hover:bg-surface hover:text-ink"
            title={masked ? "Show position values" : "Hide position values"}
            aria-label={masked ? "Show position values" : "Hide position values"}
          >
            {masked ? <Eye size={17} /> : <EyeOff size={17} />}
          </button>
        </div>

        <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center xl:justify-end">
          <div className="relative">
            <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-ink-muted" />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search positions…"
              className="w-full rounded-pill border border-border bg-surface px-4 py-2 pl-8 text-[13px] outline-none transition-colors placeholder:text-ink-muted focus:border-teal sm:w-52"
            />
          </div>
          <select
            value={broker}
            onChange={(event) => setBroker(event.target.value)}
            className="rounded-card border border-border bg-surface px-3 py-2 text-[13px] text-ink-secondary outline-none focus:border-teal"
            aria-label="Filter by broker"
          >
            <option value="">All brokers</option>
            {brokers.map((value) => (
              <option key={value} value={value}>
                {brokerName(value)}
              </option>
            ))}
          </select>
          <select
            value={accountId}
            onChange={(event) => setAccountId(event.target.value)}
            className="max-w-56 rounded-card border border-border bg-surface px-3 py-2 text-[13px] text-ink-secondary outline-none focus:border-teal"
            aria-label="Filter by account"
          >
            <option value="">All accounts</option>
            {accounts.map((account) => (
              <option key={account.id} value={account.id}>
                {account.nickname}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="mb-4 overflow-x-auto">
        <div className="inline-flex min-w-max gap-0.5 rounded-pill border border-border/70 bg-surface-subtle p-0.5">
          {TYPES.map((type) => (
            <button
              key={type.id}
              type="button"
              onClick={() => setPositionType(type.id)}
              className={clsx(
                "rounded-pill px-3.5 py-1.5 text-xs font-medium transition-colors",
                positionType === type.id
                  ? "bg-teal text-white"
                  : "text-ink-muted hover:bg-surface hover:text-ink",
              )}
            >
              {type.label}
            </button>
          ))}
        </div>
      </div>

      <section className="surface-strong mb-5 overflow-hidden">
        {positionsQuery.isLoading || !response ? (
          <div className="grid grid-cols-2 gap-px bg-border/60 md:grid-cols-4">
            {Array.from({ length: 4 }, (_, index) => (
              <div key={index} className="bg-surface p-4 md:p-5">
                <Skeleton className="h-3 w-20" />
                <Skeleton className="mt-2 h-6 w-28" />
              </div>
            ))}
          </div>
        ) : (
          <>
            <div className="grid grid-cols-2 divide-x divide-y divide-border/60 md:grid-cols-4 md:divide-y-0">
              <SummaryMetric label="Total P&L" value={response.summary.total_pnl} masked={masked} />
              <SummaryMetric label="Day P&L" value={response.summary.day_pnl} masked={masked} />
              <SummaryMetric
                label="Unrealized P&L"
                value={response.summary.unrealized_pnl}
                masked={masked}
              />
              <SummaryMetric
                label="Realized P&L"
                value={response.summary.realized_pnl}
                masked={masked}
              />
            </div>
            {response.summary.unpriced_positions > 0 && (
              <div className="border-t border-border/60 px-4 py-2 text-xs text-warning">
                {response.summary.unpriced_positions} position
                {response.summary.unpriced_positions === 1 ? " is" : "s are"} missing a current price
                and excluded from P&L totals.
              </div>
            )}
          </>
        )}
      </section>

      <section className="surface-strong overflow-hidden">
        <div className="flex items-center justify-between border-b border-border/60 px-4 py-3">
          <h2 className="display text-[16px] font-semibold text-ink">Open positions</h2>
          {response && (
            <span className="num text-xs text-ink-muted">
              {response.summary.positions_count} position
              {response.summary.positions_count === 1 ? "" : "s"}
            </span>
          )}
        </div>
        {positionsQuery.isLoading ? (
          <div className="space-y-2 p-5">
            {Array.from({ length: 6 }, (_, index) => (
              <Skeleton key={index} className="h-11 w-full" />
            ))}
          </div>
        ) : positionsQuery.isError ? (
          <EmptyState
            title="Positions could not be loaded."
            body="The portfolio service did not return the current position book."
          />
        ) : !response || response.items.length === 0 ? (
          <EmptyState
            title="No positions match these filters."
            body="Try another position type, broker, account, or search term."
          />
        ) : (
          <PositionsTable positions={response.items} masked={masked} />
        )}
      </section>
    </div>
  );
}

function brokerName(broker: string): string {
  return { kite: "Zerodha", angel_one: "Angel One", upstox: "Upstox", groww: "Groww" }[broker] ?? broker;
}
