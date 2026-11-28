import { RefreshCw } from "lucide-react";
import { Link } from "react-router-dom";
import type { NetWorthOut, PortfolioSummaryOut } from "../../types/api";
import { formatINRCompact, formatPercent, formatRelativeTime } from "../../utils/format";
import { PnlValue, Skeleton } from "../common/primitives";

export function PortfolioSummary({
  summary,
  netWorth,
  onRefresh,
  refreshing,
}: {
  summary: PortfolioSummaryOut | undefined;
  netWorth?: NetWorthOut | null;
  onRefresh: () => void;
  refreshing: boolean;
}) {
  if (!summary) {
    return (
      <div className="surface-strong p-6">
        <div className="space-y-3">
          <Skeleton className="h-4 w-32" />
          <Skeleton className="h-10 w-56" />
          <Skeleton className="h-4 w-40" />
        </div>
      </div>
    );
  }
  const hasFunds = !!netWorth && Number(netWorth.mutual_funds_value) > 0;
  const total = hasFunds
    ? {
        value: netWorth.current_value,
        invested: netWorth.invested_value,
        pnl: netWorth.pnl,
        pnlPercent: netWorth.pnl_percent,
        day: netWorth.day_pnl,
        dayPercent: netWorth.day_pnl_percent,
      }
    : {
        value: summary.current_value,
        invested: summary.invested_value,
        pnl: summary.unrealized_pnl,
        pnlPercent: summary.pnl_percent,
        day: summary.day_pnl,
        dayPercent: summary.day_pnl_percent,
      };
  return (
    <section className="surface-strong overflow-hidden p-5 md:p-7">
      <div className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
        <div>
          <div className="display text-[14px] font-semibold uppercase tracking-[0.12em] text-ink-muted">
            Net Worth
          </div>
          <div className="display num mt-1 text-[38px] font-semibold leading-tight text-ink md:text-[46px]">
            {formatINRCompact(total.value)}
          </div>
        </div>

        <div className="flex items-center gap-3 text-xs text-ink-muted">
          <span>Updated {formatRelativeTime(summary.updated_at)}</span>
          <button
            onClick={onRefresh}
            disabled={refreshing}
            className="flex items-center gap-1 rounded-pill border border-border bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:border-teal hover:text-teal disabled:opacity-50"
          >
            <RefreshCw size={12} strokeWidth={2} className={refreshing ? "animate-spin" : ""} />
            {refreshing ? "Syncing…" : "Refresh"}
          </button>
        </div>
      </div>

      <div className="mt-4 flex flex-wrap items-baseline gap-x-5 gap-y-2">
        <PnlValue value={total.pnl} percent={total.pnlPercent} className="text-[16px] font-semibold" />
        <span className="text-[13px] text-ink-secondary md:text-[14px]">
          Today: <PnlValue value={total.day} percent={total.dayPercent} />
        </span>
      </div>

      {hasFunds && (
        <div className="mt-4 grid max-w-xl grid-cols-2 gap-3">
          <Link to="/holdings" className="rounded-card bg-surface-subtle/70 px-3 py-2.5 hover:bg-surface-subtle">
            <div className="text-[11px] font-semibold uppercase tracking-[0.1em] text-ink-muted">Stocks</div>
            <div className="num mt-0.5 text-[15px] font-semibold">{formatINRCompact(netWorth.stocks_value)}</div>
            <div className="mt-0.5 text-xs">
              <PnlValue value={summary.unrealized_pnl} percent={summary.pnl_percent} />
            </div>
          </Link>
          <Link to="/mutual-funds" className="rounded-card bg-surface-subtle/70 px-3 py-2.5 hover:bg-surface-subtle">
            <div className="text-[11px] font-semibold uppercase tracking-[0.1em] text-ink-muted">
              Mutual funds
            </div>
            <div className="num mt-0.5 text-[15px] font-semibold">
              {formatINRCompact(netWorth.mutual_funds_value)}
            </div>
            <div className="mt-0.5 text-xs text-ink-secondary">
              {netWorth.mutual_funds_xirr ? `XIRR ${formatPercent(netWorth.mutual_funds_xirr)}` : "XIRR —"}
            </div>
          </Link>
        </div>
      )}

      <div className="mt-3 text-xs text-ink-muted md:text-[13px]">
        Invested {formatINRCompact(total.invested)} · {summary.holdings_count} securities
        {summary.stale_accounts > 0 && (
          <span className="ml-2 text-warning">
            · {summary.stale_accounts} account{summary.stale_accounts === 1 ? "" : "s"} may be stale
          </span>
        )}
      </div>
    </section>
  );
}
