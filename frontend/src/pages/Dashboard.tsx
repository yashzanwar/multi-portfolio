import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { AllocationPanel } from "../components/dashboard/AllocationPanel";
import { PerformanceChart } from "../components/dashboard/PerformanceChart";
import { PortfolioSummary } from "../components/dashboard/PortfolioSummary";
import { EmptyState } from "../components/common/primitives";
import { api } from "../services/api";
import { formatINRCompact, pnlTone, formatSignedINR } from "../utils/format";

export function Dashboard() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["dashboard"], queryFn: api.dashboard });

  const refresh = useMutation({
    mutationFn: async () => {
      const accounts = await api.accounts();
      await Promise.all(
        accounts.filter((a) => a.status !== "disabled").map((a) => api.syncAccount(a.id)),
      );
    },
    onSettled: () => queryClient.invalidateQueries(),
  });

  if (!isLoading && data && data.accounts.length === 0) {
    return (
      <EmptyState
        title="Your portfolio starts here."
        body="Connect your first brokerage account to see your investments in one place."
        action={
          <Link
            to="/accounts"
            className="rounded-pill bg-teal px-5 py-2 text-[13px] font-semibold text-white transition-colors hover:bg-teal-dark"
          >
            + Connect account
          </Link>
        }
      />
    );
  }

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <PortfolioSummary
        summary={data?.summary}
        netWorth={data?.net_worth}
        onRefresh={() => refresh.mutate()}
        refreshing={refresh.isPending}
      />
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
        <div className="xl:col-span-2">
          <PerformanceChart />
        </div>
        <AllocationPanel allocation={data?.allocation ?? []} accounts={data?.accounts ?? []} />
      </div>

      <section className="surface-strong p-4 md:p-5">
        <div className="mb-2 flex items-center justify-between">
          <h2 className="display text-[18px] font-semibold tracking-tight">Top holdings</h2>
          <Link to="/holdings" className="text-xs font-semibold text-teal hover:text-teal-dark">
            View all →
          </Link>
        </div>
        <div className="divide-y divide-border/40">
          {(data?.top_holdings ?? []).map((h) => (
            <Link
              key={h.security_id}
              to="/holdings"
              className="flex items-center justify-between rounded-card px-2 py-2.5 transition-colors hover:bg-surface-subtle"
            >
              <div>
                <span className="display text-[14px] font-semibold">{h.symbol}</span>
                <span className="ml-2 text-xs text-ink-secondary">{formatINRCompact(h.current_value)}</span>
              </div>
              <span className={`num text-[13px] font-semibold ${pnlTone(h.pnl) === "positive" ? "text-positive" : pnlTone(h.pnl) === "negative" ? "text-negative" : "text-ink-secondary"}`}>
                {formatSignedINR(h.pnl)}
              </span>
            </Link>
          ))}
        </div>
      </section>
    </div>
  );
}
