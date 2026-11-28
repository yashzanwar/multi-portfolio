import { useMutation, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { useEffect, useState } from "react";
import { type ApiError, algoApi } from "../../services/api";
import type { AlgoConfig } from "../../types/algo";

type Field = { key: keyof AlgoConfig; label: string; help: string; kind?: "time" | "list" | "bool" };
const GROUPS: { title: string; fields: Field[] }[] = [
  {
    title: "Capital & risk",
    fields: [
      { key: "capital", label: "Algo capital (₹)", help: "Total money the algo may use." },
      { key: "max_open_trades", label: "Max open trades", help: "Pairs held at once." },
      { key: "max_capital_per_trade_pct", label: "Max capital per trade %", help: "Share of capital for one pair." },
      { key: "futures_margin_pct", label: "Futures margin %", help: "Estimated margin on the short futures." },
      { key: "margin_buffer_pct", label: "Margin buffer %", help: "Extra headroom on margin for expiry-week hikes." },
      { key: "daily_loss_limit", label: "Daily loss limit (₹)", help: "No new entries after this realised loss." },
    ],
  },
  {
    title: "Entry rules",
    fields: [
      { key: "min_annual_return_pct", label: "Min annual return %", help: "After all costs, on capital used." },
      { key: "risk_free_rate_pct", label: "Risk-free rate %", help: "Used for fair futures value." },
      { key: "max_spread_pct", label: "Max bid–ask spread %", help: "Per leg." },
      { key: "min_days_to_expiry", label: "Min days to expiry", help: "" },
      { key: "max_days_to_expiry", label: "Max days to expiry", help: "" },
      { key: "blocklist", label: "Blocklist", help: "Comma-separated symbols to never trade.", kind: "list" },
      { key: "max_basis_pct", label: "Max basis %", help: "Bigger gaps are treated as bad data / events." },
      { key: "max_annual_return_pct", label: "Max annual return %", help: "Above this is 'too good to be true'." },
      { key: "skip_fno_ban", label: "Skip F&O ban stocks", help: "No new futures positions allowed in ban.", kind: "bool" },
      { key: "skip_corporate_actions", label: "Skip corporate actions", help: "Any ex-date (dividend, split, bonus…) before expiry.", kind: "bool" },
      { key: "entry_start", label: "Entry start", help: "IST", kind: "time" },
      { key: "entry_end", label: "Entry end", help: "IST", kind: "time" },
    ],
  },
  {
    title: "Exit rules",
    fields: [
      { key: "exit_hurdle_annual_pct", label: "Exit hurdle (annual %)", help: "Exit early when the gap left, annualised over days left, falls below this." },
      { key: "expiry_exit_time", label: "Expiry-day exit time", help: "Avoid physical settlement.", kind: "time" },
    ],
  },
  {
    title: "Execution",
    fields: [
      { key: "fut_leg_timeout_sec", label: "Futures leg timeout (s)", help: "" },
      { key: "spot_leg_timeout_sec", label: "Stock leg timeout (s)", help: "" },
      { key: "max_reprice_attempts", label: "Re-price attempts", help: "" },
      { key: "reprice_step_pct", label: "Re-price step %", help: "Price improvement per attempt." },
      { key: "scan_interval_sec", label: "Scan interval (s)", help: "" },
      { key: "feed_stale_sec", label: "Stalled feed after (s)", help: "No ticks at all for this long pauses trading and reconnects." },
      { key: "record_interval_sec", label: "Record interval (s)", help: "Backtest data capture." },
    ],
  },
  {
    title: "Idle cash (backtest reporting)",
    fields: [
      { key: "idle_cash_yield_pct", label: "Idle cash yield %", help: "e.g. liquid ETF / liquid fund rate." },
      { key: "settlement_buffer_days", label: "Settlement buffer (days)", help: "Capital locked before and after each trade." },
    ],
  },
];

export function SettingsTab({ config }: { config: AlgoConfig }) {
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<Record<string, string>>({});
  useEffect(() => {
    const next: Record<string, string> = {};
    for (const [k, v] of Object.entries(config)) next[k] = Array.isArray(v) ? v.join(", ") : String(v);
    setDraft(next);
  }, [config]);

  const save = useMutation({
    mutationFn: ({ cfg, confirmLive }: { cfg: AlgoConfig; confirmLive: boolean }) =>
      algoApi.saveConfig(cfg, confirmLive),
    onSuccess: (cfg) => {
      queryClient.setQueryData(["algo", "config"], cfg);
      void queryClient.invalidateQueries({ queryKey: ["algo", "status"] });
    },
  });

  const build = (mode: AlgoConfig["mode"]): AlgoConfig => {
    const out: Record<string, unknown> = { ...config, mode };
    for (const group of GROUPS)
      for (const f of group.fields) {
        const raw = draft[f.key] ?? "";
        const original = config[f.key];
        out[f.key] =
          f.kind === "list"
            ? raw.split(",").map((s) => s.trim().toUpperCase()).filter(Boolean)
            : f.kind === "bool"
              ? raw === "true"
              : typeof original === "number"
              ? Number(raw)
              : raw;
      }
    return out as unknown as AlgoConfig;
  };

  const switchMode = (mode: AlgoConfig["mode"]) => {
    if (mode === "live") {
      const ok = confirm(
        "Switch to LIVE trading?\n\nReal orders will be placed on your Angel One account with real money. " +
          "Make sure you have paper-traded for 2–4 weeks and that your algo/static IP is registered with Angel One.",
      );
      if (!ok) return;
    }
    save.mutate({ cfg: build(mode), confirmLive: mode === "live" });
  };

  return (
    <div className="space-y-4">
      <section className="surface-strong flex flex-col gap-3 p-4 md:flex-row md:items-center md:justify-between">
        <div>
          <h2 className="display text-[16px] font-semibold">Trading mode</h2>
          <p className="text-xs text-ink-muted">
            Paper uses live bid/ask with simulated fills. Live sends real limit orders to Angel One.
            You can only switch when no trades are open.
          </p>
        </div>
        <div className="inline-flex gap-0.5 rounded-pill border border-border/70 bg-surface-subtle p-0.5">
          {(["paper", "live"] as const).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => config.mode !== m && switchMode(m)}
              className={clsx(
                "rounded-pill px-4 py-1.5 text-xs font-semibold uppercase tracking-wide",
                config.mode === m ? (m === "live" ? "bg-negative text-white" : "bg-teal text-white") : "text-ink-muted hover:text-ink",
              )}
            >
              {m}
            </button>
          ))}
        </div>
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        {GROUPS.map((group) => (
          <section key={group.title} className="surface-strong p-4">
            <h3 className="display mb-3 text-[15px] font-semibold">{group.title}</h3>
            <div className="space-y-2.5">
              {group.fields.map((f) => (
                <label key={f.key} className="grid grid-cols-[1fr_150px] items-center gap-3 text-[13px]">
                  <span>
                    {f.label}
                    {f.help && <span className="block text-[11px] text-ink-muted">{f.help}</span>}
                  </span>
                  {f.kind === "bool" ? (
                    <input
                      type="checkbox"
                      checked={draft[f.key] === "true"}
                      onChange={(e) => setDraft({ ...draft, [f.key]: String(e.target.checked) })}
                      className="h-4 w-4 justify-self-end accent-teal"
                    />
                  ) : (
                  <input
                    type={f.kind === "time" ? "time" : "text"}
                    value={f.kind === "time" ? (draft[f.key] ?? "").slice(0, 5) : (draft[f.key] ?? "")}
                    onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}
                    className="num rounded-card border border-border bg-surface px-3 py-1.5 text-right outline-none focus:border-teal"
                  />
                  )}
                </label>
              ))}
            </div>
          </section>
        ))}
      </div>

      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={() => save.mutate({ cfg: build(config.mode), confirmLive: false })}
          disabled={save.isPending}
          className="rounded-pill bg-teal px-5 py-2 text-[13px] font-medium text-white hover:bg-teal-dark disabled:opacity-50"
        >
          {save.isPending ? "Saving…" : "Save settings"}
        </button>
        {save.isSuccess && <span className="text-xs text-positive">Saved.</span>}
        {save.error && <span className="text-xs text-negative">{(save.error as ApiError).message}</span>}
      </div>
    </div>
  );
}
