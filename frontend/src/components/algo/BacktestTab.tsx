import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { type ReactNode, useState } from "react";
import { Area, AreaChart, Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ApiError, algoApi } from "../../services/api";
import type { AlgoConfig, BacktestRun } from "../../types/algo";
import { formatINRCompact } from "../../utils/format";
import { EmptyState, Skeleton } from "../common/primitives";
import { Metric, Pct, Price, Segmented, SignedMoney, Table, Td, shortDate } from "./shared";

const SOURCES = [
  { id: "bhavcopy", label: "NSE daily (since Jul 2024)" },
  { id: "recordings", label: "Recorded bid/ask" },
] as const;

function isoDaysAgo(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() - days);
  return d.toISOString().slice(0, 10);
}

export function BacktestTab({ config }: { config: AlgoConfig | undefined }) {
  const queryClient = useQueryClient();
  const [source, setSource] = useState<"bhavcopy" | "recordings">("bhavcopy");
  const [start, setStart] = useState(isoDaysAgo(365));
  const [end, setEnd] = useState(isoDaysAgo(1));
  const [capital, setCapital] = useState("");
  const [minAnnual, setMinAnnual] = useState("");
  const [halfSpread, setHalfSpread] = useState("0.05");
  const [idleYield, setIdleYield] = useState("");
  const [selected, setSelected] = useState<string | null>(null);

  const runs = useQuery({
    queryKey: ["algo", "backtests"],
    queryFn: algoApi.backtests,
    refetchInterval: (q) => (q.state.data?.some((r) => r.status === "running") ? 3000 : false),
  });
  const recordings = useQuery({ queryKey: ["algo", "recordings"], queryFn: algoApi.recordings });
  const run = useMutation({
    mutationFn: () => {
      const overrides: Partial<AlgoConfig> = {};
      if (capital) overrides.capital = capital;
      if (minAnnual) overrides.min_annual_return_pct = minAnnual;
      if (idleYield) overrides.idle_cash_yield_pct = idleYield;
      return algoApi.runBacktest({ source, start, end, half_spread_pct: halfSpread, overrides });
    },
    onSuccess: ({ id }) => {
      setSelected(id);
      void queryClient.invalidateQueries({ queryKey: ["algo", "backtests"] });
    },
  });

  const selectedId = selected ?? runs.data?.find((r) => r.status === "done")?.id ?? null;
  const input = "rounded-card border border-border bg-surface px-3 py-1.5 text-[13px] outline-none focus:border-teal";

  return (
    <div className="space-y-4">
      <section className="surface-strong p-4">
        <h2 className="display mb-3 text-[16px] font-semibold">Run a backtest</h2>
        <div className="mb-3"><Segmented options={SOURCES} value={source} onChange={setSource} /></div>
        <div className="flex flex-wrap items-end gap-3 text-[13px]">
          <label className="flex flex-col gap-1">
            <span className="text-xs text-ink-muted">From</span>
            <input type="date" value={start} onChange={(e) => setStart(e.target.value)} className={input} />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-ink-muted">To</span>
            <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} className={input} />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-ink-muted">Capital (₹)</span>
            <input value={capital} placeholder={config?.capital} onChange={(e) => setCapital(e.target.value)} className={clsx(input, "w-32")} />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-ink-muted">Min annual %</span>
            <input value={minAnnual} placeholder={config?.min_annual_return_pct} onChange={(e) => setMinAnnual(e.target.value)} className={clsx(input, "w-24")} />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-ink-muted">Idle cash yield %</span>
            <input value={idleYield} placeholder={config?.idle_cash_yield_pct} onChange={(e) => setIdleYield(e.target.value)} className={clsx(input, "w-24")} />
          </label>
          {source === "bhavcopy" && (
            <label className="flex flex-col gap-1">
              <span className="text-xs text-ink-muted">Half-spread % per leg</span>
              <input value={halfSpread} onChange={(e) => setHalfSpread(e.target.value)} className={clsx(input, "w-24")} />
            </label>
          )}
          <button
            type="button"
            onClick={() => run.mutate()}
            disabled={run.isPending}
            className="rounded-pill bg-teal px-4 py-2 text-[13px] font-medium text-white hover:bg-teal-dark disabled:opacity-50"
          >
            {run.isPending ? "Starting…" : "Run backtest"}
          </button>
        </div>
        <p className="mt-3 text-xs text-ink-muted">
          {source === "bhavcopy"
            ? "Uses NSE closing prices for every F&O stock and its futures, one decision per day, with a synthetic bid/ask spread. Downloads are cached; the first run over a long range can take a few minutes."
            : `Replays real bid/ask and depth recorded by the engine every few seconds. ${recordings.data?.length ?? 0} day(s) recorded so far${recordings.data?.length ? ` (${recordings.data[0]} → ${recordings.data[recordings.data.length - 1]})` : ""}.`}
          {" "}All settings not overridden here come from the Settings tab.
        </p>
        {run.error && <p className="mt-2 text-xs text-negative">{(run.error as ApiError).message}</p>}
      </section>

      <section className="surface-strong overflow-hidden">
        <div className="border-b border-border/60 px-4 py-3">
          <h2 className="display text-[16px] font-semibold">Runs</h2>
        </div>
        {!runs.data?.length ? (
          <EmptyState title="No backtests yet." body="Run one above. Start with a year of NSE daily data." />
        ) : (
          <Table head={["Run", "Source", "Period", "Status", "Return", "CAGR", "In-trade", "Utilised", "Blended CAGR", "Max DD", "Beta", "Trades"]}>
            {runs.data.map((r) => (
              <tr
                key={r.id}
                onClick={() => r.status === "done" && setSelected(r.id)}
                className={clsx("cursor-pointer hover:bg-surface-subtle", selectedId === r.id && "bg-surface-subtle")}
              >
                <Td first>{new Date(r.created_at).toLocaleString("en-IN", { dateStyle: "short", timeStyle: "short" })}</Td>
                <Td>{r.source}</Td>
                <Td>{shortDate(r.start)} → {shortDate(r.end)}</Td>
                <Td className={clsx(r.status === "failed" && "text-negative")} >
                  <span title={r.error ?? ""}>{r.status}</span>
                </Td>
                <Td><Pct value={r.summary?.total_return_pct} /></Td>
                <Td><Pct value={r.summary?.cagr_pct} /></Td>
                <Td><Pct value={r.summary?.in_trade_annual_return_pct} /></Td>
                <Td><Pct value={r.summary?.capital_utilisation_pct} digits={1} /></Td>
                <Td className="font-semibold"><Pct value={r.summary?.blended_cagr_pct} /></Td>
                <Td><Pct value={r.summary?.max_drawdown_pct} /></Td>
                <Td>{r.summary?.beta_to_nifty ?? "—"}</Td>
                <Td>{r.summary?.trades ?? "—"}</Td>
              </tr>
            ))}
          </Table>
        )}
      </section>

      {selectedId && <RunReport id={selectedId} />}
    </div>
  );
}

function Explained({ label, value, note }: { label: string; value: ReactNode; note: string }) {
  return (
    <div className="px-4 py-3.5">
      <div className="text-[11px] font-semibold uppercase tracking-[0.1em] text-ink-muted">{label}</div>
      <div className="display num mt-1 text-[22px] font-semibold">{value}</div>
      <p className="mt-1 text-xs leading-relaxed text-ink-muted">{note}</p>
    </div>
  );
}

function RunReport({ id }: { id: string }) {
  const { data, isLoading } = useQuery({ queryKey: ["algo", "backtest", id], queryFn: () => algoApi.backtest(id) });
  if (isLoading) return <Skeleton className="h-64 w-full" />;
  if (!data?.result) {
    return data?.error ? (
      <section className="surface-strong p-4 text-[13px] text-negative">{data.error}</section>
    ) : null;
  }
  return <Report run={data as BacktestRun & { result: NonNullable<BacktestRun["result"]> }} />;
}

function Report({ run }: { run: BacktestRun & { result: NonNullable<BacktestRun["result"]> } }) {
  const { summary: s, equity_curve, monthly_returns, trades } = run.result;
  return (
    <div className="space-y-4">
      {s.in_trade_annual_return_pct !== undefined && (
        <section className="surface-strong overflow-hidden">
          <div className="border-b border-border/60 px-4 py-3">
            <h3 className="display text-[15px] font-semibold">How hard the capital worked</h3>
          </div>
          <div className="grid grid-cols-1 divide-y divide-border/60 md:grid-cols-3 md:divide-x md:divide-y-0">
            <Explained
              label="Return while in trades"
              value={<Pct value={s.in_trade_annual_return_pct} />}
              note={`Annualised on capital actually deployed, over ${s.days_in_trades} days in trades.`}
            />
            <Explained
              label="Capital utilisation"
              value={<Pct value={s.capital_utilisation_pct} digits={1} />}
              note="Share of your capital × days that was in a trade. The rest sat idle."
            />
            <Explained
              label="Blended CAGR"
              value={<Pct value={s.blended_cagr_pct} />}
              note={`Trades + ${s.idle_cash_yield_pct}% on idle cash (₹${Math.round(s.idle_interest).toLocaleString("en-IN")}), with capital locked ${s.settlement_buffer_days} day(s) before and after each trade.`}
            />
          </div>
        </section>
      )}
      <section className="surface-strong overflow-hidden">
        <div className="grid grid-cols-2 divide-x divide-y divide-border/60 md:grid-cols-6 md:divide-y-0">
          <Metric label="Net P&L"><SignedMoney value={s.net_pnl} /></Metric>
          <Metric label="CAGR"><Pct value={s.cagr_pct} /></Metric>
          <Metric label="Max drawdown"><Pct value={s.max_drawdown_pct} /></Metric>
          <Metric label="Sharpe">{s.sharpe ?? "—"}</Metric>
          <Metric label="Beta to NIFTY">{s.beta_to_nifty ?? "—"}</Metric>
          <Metric label="Win rate">{s.win_rate_pct != null ? `${s.win_rate_pct}%` : "—"}</Metric>
          <Metric label="Trades">{s.trades}</Metric>
          <Metric label="Avg days held">{s.avg_days_held ?? "—"}</Metric>
          <Metric label="Early exits">{s.early_exit_pct != null ? `${s.early_exit_pct}%` : "—"}</Metric>
          <Metric label="Total costs">{formatINRCompact(s.total_costs)}</Metric>
          <Metric label="Trading days">{s.trading_days}</Metric>
          <Metric label="Open at end">{s.open_at_end}</Metric>
        </div>
      </section>

      {s.filtered_opportunities && Object.keys(s.filtered_opportunities).length > 0 && (
        <section className="surface-strong p-4">
          <h3 className="display text-[15px] font-semibold">Filtered out</h3>
          <p className="mb-3 text-xs text-ink-muted">
            Stock-days that looked above your minimum return but were rejected, by reason. A stock can count under more than one reason.
          </p>
          <div className="flex flex-wrap gap-2">
            {Object.entries(s.filtered_opportunities).map(([reason, count]) => (
              <span key={reason} className="num rounded-pill border border-border bg-surface-subtle px-3 py-1 text-xs">
                {reason}: <span className="font-semibold">{count}</span>
              </span>
            ))}
          </div>
        </section>
      )}

      <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
        <section className="surface-strong p-4">
          <h3 className="display mb-2 text-[15px] font-semibold">Equity curve</h3>
          <ResponsiveContainer width="100%" height={220}>
            <AreaChart data={equity_curve}>
              <XAxis dataKey="date" tick={{ fontSize: 11 }} minTickGap={50} />
              <YAxis tick={{ fontSize: 11 }} width={64} domain={["auto", "auto"]} tickFormatter={(v: number) => formatINRCompact(v)} />
              <Tooltip formatter={(v: number) => formatINRCompact(v)} />
              <Area type="monotone" dataKey="equity" stroke="#1f7a74" fill="#dff1ee" strokeWidth={1.8} />
            </AreaChart>
          </ResponsiveContainer>
        </section>
        <section className="surface-strong p-4">
          <h3 className="display mb-2 text-[15px] font-semibold">Monthly returns</h3>
          <ResponsiveContainer width="100%" height={220}>
            <BarChart data={monthly_returns}>
              <XAxis dataKey="month" tick={{ fontSize: 10 }} />
              <YAxis tick={{ fontSize: 11 }} width={40} />
              <Tooltip formatter={(v: number) => `${v.toFixed(2)}%`} />
              <Bar dataKey="return_pct">
                {monthly_returns.map((m) => (
                  <Cell key={m.month} fill={m.return_pct >= 0 ? "#177a57" : "#bc4c42"} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </section>
      </div>

      <section className="surface-strong overflow-hidden">
        <div className="border-b border-border/60 px-4 py-3">
          <h3 className="display text-[15px] font-semibold">Trades ({trades.length})</h3>
        </div>
        <Table head={["Stock", "Expiry", "Qty", "Opened", "Closed", "Days", "Entry basis", "Exit basis", "Costs", "Net P&L", "Annual", "Expected", "Exit"]}>
          {trades.map((t, i) => (
            <tr key={i} className="hover:bg-surface-subtle">
              <Td first className="font-medium">{t.symbol}</Td>
              <Td>{shortDate(t.expiry)}</Td>
              <Td>{t.qty}</Td>
              <Td>{shortDate(t.opened_at)}</Td>
              <Td>{shortDate(t.closed_at)}</Td>
              <Td>{t.days_held}</Td>
              <Td><Price value={t.entry_basis} /></Td>
              <Td><Price value={t.exit_basis} /></Td>
              <Td><Price value={t.costs} /></Td>
              <Td><SignedMoney value={t.net_pnl} /></Td>
              <Td><Pct value={t.annual_return_pct} /></Td>
              <Td><Pct value={t.expected_annual_pct} /></Td>
              <Td>{t.exit_reason}</Td>
            </tr>
          ))}
        </Table>
      </section>
    </div>
  );
}
