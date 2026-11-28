import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { OctagonX, Power } from "lucide-react";
import { useState } from "react";
import { ActivityTab } from "../components/algo/ActivityTab";
import { BacktestTab } from "../components/algo/BacktestTab";
import { ScannerTab } from "../components/algo/ScannerTab";
import { SettingsTab } from "../components/algo/SettingsTab";
import { Segmented } from "../components/algo/shared";
import { TradesTab } from "../components/algo/TradesTab";
import { WhatIfTab } from "../components/algo/WhatIfTab";
import { Skeleton } from "../components/common/primitives";
import { algoApi } from "../services/api";

const TABS = [
  { id: "scanner", label: "Scanner" },
  { id: "trades", label: "Trades" },
  { id: "whatif", label: "What-if" },
  { id: "backtest", label: "Backtest" },
  { id: "settings", label: "Settings" },
  { id: "activity", label: "Activity" },
] as const;
type Tab = (typeof TABS)[number]["id"];

function Pill({ ok, label, tone }: { ok: boolean; label: string; tone?: "danger" }) {
  return (
    <span
      className={clsx(
        "inline-flex items-center gap-1.5 rounded-pill border px-2.5 py-1 text-xs font-medium",
        tone === "danger"
          ? "border-negative/30 bg-negative-soft text-negative"
          : ok
            ? "border-positive/30 bg-positive-soft text-positive"
            : "border-border bg-surface-subtle text-ink-muted",
      )}
    >
      <span className={clsx("h-1.5 w-1.5 rounded-full", tone === "danger" ? "bg-negative" : ok ? "bg-positive" : "bg-ink-muted")} />
      {label}
    </span>
  );
}

export function Algo() {
  const [tab, setTab] = useState<Tab>("scanner");
  const queryClient = useQueryClient();
  const status = useQuery({ queryKey: ["algo", "status"], queryFn: algoApi.status, refetchInterval: 15_000 });
  const config = useQuery({ queryKey: ["algo", "config"], queryFn: algoApi.config });

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["algo", "status"] });
    void queryClient.invalidateQueries({ queryKey: ["algo", "config"] });
  };
  const kill = useMutation({ mutationFn: algoApi.kill, onSettled: refresh });
  const resume = useMutation({ mutationFn: algoApi.resume, onSettled: refresh });
  const reconnect = useMutation({ mutationFn: algoApi.reconnectFeed, onSettled: refresh });
  const toggle = useMutation({
    mutationFn: () => algoApi.saveConfig({ ...config.data!, enabled: !config.data!.enabled }),
    onSettled: refresh,
  });

  const s = status.data;
  const cfg = config.data;

  return (
    <div className="mx-auto max-w-[1300px]">
      <div className="mb-5 flex flex-col gap-3 xl:flex-row xl:items-start xl:justify-between">
        <div>
          <h1 className="display text-[26px] font-semibold tracking-tight">Algo · Cash–futures arbitrage</h1>
          <p className="mt-0.5 text-[13px] text-ink-muted">
            Buy the stock, sell its futures, collect the basis by expiry. Market-neutral by construction.
          </p>
          {s && (
            <div className="mt-2 flex flex-wrap gap-1.5">
              <Pill ok={s.mode === "live"} tone={s.mode === "live" ? "danger" : undefined} label={s.mode === "live" ? "LIVE" : "Paper"} />
              <Pill ok={s.enabled} label={s.enabled ? "Auto-trading on" : "Auto-trading off"} />
              <Pill ok={s.market_open} label={s.market_open ? "Market open" : "Market closed"} />
              {s.feed_stale ? (
                <Pill ok={false} tone="danger" label="Feed stalled: trading paused" />
              ) : (
                <Pill ok={s.feed_connected} label={s.feed_connected ? `Depth feed · ${s.pairs} pairs` : "Depth feed offline"} />
              )}
              {s.kill_switch && <Pill ok={false} tone="danger" label="Kill switch ON" />}
              {s.ban_list && (
                <span title={s.ban_list.join(", ")}>
                  <Pill ok={s.ban_list.length === 0} label={`F&O ban: ${s.ban_list.length ? s.ban_list.join(", ") : "none"}`} />
                </span>
              )}
            </div>
          )}
          {s?.feed_error && (
            <div className="mt-1.5 flex max-w-3xl items-start gap-3 text-xs text-warning">
              <p>{s.feed_error}</p>
              <button
                type="button"
                onClick={() => reconnect.mutate()}
                disabled={reconnect.isPending}
                className="shrink-0 rounded-pill border border-border bg-surface px-3 py-1 font-medium text-ink hover:bg-surface-subtle disabled:opacity-50"
              >
                Reconnect feed
              </button>
            </div>
          )}
        </div>
        <div className="flex gap-2">
          {cfg && !s?.kill_switch && (
            <button
              type="button"
              onClick={() => toggle.mutate()}
              disabled={toggle.isPending}
              className={clsx(
                "inline-flex items-center gap-1.5 rounded-pill px-4 py-2 text-[13px] font-medium",
                cfg.enabled ? "border border-border bg-surface text-ink hover:bg-surface-subtle" : "bg-teal text-white hover:bg-teal-dark",
              )}
            >
              <Power size={14} />
              {cfg.enabled ? "Pause entries" : "Start auto-trading"}
            </button>
          )}
          {s?.kill_switch ? (
            <button
              type="button"
              onClick={() => resume.mutate()}
              className="rounded-pill border border-border bg-surface px-4 py-2 text-[13px] font-medium hover:bg-surface-subtle"
            >
              Reset kill switch
            </button>
          ) : (
            <button
              type="button"
              onClick={() => {
                if (confirm("KILL SWITCH: stop all entries and close every open algo trade now?")) kill.mutate();
              }}
              className="inline-flex items-center gap-1.5 rounded-pill bg-negative px-4 py-2 text-[13px] font-semibold text-white hover:opacity-90"
            >
              <OctagonX size={14} />
              Kill switch
            </button>
          )}
        </div>
      </div>

      <div className="mb-4 overflow-x-auto">
        <Segmented options={TABS} value={tab} onChange={setTab} />
      </div>

      {config.isError ? (
        <div className="surface-strong p-5 text-[13px]">
          <div className="font-semibold text-negative">Algo API not reachable.</div>
          <p className="mt-1 text-ink-secondary">
            The backend didn't return algo data ({(config.error as Error).message}). Restart it
            with <code>make backend</code> so the new algo routes load.
          </p>
        </div>
      ) : !cfg ? (
        <Skeleton className="h-64 w-full" />
      ) : tab === "scanner" ? (
        <ScannerTab minAnnual={Number(cfg.min_annual_return_pct)} />
      ) : tab === "trades" ? (
        <TradesTab />
      ) : tab === "whatif" ? (
        <WhatIfTab />
      ) : tab === "backtest" ? (
        <BacktestTab config={cfg} />
      ) : tab === "settings" ? (
        <SettingsTab config={cfg} />
      ) : (
        <ActivityTab />
      )}
    </div>
  );
}
