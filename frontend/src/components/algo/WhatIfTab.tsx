import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { algoApi } from "../../services/api";
import { formatINRCompact } from "../../utils/format";
import { EmptyState } from "../common/primitives";
import { Metric, Pct, Price, Segmented, SignedMoney, Table, Td, shortDate, shortDateTime } from "./shared";

const VIEWS = [
  { id: "open", label: "Open" },
  { id: "closed", label: "Closed" },
] as const;

export function WhatIfTab() {
  const [view, setView] = useState<"open" | "closed">("open");
  const { data = [] } = useQuery({
    queryKey: ["algo", "what-ifs", view],
    queryFn: () => algoApi.whatIfs(view),
    refetchInterval: view === "open" ? 10_000 : false,
  });
  const missed = data.filter((w) => !w.traded);
  const pnl = (list: typeof data) => list.reduce((s, w) => s + Number(w.current_pnl), 0);

  return (
    <div className="space-y-4">
      <section className="surface-strong overflow-hidden">
        <div className="grid grid-cols-2 divide-x divide-border/60 md:grid-cols-4">
          <Metric label="Virtual trades">{data.length}</Metric>
          <Metric label="P&L if all traded"><SignedMoney value={pnl(data)} /></Metric>
          <Metric label="Missed (not traded)">{missed.length}</Metric>
          <Metric label="P&L left on table"><SignedMoney value={pnl(missed)} /></Metric>
        </div>
        <p className="border-t border-border/60 px-4 py-2 text-xs text-ink-muted">
          Every time a pair crosses your minimum annual return, a virtual trade is opened at the
          live bid/ask and tracked with the same exit rules and costs. It shows how much
          opportunity your capital limit leaves unused, and whether the threshold is set right.
        </p>
      </section>
      <section className="surface-strong overflow-hidden">
        <div className="flex items-center justify-between border-b border-border/60 px-4 py-3">
          <h2 className="display text-[16px] font-semibold">What-if tracker</h2>
          <Segmented options={VIEWS} value={view} onChange={setView} />
        </div>
        {data.length === 0 ? (
          <EmptyState title="No virtual trades yet." body="They appear as soon as a stock crosses the threshold during market hours." />
        ) : (
          <Table head={["Stock", "Expiry", "Qty", "Stock entry", "Fut entry", "Capital", "Expected", "P&L after costs", "Annual so far", "Traded?", "Opened", "Exit"]}>
            {data.map((w) => (
              <tr key={w.id} className="hover:bg-surface-subtle">
                <Td first className="font-medium">{w.symbol}</Td>
                <Td>{shortDate(w.expiry)}</Td>
                <Td>{w.qty}</Td>
                <Td><Price value={w.spot_entry} /></Td>
                <Td><Price value={w.fut_entry} /></Td>
                <Td>{formatINRCompact(w.capital_required)}</Td>
                <Td><Pct value={w.expected_annual_pct} /></Td>
                <Td><SignedMoney value={w.current_pnl} /></Td>
                <Td><Pct value={w.current_annual_pct} /></Td>
                <Td>{w.traded ? <span className="text-positive">Yes</span> : <span className="text-ink-muted">No</span>}</Td>
                <Td>{shortDateTime(w.opened_at)}</Td>
                <Td>{w.exit_reason ?? "—"}</Td>
              </tr>
            ))}
          </Table>
        )}
      </section>
    </div>
  );
}
