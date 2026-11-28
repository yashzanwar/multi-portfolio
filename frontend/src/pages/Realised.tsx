import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { RefreshCw } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { EmptyState, PnlValue, Skeleton, SortTh } from "../components/common/primitives";
import { num, useSort } from "../hooks/useSort";
import { api } from "../services/api";
import type { RealisedAccountOut, RealisedStockOut, RealisedSummaryOut } from "../types/api";
import { formatINR, formatQty, formatRelativeTime, pnlTone } from "../utils/format";

const BROKER_LABEL: Record<string, string> = {
  kite: "Zerodha",
  angel_one: "Angel One",
  upstox: "Upstox",
  groww: "Groww",
  mf: "Mutual Funds",
};

const CATEGORY_LABEL: Record<RealisedStockOut["category"], string> = {
  short_term: "Short term",
  long_term: "Long term",
  intraday: "Intraday",
  fno: "F&O",
  other: "Other",
};

const TD = "px-3 py-3";
const TD_R = "px-3 py-3 text-right num";

function Metric({ label, value }: { label: string; value: string }) {
  const tone = pnlTone(value);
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
        {formatINR(value)}
      </div>
    </div>
  );
}

function shownCategories(totals: RealisedSummaryOut) {
  // Short and long term always; the rest only when there is something to show.
  return (["short_term", "long_term", "intraday", "fno", "other"] as const).filter(
    (c) => c === "short_term" || c === "long_term" || Number(totals[c]) !== 0,
  );
}

function accountLabel(a: { broker: string; account_name: string }) {
  if (a.broker === "mf") return "Mutual Funds";
  return `${BROKER_LABEL[a.broker] ?? a.broker} · ${a.account_name}`;
}

function formatDate(iso: string | null) {
  if (!iso) return "—";
  return new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "2-digit",
  });
}

const ACCOUNT_SORT = {
  account: (a: RealisedAccountOut) => accountLabel(a).toLowerCase(),
  intraday: (a: RealisedAccountOut) => num(a.summary?.intraday),
  short_term: (a: RealisedAccountOut) => num(a.summary?.short_term),
  long_term: (a: RealisedAccountOut) => num(a.summary?.long_term),
  fno: (a: RealisedAccountOut) => num(a.summary?.fno),
  other: (a: RealisedAccountOut) => num(a.summary?.other),
  total: (a: RealisedAccountOut) => num(a.summary?.total),
  charges: (a: RealisedAccountOut) => num(a.charges),
};

const STOCK_SORT = {
  symbol: (s: RealisedStockOut) => s.symbol.toLowerCase(),
  account: (s: RealisedStockOut) => accountLabel(s).toLowerCase(),
  category: (s: RealisedStockOut) => CATEGORY_LABEL[s.category],
  quantity: (s: RealisedStockOut) => num(s.quantity),
  buy_value: (s: RealisedStockOut) => num(s.buy_value),
  sell_value: (s: RealisedStockOut) => num(s.sell_value),
  profit: (s: RealisedStockOut) => num(s.profit),
  last_exit: (s: RealisedStockOut) => s.last_exit,
};
const TEXT_KEYS = new Set(["symbol", "account", "category"]);

function AccountsTable({
  accounts,
  categories,
}: {
  accounts: RealisedAccountOut[];
  categories: ReturnType<typeof shownCategories>;
}) {
  const { sorted, sort, toggle } = useSort(accounts, ACCOUNT_SORT, { key: "total", dir: "desc" });
  const th = (key: keyof typeof ACCOUNT_SORT, label: string, align: "left" | "right" = "right") => (
    <SortTh
      key={key}
      label={label}
      active={sort.key === key}
      dir={sort.dir}
      align={align}
      onClick={() => toggle(key, key === "account" ? "asc" : "desc")}
    />
  );
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[640px] border-collapse text-[13px]">
        <thead>
          <tr className="border-b border-border bg-surface-subtle/70">
            {th("account", "Account", "left")}
            {categories.map((c) => th(c, CATEGORY_LABEL[c]))}
            {th("total", "Total")}
            {th("charges", "Charges")}
          </tr>
        </thead>
        <tbody>
          {sorted.map((a) => (
            <tr key={a.account_id} className="border-b border-border/35 last:border-0">
              <td className={TD}>
                <div className="font-medium">{accountLabel(a)}</div>
                {a.status === "error" && (
                  <div className="text-xs text-negative">{a.error}</div>
                )}
              </td>
              {a.summary ? (
                <>
                  {categories.map((c) => (
                    <td key={c} className={TD_R}>
                      {Number(a.summary![c]) === 0 ? (
                        <span className="text-ink-muted">—</span>
                      ) : (
                        <PnlValue value={a.summary![c]} />
                      )}
                    </td>
                  ))}
                  <td className={clsx(TD_R, "font-semibold")}>
                    <PnlValue value={a.summary.total} />
                  </td>
                  <td className={clsx(TD_R, "text-ink-secondary")}>{formatINR(a.charges)}</td>
                </>
              ) : (
                <td colSpan={categories.length + 2} className={clsx(TD, "text-xs text-ink-muted")}>
                  {a.status === "unsupported"
                    ? "Not available — " + (a.error ?? "")
                    : a.status === "not_fetched"
                      ? "Not fetched yet"
                      : "—"}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function StocksTable({ stocks }: { stocks: RealisedStockOut[] }) {
  const { sorted, sort, toggle } = useSort(stocks, STOCK_SORT, { key: "last_exit", dir: "desc" });
  const th = (key: keyof typeof STOCK_SORT, label: string, align: "left" | "right" = "right") => (
    <SortTh
      label={label}
      active={sort.key === key}
      dir={sort.dir}
      align={align}
      onClick={() => toggle(key, TEXT_KEYS.has(key) ? "asc" : "desc")}
    />
  );
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[880px] border-collapse text-[13px]">
        <thead>
          <tr className="border-b border-border bg-surface-subtle/70">
            {th("symbol", "Name", "left")}
            {th("account", "Account", "left")}
            {th("category", "Type", "left")}
            {th("quantity", "Qty")}
            {th("buy_value", "Bought")}
            {th("sell_value", "Sold")}
            {th("profit", "P&L")}
            {th("last_exit", "Held", "left")}
          </tr>
        </thead>
        <tbody>
          {sorted.map((s) => (
            <tr
              key={`${s.account_id}-${s.isin ?? s.symbol}-${s.category}`}
              className="border-b border-border/35 last:border-0 hover:bg-surface-subtle"
            >
              <td className={clsx(TD, "whitespace-nowrap font-semibold")}>{s.symbol}</td>
              <td className={clsx(TD, "whitespace-nowrap text-ink-secondary")}>
                {accountLabel(s)}
              </td>
              <td className={clsx(TD, "whitespace-nowrap text-ink-secondary")}>
                {CATEGORY_LABEL[s.category]}
              </td>
              <td className={TD_R}>{formatQty(s.quantity)}</td>
              <td className={TD_R}>{formatINR(s.buy_value)}</td>
              <td className={TD_R}>{formatINR(s.sell_value)}</td>
              <td className={clsx(TD_R, "font-medium")}>
                <PnlValue value={s.profit} />
              </td>
              <td className={clsx(TD, "whitespace-nowrap text-xs text-ink-muted")}>
                {formatDate(s.first_entry)} → {formatDate(s.last_exit)}
                {s.trades > 1 && <span className="ml-1">({s.trades} lots)</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Realised() {
  const queryClient = useQueryClient();
  const [fy, setFy] = useState<number | undefined>(undefined);
  const [filter, setFilter] = useState<RealisedStockOut["category"] | "all">("all");
  const autoFetched = useRef(new Set<number>());

  const query = useQuery({
    queryKey: ["realised", fy ?? "current"],
    queryFn: () => api.realised(fy),
    refetchInterval: (q) => (q.state.data?.refreshing ? 3000 : false),
  });
  const data = query.data;

  const refresh = useMutation({
    mutationFn: (year: number) => api.refreshRealised(year),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["realised"] }),
  });

  // First visit to a year with nothing cached: fetch it automatically.
  useEffect(() => {
    if (!data || data.refreshing || autoFetched.current.has(data.fy.start)) return;
    const neverFetched = data.accounts
      .filter((a) => a.status !== "unsupported" && a.broker !== "mf")
      .every((a) => a.status === "not_fetched");
    if (neverFetched && data.accounts.some((a) => a.status === "not_fetched")) {
      autoFetched.current.add(data.fy.start);
      refresh.mutate(data.fy.start);
    }
  }, [data, refresh]);

  const categories = data ? shownCategories(data.totals) : [];
  const lastFetched = useMemo(() => {
    const times = (data?.accounts ?? []).map((a) => a.fetched_at).filter(Boolean) as string[];
    return times.sort().at(0) ?? null;
  }, [data]);
  const stocks = (data?.stocks ?? []).filter((s) => filter === "all" || s.category === filter);
  const presentCategories = [...new Set((data?.stocks ?? []).map((s) => s.category))];
  const net = data ? Number(data.totals.total) - Number(data.charges) : 0;
  const busy = data?.refreshing || refresh.isPending;

  return (
    <div className="mx-auto max-w-6xl">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h1 className="display text-[26px] font-semibold tracking-tight">Realised P&amp;L</h1>
        <div className="flex items-center gap-2">
          <span className="text-xs text-ink-muted">
            {busy
              ? "Fetching from brokers…"
              : `Updated ${formatRelativeTime(lastFetched)} · auto-updates weekday mornings`}
          </span>
          <select
            value={data?.fy.start ?? ""}
            onChange={(e) => {
              setFilter("all");
              setFy(Number(e.target.value));
            }}
            className="rounded-pill border border-border bg-surface px-3 py-1.5 text-[13px] font-medium outline-none hover:border-teal"
          >
            {(data?.available_years ?? []).map((y) => (
              <option key={y.start} value={y.start}>
                FY {y.label}
              </option>
            ))}
          </select>
          <button
            onClick={() => data && refresh.mutate(data.fy.start)}
            disabled={!data || busy}
            className="rounded-card p-1.5 text-ink-muted hover:bg-border/50 hover:text-ink disabled:opacity-60"
            title="Refresh from brokers"
          >
            <RefreshCw size={14} className={busy ? "animate-spin" : ""} />
          </button>
        </div>
      </div>

      <section className="surface-strong mb-5 overflow-hidden">
        {!data ? (
          <div className="grid grid-cols-2 gap-px bg-border/60 md:grid-cols-4">
            {Array.from({ length: 4 }, (_, i) => (
              <div key={i} className="bg-surface p-4 md:p-5">
                <Skeleton className="h-3 w-20" />
                <Skeleton className="mt-2 h-6 w-28" />
              </div>
            ))}
          </div>
        ) : (
          <>
            <div
              className={clsx(
                "grid grid-cols-2 divide-x divide-y divide-border/60 md:divide-y-0",
                categories.length + 1 >= 5 ? "md:grid-cols-5" : "md:grid-cols-4",
                categories.length + 1 === 3 && "md:grid-cols-3",
              )}
            >
              {categories.map((c) => (
                <Metric key={c} label={CATEGORY_LABEL[c]} value={data.totals[c]} />
              ))}
              <Metric label="Total realised" value={data.totals.total} />
            </div>
            <div className="border-t border-border/60 px-4 py-2 text-xs text-ink-muted md:px-5">
              Charges {formatINR(data.charges)} · Net after charges{" "}
              <span className="num font-medium text-ink-secondary">{formatINR(net)}</span>
            </div>
          </>
        )}
      </section>

      {data && (
        <section className="surface-strong mb-5 overflow-hidden">
          <div className="border-b border-border/60 px-4 py-3">
            <h2 className="display text-[16px] font-semibold text-ink">By account</h2>
          </div>
          <AccountsTable accounts={data.accounts} categories={categories} />
        </section>
      )}

      <section className="surface-strong overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 px-4 py-3">
          <h2 className="display text-[16px] font-semibold text-ink">Sold this year</h2>
          {presentCategories.length > 1 && (
            <div className="flex gap-1">
              {(["all", ...presentCategories] as const).map((c) => (
                <button
                  key={c}
                  onClick={() => setFilter(c)}
                  className={clsx(
                    "rounded-pill px-2.5 py-1 text-xs font-medium",
                    filter === c
                      ? "bg-teal text-white"
                      : "text-ink-secondary hover:bg-surface-subtle",
                  )}
                >
                  {c === "all" ? "All" : CATEGORY_LABEL[c]}
                </button>
              ))}
            </div>
          )}
        </div>
        {!data ? (
          <div className="space-y-2 p-5">
            {Array.from({ length: 5 }, (_, i) => (
              <Skeleton key={i} className="h-10 w-full" />
            ))}
          </div>
        ) : stocks.length === 0 ? (
          <EmptyState
            title={busy ? "Fetching realised P&L…" : "Nothing sold this year."}
            body={
              busy
                ? "Logging in to your brokers' reports. This takes about half a minute."
                : "Sold stocks will show up here after the next refresh."
            }
          />
        ) : (
          <StocksTable stocks={stocks} />
        )}
      </section>

      <p className="mt-3 text-xs leading-relaxed text-ink-muted">
        From Zerodha Console's Tax P&amp;L, Upstox's P&amp;L report and Angel One's P&amp;L
        report. Mutual fund gains are worked out first-in-first-out from your CAS transactions. Long-term gains are before the ₹1.25 lakh exemption, and Upstox and Angel One
        figures don't apply 31 Jan 2018 grandfathering. Check your broker's tax report before
        filing.
      </p>
    </div>
  );
}
