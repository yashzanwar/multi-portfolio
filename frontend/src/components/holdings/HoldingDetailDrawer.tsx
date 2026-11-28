import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { api } from "../../services/api";
import { formatINR, formatQty, pnlTone } from "../../utils/format";
import { PnlValue, Skeleton } from "../common/primitives";

const BROKER_LABEL: Record<string, string> = {
  kite: "Zerodha",
  angel_one: "Angel One",
  upstox: "Upstox",
  groww: "Groww",
};

function Stat({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between border-b border-border/40 py-2.5 last:border-0">
      <span className="text-[13px] text-ink-secondary">{label}</span>
      <span className="num text-[13.5px] font-medium">{value}</span>
    </div>
  );
}

const maskedValue = "••••••";

export function HoldingDetailDrawer({
  symbol,
  onClose,
  masked,
}: {
  symbol: string | null;
  onClose: () => void;
  masked: boolean;
}) {
  const { data, isLoading } = useQuery({
    queryKey: ["holding", symbol],
    queryFn: () => api.holdingDetail(symbol!),
    enabled: symbol !== null,
  });

  if (symbol === null) return null;

  return (
    <>
      <div className="fixed inset-0 z-40 bg-ink/20 backdrop-blur-[2px]" onClick={onClose} />
      <aside className="surface-strong fixed inset-y-2 right-2 z-50 w-[min(94vw,420px)] overflow-y-auto p-0 transition-transform">
        <div className="flex items-start justify-between p-5">
          <div>
            {isLoading || !data ? (
              <Skeleton className="h-6 w-32" />
            ) : (
              <>
                <div className="display text-[24px] font-semibold tracking-tight">{data.symbol}</div>
                <div className="mt-0.5 text-[13px] text-ink-secondary">
                  {data.company_name ?? data.isin ?? ""}
                </div>
              </>
            )}
          </div>
          <button
            onClick={onClose}
            className="rounded-pill p-2 text-ink-muted transition-colors hover:bg-surface-subtle hover:text-ink"
          >
            <X size={16} />
          </button>
        </div>

        {isLoading || !data ? (
          <div className="space-y-3 px-5">
            <Skeleton className="h-8 w-40" />
            <Skeleton className="h-24 w-full" />
          </div>
        ) : (
          <div className="px-5 pb-6">
            <div className="mb-5">
              <div className="display text-[12px] font-semibold uppercase tracking-[0.1em] text-ink-muted">Current price</div>
              <div className="num mt-0.5 text-3xl font-semibold">
                {masked ? maskedValue : formatINR(data.ltp)}
                {data.stale && !masked && (
                  <span className="ml-2 text-xs text-warning">may be stale</span>
                )}
              </div>
              <div className="mt-1 text-[14px]">
                {masked ? maskedValue : <PnlValue value={data.pnl} percent={data.pnl_percent} />}
              </div>
            </div>

            <div>
              <Stat label="Quantity" value={masked ? maskedValue : formatQty(data.quantity)} />
              <Stat label="Average cost" value={masked ? maskedValue : formatINR(data.average_cost)} />
              <Stat label="Invested" value={masked ? maskedValue : formatINR(data.invested_value)} />
              <Stat label="Current value" value={masked ? maskedValue : formatINR(data.current_value)} />
              <Stat label="Previous close" value={masked ? maskedValue : formatINR(data.prev_close)} />
            </div>

            <div className="mt-6">
              <h3 className="display mb-2 text-[14px] font-semibold text-ink-secondary">
                Held across accounts
              </h3>
              <div className="space-y-0.5">
                {data.accounts.map((s) => (
                  <div
                    key={s.account_id}
                    className="flex items-baseline justify-between rounded-card px-2 py-2 hover:bg-surface-subtle"
                  >
                    <span className="text-[13px]">
                      <span className="text-ink-muted">{BROKER_LABEL[s.broker] ?? s.broker}</span>{" "}
                      {s.account_name}
                    </span>
                    <span
                      className={`num text-[13px] font-medium ${pnlTone(s.invested_value) ? "" : ""}`}
                    >
                      {masked ? maskedValue : formatQty(s.quantity)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </aside>
    </>
  );
}
