import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Search } from "lucide-react";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { algoApi } from "../../services/api";
import type { ScannerRow } from "../../types/algo";
import { formatINR, formatINRCompact } from "../../utils/format";
import { EmptyState } from "../common/primitives";
import { Pct, Price, Segmented, SignedMoney, Table, Td, shortDate } from "./shared";

const FILTERS = [
  { id: "tradable", label: "Tradable" },
  { id: "near", label: "Above min return" },
  { id: "all", label: "All" },
] as const;
type Filter = (typeof FILTERS)[number]["id"];
type Point = { t: string; basis: number; annual: number };
const HISTORY_POINTS = 720;

export function ScannerTab({ minAnnual }: { minAnnual: number }) {
  const { data } = useQuery({ queryKey: ["algo", "scanner"], queryFn: algoApi.scanner });
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const history = useRef(new Map<string, Point[]>());

  // Session-local basis history, built from live scanner pushes.
  useEffect(() => {
    if (!data?.updated_at) return;
    const t = new Date(data.updated_at).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" });
    for (const row of data.rows) {
      const points = history.current.get(row.key) ?? [];
      points.push({ t, basis: Number(row.basis_pct), annual: Number(row.annual_return_pct) });
      if (points.length > HISTORY_POINTS) points.shift();
      history.current.set(row.key, points);
    }
  }, [data]);

  const rows = useMemo(() => {
    const q = query.trim().toUpperCase();
    return (data?.rows ?? []).filter((row) => {
      if (q && !row.symbol.includes(q)) return false;
      if (filter === "tradable") return row.tradable;
      if (filter === "near") return Number(row.annual_return_pct) >= minAnnual;
      return true;
    });
  }, [data, filter, query, minAnnual]);

  const tradable = data?.rows.filter((r) => r.tradable).length ?? 0;

  return (
    <section className="surface-strong overflow-hidden">
      <div className="flex flex-col gap-3 border-b border-border/60 px-4 py-3 md:flex-row md:items-center md:justify-between">
        <div>
          <h2 className="display text-[16px] font-semibold">Live opportunities</h2>
          <p className="text-xs text-ink-muted">
            {data?.rows.length ?? 0} stock–futures pairs · {tradable} tradable now
            {data?.updated_at && ` · updated ${new Date(data.updated_at).toLocaleTimeString("en-IN")}`}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-ink-muted" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search stock…"
              className="w-40 rounded-pill border border-border bg-surface px-4 py-1.5 pl-8 text-[13px] outline-none focus:border-teal"
            />
          </div>
          <Segmented options={FILTERS} value={filter} onChange={setFilter} />
        </div>
      </div>
      {rows.length === 0 ? (
        <EmptyState
          title={data?.rows.length ? "Nothing matches this filter." : "No live quotes yet."}
          body={
            data?.rows.length
              ? "Try 'All' to see every pair and why it is skipped."
              : "The scanner runs 09:15–15:30 IST on trading days once the Angel One depth feed is connected."
          }
        />
      ) : (
        <Table
          head={["Stock", "Expiry", "Stock ask", "Fut bid", "Basis %", "Fair fut", "Excess", "Days", "Net P&L", "Capital", "Annual", "Status"]}
        >
          {rows.map((row) => (
            <Fragment key={row.key}>
              <tr
                className={clsx("cursor-pointer hover:bg-surface-subtle", open === row.key && "bg-surface-subtle")}
                onClick={() => setOpen(open === row.key ? null : row.key)}
              >
                <Td first className="font-medium">{row.symbol}</Td>
                <Td>{shortDate(row.expiry)}</Td>
                <Td><Price value={row.spot_ask} /></Td>
                <Td><Price value={row.fut_bid} /></Td>
                <Td><Pct value={row.basis_pct} digits={3} /></Td>
                <Td><Price value={row.fair_fut} /></Td>
                <Td><SignedMoney value={row.excess} /></Td>
                <Td>{row.days_to_expiry}</Td>
                <Td><SignedMoney value={row.net_pnl} /></Td>
                <Td>{formatINRCompact(row.capital_required)}</Td>
                <Td className="font-semibold"><Pct value={row.annual_return_pct} /></Td>
                <Td><StatusCell row={row} /></Td>
              </tr>
              {open === row.key && (
                <tr className="bg-surface-subtle/60">
                  <td colSpan={12} className="px-4 py-4">
                    <Breakdown row={row} points={history.current.get(row.key) ?? []} />
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </Table>
      )}
    </section>
  );
}

function StatusCell({ row }: { row: ScannerRow }) {
  if (row.tradable)
    return <span className="rounded-pill bg-positive-soft px-2 py-0.5 text-xs font-medium text-positive">Tradable</span>;
  const capitalOnly = row.reasons.length === 1 && row.reasons[0] === "Too much capital";
  return (
    <span
      title={row.reasons.join(", ")}
      className={clsx(
        "rounded-pill px-2 py-0.5 text-xs font-medium",
        capitalOnly ? "bg-[#fbf1dc] text-warning" : "bg-surface-subtle text-ink-muted",
      )}
    >
      {row.reasons[0]}
      {row.reasons.length > 1 && ` +${row.reasons.length - 1}`}
    </span>
  );
}

function Breakdown({ row, points }: { row: ScannerRow; points: Point[] }) {
  const lines: [string, string][] = [
    ["Lot size", `${row.lot_size} shares`],
    ["Stock bid / ask", `${formatINR(row.spot_bid)} / ${formatINR(row.spot_ask)}`],
    ["Futures bid / ask", `${formatINR(row.fut_bid)} / ${formatINR(row.fut_ask)}`],
    ["Basis = Fut bid − Stock ask", `${formatINR(row.basis)} (${Number(row.basis_pct).toFixed(3)}%)`],
    ["Gross = Basis × Lot", formatINR(row.gross_pnl)],
    ["Costs (taxes, brokerage, exit spread)", `− ${formatINR(row.costs)}`],
    ["Net P&L if held to expiry", formatINR(row.net_pnl)],
    ["Capital (stock + futures margin)", formatINR(row.capital_required)],
    ["Annualised = Net ÷ Capital × 365 ÷ Days", `${Number(row.annual_return_pct).toFixed(2)}%`],
  ];
  return (
    <div className="grid gap-5 lg:grid-cols-[380px_1fr]">
      <div className="space-y-1.5 text-[13px]">
        {lines.map(([k, v]) => (
          <div key={k} className="flex justify-between gap-4">
            <span className="text-ink-secondary">{k}</span>
            <span className="num font-medium">{v}</span>
          </div>
        ))}
        {!row.tradable && (
          <div className="pt-2 text-xs text-warning">Skipped: {row.reasons.join(", ")}</div>
        )}
      </div>
      <div>
        <div className="mb-1 text-xs text-ink-muted">Basis % since this page was opened</div>
        {points.length < 2 ? (
          <div className="flex h-40 items-center justify-center text-xs text-ink-muted">Collecting live points…</div>
        ) : (
          <ResponsiveContainer width="100%" height={160}>
            <LineChart data={points}>
              <XAxis dataKey="t" tick={{ fontSize: 11 }} minTickGap={40} />
              <YAxis tick={{ fontSize: 11 }} width={44} domain={["auto", "auto"]} />
              <Tooltip formatter={(v: number) => `${v.toFixed(3)}%`} />
              <Line type="monotone" dataKey="basis" stroke="#1f7a74" dot={false} strokeWidth={1.8} />
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>
    </div>
  );
}
