import type { AccountOut, AllocationOut } from "../../types/api";
import { formatINRCompact, formatPercent } from "../../utils/format";
import { SectionHeading, StatusPill } from "../common/primitives";

const BROKER_LABEL: Record<string, string> = {
  kite: "Zerodha",
  angel_one: "Angel One",
  upstox: "Upstox",
  groww: "Groww",
  mutual_funds: "Mutual Funds",
};

export function AllocationPanel({
  allocation,
  accounts,
}: {
  allocation: AllocationOut[];
  accounts: AccountOut[];
}) {
  return (
    <section className="surface-strong p-4 md:p-5">
      <SectionHeading>Allocation</SectionHeading>
      <div className="space-y-4">
        {allocation.map((a) => (
          <div key={a.broker} className="rounded-card bg-surface-subtle/70 p-3">
            <div className="flex items-baseline justify-between">
              <span className="display text-[14px] font-semibold">
                {BROKER_LABEL[a.broker] ?? a.broker}
              </span>
              <span className="num text-[13px] text-ink-secondary">
                {formatINRCompact(a.current_value)}{" "}
                <span className="text-ink-muted">{formatPercent(a.weight_percent).replace("+", "")}</span>
              </span>
            </div>
            <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-border/60">
              <div
                className="h-full rounded-full bg-teal"
                style={{ width: `${Math.min(100, Number(a.weight_percent))}%` }}
              />
            </div>
            <div className="mt-1.5 space-y-1">
              {accounts
                .filter((acct) => acct.broker === a.broker)
                .map((acct) => (
                  <div key={acct.id} className="flex items-center justify-between pl-2 text-xs">
                    <span className="text-ink-secondary">
                      {acct.nickname} <span className="text-ink-muted">{acct.masked_account_id}</span>
                    </span>
                    <StatusPill status={acct.status} />
                  </div>
                ))}
            </div>
          </div>
        ))}
        {allocation.length === 0 && (
          <p className="text-[13px] text-ink-muted">No holdings yet — connect an account to begin.</p>
        )}
      </div>
    </section>
  );
}
