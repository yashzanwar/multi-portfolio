// Mirrors backend api/schemas.py. Money arrives as strings; the UI parses
// for display only and never derives financial values.

export type AccountOut = {
  id: string;
  broker: string;
  nickname: string;
  masked_account_id: string;
  status: "connected" | "syncing" | "needs_reconnect" | "error" | "disabled";
  last_sync_at: string | null;
  enabled: boolean;
};

export type HoldingOut = {
  security_id: string;
  symbol: string;
  company_name: string | null;
  isin: string | null;
  quantity: string;
  average_cost: string;
  ltp: string | null;
  invested_value: string;
  current_value: string | null;
  pnl: string | null;
  pnl_percent: string | null;
  day_pnl: string | null;
  stale: boolean;
};

export type AccountSliceOut = {
  account_id: string;
  account_name: string;
  broker: string;
  quantity: string;
  average_cost: string;
  invested_value: string;
};

export type HoldingDetailOut = HoldingOut & {
  prev_close: string | null;
  accounts: AccountSliceOut[];
};

export type PositionAccountOut = {
  account_id: string;
  account_name: string;
  broker: string;
  quantity: string;
  average_price: string;
  invested_value: string;
};

export type PositionOut = {
  id: string;
  security_id: string;
  position_type: "DELIVERY" | "INTRADAY" | "FNO";
  instrument_type: "EQUITY" | "FUTURES" | "OPTIONS";
  symbol: string;
  company_name: string | null;
  exchange: string;
  product: string;
  quantity: string;
  average_price: string;
  ltp: string | null;
  invested_value: string;
  current_value: string | null;
  unrealized_pnl: string | null;
  realized_pnl: string;
  total_pnl: string | null;
  day_pnl: string | null;
  stale: boolean;
  accounts: PositionAccountOut[];
};

export type PositionsSummaryOut = {
  positions_count: number;
  unrealized_pnl: string;
  realized_pnl: string;
  total_pnl: string;
  day_pnl: string;
  unpriced_positions: number;
};

export type PositionsOut = {
  items: PositionOut[];
  summary: PositionsSummaryOut;
};

export type PortfolioSummaryOut = {
  invested_value: string;
  current_value: string;
  unrealized_pnl: string;
  pnl_percent: string | null;
  day_pnl: string | null;
  day_pnl_percent: string | null;
  holdings_count: number;
  stale_accounts: number;
  updated_at: string;
};

export type AllocationOut = {
  broker: string;
  current_value: string;
  weight_percent: string;
  accounts: AccountOut[];
};

export type NetWorthOut = {
  current_value: string;
  invested_value: string;
  pnl: string;
  pnl_percent: string | null;
  day_pnl: string;
  day_pnl_percent: string | null;
  stocks_value: string;
  mutual_funds_value: string;
  mutual_funds_xirr: string | null;
};

export type DashboardOut = {
  summary: PortfolioSummaryOut;
  net_worth: NetWorthOut | null;
  allocation: AllocationOut[];
  top_holdings: HoldingOut[];
  accounts: AccountOut[];
};

export type PerformancePointOut = {
  captured_on: string;
  current_value: string;
  invested_value: string;
  pnl: string;
};

export type PerformanceOut = {
  range: string;
  points: PerformancePointOut[];
  has_history: boolean;
};

export type BrokerOut = {
  name: string;
  display_name: string;
  auth_kind: "oauth_redirect" | "automated_totp";
};

export type PriceUpdate = {
  type: "price_update";
  security: string;
  ltp: string;
  current_value: string;
  unrealized_pnl: string;
  pnl_percent: string | null;
  day_pnl: string | null;
  summary: {
    current_value: string;
    invested_value: string;
    unrealized_pnl: string;
    pnl_percent: string | null;
    day_pnl: string | null;
    day_pnl_percent: string | null;
    updated_at: string;
  };
  at: string;
};

export type SnapshotMessage = {
  type: "snapshot";
  live_prices_connected: boolean;
  summary: {
    current_value: string;
    invested_value: string;
    unrealized_pnl: string;
    pnl_percent: string | null;
    day_pnl: string | null;
    day_pnl_percent: string | null;
    updated_at: string;
  };
};

export type MarketDataStatusMessage = {
  type: "market_data_status";
  connected: boolean;
};

export type PositionPriceUpdate = {
  type: "position_price_update";
  position_id: string;
  security: string;
  ltp: string;
  unrealized_pnl: string;
  total_pnl: string;
  day_pnl: string | null;
};

export type WsMessage =
  | PriceUpdate
  | SnapshotMessage
  | MarketDataStatusMessage
  | PositionPriceUpdate;

export interface RealisedSummaryOut {
  intraday: string;
  short_term: string;
  long_term: string;
  fno: string;
  other: string;
  total: string;
}

export interface RealisedAccountOut {
  account_id: string;
  account_name: string;
  broker: string;
  status: "ok" | "error" | "not_fetched" | "unsupported";
  error: string | null;
  fetched_at: string | null;
  summary: RealisedSummaryOut | null;
  charges: string | null;
}

export interface RealisedStockOut {
  account_id: string;
  account_name: string;
  broker: string;
  symbol: string;
  isin: string | null;
  category: "intraday" | "short_term" | "long_term" | "fno" | "other";
  quantity: string;
  buy_value: string;
  sell_value: string;
  profit: string;
  trades: number;
  first_entry: string | null;
  last_exit: string | null;
}

export interface FinancialYearOut {
  start: number;
  label: string;
}

export interface RealisedOut {
  fy: FinancialYearOut;
  available_years: FinancialYearOut[];
  refreshing: boolean;
  totals: RealisedSummaryOut;
  charges: string;
  accounts: RealisedAccountOut[];
  stocks: RealisedStockOut[];
}

export interface GmailStatusOut {
  configured: boolean;
  address: string | null;
  ok: boolean | null;
  angel_emails: { sender: string; subject: string; received_at: string }[];
}

export interface MfSchemeOut {
  isin: string;
  name: string;
  plan: string;
  scheme: string;
  amc: string;
  category: string;
  units: string;
  invested: string;
  current_value: string | null;
  pnl: string | null;
  pnl_percent: string | null;
  xirr: string | null;
  day_change: string | null;
  day_change_percent: string | null;
  nav: string | null;
  nav_date: string | null;
  first_investment: string | null;
  folios: { folio: string; units: string; cost: string }[];
}

export interface MfOut {
  configured: boolean;
  gmail_configured: boolean;
  history_complete: boolean;
  totals: {
    invested: string;
    current_value: string;
    pnl: string;
    pnl_percent: string | null;
    xirr: string | null;
    day_change: string;
    day_change_percent: string | null;
    nav_date: string | null;
  };
  allocation: Record<string, string>;
  schemes: MfSchemeOut[];
  sync: {
    running: boolean;
    status: "running" | "ok" | "error" | null;
    step: string | null;
    error: string | null;
    reference: string | null;
    started_at: string | null;
    last_success_at: string | null;
  };
}

export interface MfTransactionOut {
  date: string;
  isin: string;
  name: string;
  scheme: string;
  folio: string;
  type: string;
  amount: string | null;
  units: string | null;
  nav: string | null;
}

export interface MfSettingsOut {
  configured: boolean;
  email: string | null;
}
