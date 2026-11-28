import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Fragment, useState } from "react";
import { algoApi } from "../../services/api";
import type { AlgoTrade } from "../../types/algo";
import { formatINRCompact } from "../../utils/format";
import { EmptyState } from "../common/primitives";
import { Metric, Pct, Price, Segmented, SignedMoney, Table, Td, shortDate, shortDateTime } from "./shared";

const VIEWS = [
  { id: "open", label: "Open" },
  { id: "closed", label: "Closed" },
] as const;

export function TradesTab() {
  const [view, setView] = useState<"open" | "closed">("open");
  const [expanded, setExpanded] = useState<string | null>(null);
  const queryClient = useQueryClient();
  const { data = [] } = useQuery({
    queryKey: ["algo", "trades", view],
    queryFn: () => algoApi.trades(view),
    refetchInterval: view === "open" ? 5000 : false,
  });
  const stats = useQuery({
    queryKey: ["algo", "trades", "stats"],
    queryFn: algoApi.executionStats,
    refetchInterval: 30_000,
  });
  const close = useMutation({
    mutationFn: algoApi.closeTrade,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["algo", "trades"] }),
  });

  const open = view === "open";
  const totalPnl = data.reduce(
    (sum, t) => sum + Number(open ? (t.unrealized_pnl ?? 0) : (t.realized_pnl ?? 0)),
    0,
  );
  const capital = data.reduce((sum, t) => sum + (open ? Number(t.capital_required) : 0), 0);
  const wins = data.filter((t) => Number(t.realized_pnl ?? 0) > 0).length;

  return (
    <div className="space-y-4">
      <section className="surface-strong overflow-hidden">
        <div className="grid grid-cols-2 divide-x divide-border/60 md:grid-cols-4">
          <Metric label={open ? "Unrealised P&L" : "Realised P&L"}>
            <SignedMoney value={totalPnl} />
          </Metric>
          <Metric label="Trades">{data.length}</Metric>
          {open ? (
            <Metric label="Capital in use">{formatINRCompact(capital)}</Metric>
          ) : (
            <Metric label="Win rate">{data.length ? `${((wins / data.length) * 100).toFixed(0)}%` : "—"}</Metric>
          )}
          <Metric label="Exit incomplete">
            <span className={clsx(data.some((t) => t.status === "exit_incomplete") && "text-negative")}>
              {data.filter((t) => t.status === "exit_incomplete").length}
            </span>
          </Metric>
        </div>
      </section>

      {stats.data && stats.data.attempts > 0 && (
        <section className="surface-strong overflow-hidden">
          <div className="border-b border-border/60 px-4 py-3">
            <h2 className="display text-[15px] font-semibold">Execution quality</h2>
            <p className="text-xs text-ink-muted">
              A high buy-back rate means gaps vanish before the stock order fills, so a short
              "gap must persist" wait would be worth adding.
            </p>
          </div>
          <div className="grid grid-cols-2 divide-x divide-border/60 md:grid-cols-5">
            <Metric label="Entry attempts">{stats.data.attempts}</Metric>
            <Metric label="Opened">{stats.data.opened}</Metric>
            <Metric label="Futures not filled">{stats.data.skipped_fut_not_filled}</Metric>
            <Metric label="Buy-backs (unwinds)">
              {stats.data.unwound}
              {stats.data.unwind_rate_pct != null && (
                <span className="ml-1.5 text-[13px] text-ink-muted">({stats.data.unwind_rate_pct}%)</span>
              )}
            </Metric>
            <Metric label="Buy-back P&L"><SignedMoney value={stats.data.unwind_pnl} /></Metric>
          </div>
        </section>
      )}

      <section className="surface-strong overflow-hidden">
        <div className="flex items-center justify-between border-b border-border/60 px-4 py-3">
          <h2 className="display text-[16px] font-semibold">Algo trades</h2>
          <Segmented options={VIEWS} value={view} onChange={setView} />
        </div>
        {data.length === 0 ? (
          <EmptyState
            title={open ? "No open trades." : "No closed trades yet."}
            body="Trades appear here once the algo is enabled and finds an opportunity that passes every risk check."
          />
        ) : (
          <Table
            head={
              open
                ? ["Stock", "Expiry", "Qty", "Stock entry", "Fut entry", "Entry basis", "Now basis", "Unrealised", "Expected", "Opened", ""]
                : ["Stock", "Expiry", "Qty", "Entry basis", "Exit basis", "Costs", "Net P&L", "Expected", "Exit", "Closed", ""]
            }
          >
            {data.map((t) => (
              <Fragment key={t.id}>
                <tr className="hover:bg-surface-subtle">
                  <Td first className="font-medium">
                    {t.symbol}
                    {t.status === "exit_incomplete" && (
                      <span className="ml-2 rounded-pill bg-negative-soft px-2 py-0.5 text-xs text-negative">exit incomplete</span>
                    )}
                    {["skipped", "unwound"].includes(t.status) && (
                      <span className="ml-2 rounded-pill bg-surface-subtle px-2 py-0.5 text-xs text-ink-muted">{t.status}</span>
                    )}
                  </Td>
                  <Td>{shortDate(t.expiry)}</Td>
                  <Td>{t.qty}</Td>
                  {open ? (
                    <>
                      <Td><Price value={t.spot_entry} /></Td>
                      <Td><Price value={t.fut_entry} /></Td>
                      <Td><Price value={basis(t.fut_entry, t.spot_entry)} /></Td>
                      <Td><Price value={t.current_basis} /></Td>
                      <Td><SignedMoney value={t.unrealized_pnl} /></Td>
                      <Td><Pct value={t.expected_annual_pct} /></Td>
                      <Td>{shortDateTime(t.opened_at)}</Td>
                    </>
                  ) : (
                    <>
                      <Td><Price value={basis(t.fut_entry, t.spot_entry)} /></Td>
                      <Td><Price value={t.fut_exit && t.spot_exit ? basis(t.fut_exit, t.spot_exit) : null} /></Td>
                      <Td><Price value={t.costs} /></Td>
                      <Td><SignedMoney value={t.realized_pnl} /></Td>
                      <Td><Pct value={t.expected_annual_pct} /></Td>
                      <Td>{t.exit_reason ?? "—"}</Td>
                      <Td>{t.closed_at ? shortDateTime(t.closed_at) : "—"}</Td>
                    </>
                  )}
                  <Td>
                    <div className="flex justify-end gap-2">
                      <button
                        type="button"
                        className="text-xs text-teal hover:underline"
                        onClick={() => setExpanded(expanded === t.id ? null : t.id)}
                      >
                        Orders
                      </button>
                      {open && (
                        <button
                          type="button"
                          disabled={close.isPending}
                          className="text-xs text-negative hover:underline disabled:opacity-50"
                          onClick={() => {
                            if (confirm(`Close both legs of ${t.symbol} now at market bid/ask?`)) close.mutate(t.id);
                          }}
                        >
                          Close
                        </button>
                      )}
                    </div>
                  </Td>
                </tr>
                {expanded === t.id && (
                  <tr>
                    <td colSpan={11} className="bg-surface-subtle/60 px-4 py-3">
                      <Orders trade={t} />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </Table>
        )}
      </section>
    </div>
  );
}

function basis(fut: string, spot: string): string {
  return (Number(fut) - Number(spot)).toFixed(2);
}

function Orders({ trade }: { trade: AlgoTrade }) {
  const { data = [] } = useQuery({
    queryKey: ["algo", "orders", trade.id],
    queryFn: () => algoApi.tradeOrders(trade.id),
  });
  return (
    <div>
      {trade.message && <div className="mb-2 text-xs text-warning">{trade.message}</div>}
      <Table head={["Time", "Purpose", "Leg", "Side", "Symbol", "Qty", "Limit", "Filled", "Avg", "Status"]}>
        {data.map((o) => (
          <tr key={o.id}>
            <Td first>{shortDateTime(o.created_at)}</Td>
            <Td>{o.purpose}</Td>
            <Td>{o.leg}</Td>
            <Td className={o.side === "BUY" ? "text-positive" : "text-negative"}>{o.side}</Td>
            <Td>{o.tradingsymbol}</Td>
            <Td>{o.qty}</Td>
            <Td><Price value={o.limit_price} /></Td>
            <Td>{o.filled_qty}</Td>
            <Td><Price value={o.avg_price} /></Td>
            <Td>{o.status}</Td>
          </tr>
        ))}
      </Table>
    </div>
  );
}
