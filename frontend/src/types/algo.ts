export type AlgoMode = "paper" | "live";

export interface AlgoStatus {
  mode: AlgoMode;
  enabled: boolean;
  kill_switch: boolean;
  market_open: boolean;
  feed_connected: boolean;
  feed_stale: boolean;
  feed_error: string | null;
  pairs: number;
  quotes: number;
  last_scan_at: string | null;
  live_ready: boolean;
  ban_list: string[] | null;
  corporate_actions_loaded: boolean;
}

export interface AlgoConfig {
  mode: AlgoMode;
  enabled: boolean;
  kill_switch: boolean;
  capital: string;
  max_open_trades: number;
  max_capital_per_trade_pct: string;
  futures_margin_pct: string;
  margin_buffer_pct: string;
  daily_loss_limit: string;
  min_annual_return_pct: string;
  risk_free_rate_pct: string;
  max_spread_pct: string;
  min_days_to_expiry: number;
  max_days_to_expiry: number;
  blocklist: string[];
  max_basis_pct: string;
  max_annual_return_pct: string;
  skip_fno_ban: boolean;
  skip_corporate_actions: boolean;
  exit_hurdle_annual_pct: string;
  feed_stale_sec: number;
  expiry_exit_time: string;
  entry_start: string;
  entry_end: string;
  session_end: string;
  fut_leg_timeout_sec: number;
  spot_leg_timeout_sec: number;
  max_reprice_attempts: number;
  reprice_step_pct: string;
  scan_interval_sec: number;
  record_interval_sec: number;
  idle_cash_yield_pct: string;
  settlement_buffer_days: number;
}

export interface ScannerRow {
  key: string;
  symbol: string;
  expiry: string;
  lot_size: number;
  spot_bid: string;
  spot_ask: string;
  fut_bid: string;
  fut_ask: string;
  basis: string;
  basis_pct: string;
  fair_fut: string;
  excess: string;
  days_to_expiry: number;
  gross_pnl: string;
  costs: string;
  net_pnl: string;
  capital_required: string;
  annual_return_pct: string;
  tradable: boolean;
  reasons: string[];
}

export interface ScannerPayload {
  updated_at: string | null;
  feed_connected: boolean;
  rows: ScannerRow[];
}

export interface AlgoTrade {
  id: string;
  mode: AlgoMode;
  status: string;
  symbol: string;
  expiry: string;
  lot_size: number;
  qty: number;
  spot_symbol: string;
  fut_symbol: string;
  spot_entry: string;
  fut_entry: string;
  spot_exit: string | null;
  fut_exit: string | null;
  capital_required: string;
  expected_annual_pct: string;
  expected_net_pnl: string;
  costs: string | null;
  realized_pnl: string | null;
  exit_reason: string | null;
  message: string | null;
  opened_at: string;
  closed_at: string | null;
  current_basis?: string;
  unrealized_pnl?: string;
}

export interface AlgoOrder {
  id: string;
  purpose: string;
  leg: string;
  broker_order_id: string;
  tradingsymbol: string;
  side: string;
  qty: number;
  limit_price: string;
  status: string;
  filled_qty: number;
  avg_price: string;
  message: string | null;
  created_at: string;
}

export interface WhatIf {
  id: string;
  symbol: string;
  expiry: string;
  qty: number;
  spot_entry: string;
  fut_entry: string;
  capital_required: string;
  expected_annual_pct: string;
  status: string;
  current_pnl: string;
  current_annual_pct: string;
  exit_reason: string | null;
  traded: boolean;
  opened_at: string;
  closed_at: string | null;
}

export interface AlgoEvent {
  id?: string;
  level: string;
  message: string;
  created_at: string;
}

export interface BacktestSummary {
  start: string | null;
  end: string | null;
  trading_days: number;
  capital: number;
  final_equity: number;
  net_pnl: number;
  total_return_pct: number;
  cagr_pct: number;
  sharpe: number | null;
  max_drawdown_pct: number;
  beta_to_nifty: number | null;
  trades: number;
  win_rate_pct: number | null;
  avg_days_held: number | null;
  early_exit_pct: number | null;
  total_costs: number;
  open_at_end: number;
  in_trade_annual_return_pct: number | null;
  capital_utilisation_pct: number | null;
  days_in_trades: number;
  idle_cash_yield_pct: number;
  settlement_buffer_days: number;
  idle_interest: number;
  blended_net_pnl: number;
  blended_cagr_pct: number;
  filtered_opportunities?: Record<string, number>;
}

export interface BacktestTrade {
  symbol: string;
  expiry: string;
  qty: number;
  opened_at: string;
  closed_at: string;
  entry_basis: string;
  exit_basis: string;
  gross_pnl: string;
  costs: string;
  net_pnl: string;
  capital: string;
  days_held: number;
  annual_return_pct: string;
  expected_annual_pct: string;
  exit_reason: string;
}

export interface BacktestRunListItem {
  id: string;
  source: "bhavcopy" | "recordings";
  start: string;
  end: string;
  status: "running" | "done" | "failed";
  error: string | null;
  created_at: string;
  summary: BacktestSummary | null;
}

export interface BacktestRun extends Omit<BacktestRunListItem, "summary"> {
  params: Record<string, unknown>;
  result: {
    summary: BacktestSummary;
    equity_curve: { date: string; equity: number }[];
    monthly_returns: { month: string; return_pct: number }[];
    trades: BacktestTrade[];
  } | null;
}

export type AlgoWsMessage =
  | ({ type: "algo_scanner" } & ScannerPayload)
  | ({ type: "algo_status" } & AlgoStatus)
  | ({ type: "algo_event" } & AlgoEvent);

export interface ExecutionStats {
  attempts: number;
  opened: number;
  skipped_fut_not_filled: number;
  unwound: number;
  partial_fills: number;
  unwind_rate_pct: number | null;
  unwind_pnl: string;
}
