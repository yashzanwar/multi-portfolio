import type {
  AccountOut,
  AllocationOut,
  BrokerOut,
  DashboardOut,
  HoldingDetailOut,
  HoldingOut,
  PerformanceOut,
  PositionsOut,
  RealisedOut,
  GmailStatusOut,
  MfOut,
  MfSettingsOut,
  MfTransactionOut,
} from "../types/api";
import type {
  AlgoConfig,
  AlgoEvent,
  AlgoOrder,
  AlgoStatus,
  AlgoTrade,
  BacktestRun,
  ExecutionStats,
  BacktestRunListItem,
  ScannerPayload,
  WhatIf,
} from "../types/algo";

export class ApiError extends Error {
  constructor(
    public code: string,
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!resp.ok) {
    let code = "UNKNOWN";
    let message = `Request failed (${resp.status})`;
    try {
      const body = await resp.json();
      if (body?.code) code = body.code;
      if (body?.message) message = body.message;
      else if (body?.detail) message = body.detail;
    } catch {
      // non-JSON error body
    }
    throw new ApiError(code, message, resp.status);
  }
  if (resp.status === 204) return undefined as T;
  return resp.json() as Promise<T>;
}

export const api = {
  dashboard: () => request<DashboardOut>("/api/dashboard"),
  holdings: (params?: Record<string, string>) => {
    const qs = params ? `?${new URLSearchParams(params)}` : "";
    return request<HoldingOut[]>(`/api/holdings${qs}`);
  },
  holdingDetail: (symbol: string) =>
    request<HoldingDetailOut>(`/api/holdings/${encodeURIComponent(symbol)}`),
  positions: (params?: Record<string, string>) => {
    const qs = params ? `?${new URLSearchParams(params)}` : "";
    return request<PositionsOut>(`/api/positions${qs}`);
  },
  accounts: () => request<AccountOut[]>("/api/accounts"),
  connectAccount: (
    broker: string,
    credentials?: {
      apiKey: string;
      apiSecret?: string;
      clientCode?: string;
      pin?: string;
      totpSecret?: string;
      userId?: string;
      password?: string;
      totpQrImage?: string;
    },
    accountId?: string,
  ) =>
    request<{ login_url: string; state: string }>("/api/accounts/connect", {
      method: "POST",
      body: JSON.stringify({
        broker,
        account_id: accountId,
        api_key: credentials?.apiKey,
        api_secret: credentials?.apiSecret,
        client_code: credentials?.clientCode,
        pin: credentials?.pin,
        totp_secret: credentials?.totpSecret,
        user_id: credentials?.userId,
        password: credentials?.password,
        totp_qr_image: credentials?.totpQrImage,
      }),
    }),
  saveAutoLogin: (
    id: string,
    login: { userId: string; password: string; totpSecret?: string; totpQrImage?: string },
  ) =>
    request<{ login_url: string; state: string }>(`/api/accounts/${id}/auto-login`, {
      method: "PUT",
      body: JSON.stringify({
        user_id: login.userId,
        password: login.password,
        totp_secret: login.totpSecret,
        totp_qr_image: login.totpQrImage,
      }),
    }),
  requestUpstoxToken: (id: string) =>
    request<{ status: string; approve_before: string | null }>(
      `/api/accounts/${id}/request-token`,
      { method: "POST" },
    ),
  syncAccount: (id: string) =>
    request<{ status: string; error_code: string | null }>(`/api/accounts/${id}/sync`, {
      method: "POST",
    }),
  reconnectAccount: (id: string, totpCode?: string) =>
    request<{ login_url: string; state: string }>(`/api/accounts/${id}/reconnect`, {
      method: "POST",
      body: totpCode ? JSON.stringify({ totp_code: totpCode }) : undefined,
    }),
  patchAccount: (id: string, patch: { nickname?: string; enabled?: boolean }) =>
    request<AccountOut>(`/api/accounts/${id}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  deleteAccount: (id: string) => request<void>(`/api/accounts/${id}`, { method: "DELETE" }),
  brokers: () => request<BrokerOut[]>("/api/brokers"),
  gmailStatus: () => request<GmailStatusOut>("/api/integrations/gmail"),
  saveGmail: (address: string, appPassword: string) =>
    request<GmailStatusOut>("/api/integrations/gmail", {
      method: "PUT",
      body: JSON.stringify({ address, app_password: appPassword }),
    }),
  testGmail: () => request<GmailStatusOut>("/api/integrations/gmail/test", { method: "POST" }),
  deleteGmail: () => request<void>("/api/integrations/gmail", { method: "DELETE" }),
  realised: (fy?: number) => request<RealisedOut>(`/api/realised${fy ? `?fy=${fy}` : ""}`),
  refreshRealised: (fy: number) =>
    request<{ refreshing: boolean }>(`/api/realised/refresh?fy=${fy}`, { method: "POST" }),
  allocation: () => request<AllocationOut[]>("/api/portfolio/allocation"),
  performance: (range: string) => request<PerformanceOut>(`/api/portfolio/performance?range=${range}`),
  mf: () => request<MfOut>("/api/mf"),
  mfTransactions: (limit = 2000) =>
    request<MfTransactionOut[]>(`/api/mf/transactions?limit=${limit}`),
  refreshMf: (full = false) =>
    request<{ started: boolean }>(`/api/mf/refresh${full ? "?full=true" : ""}`, { method: "POST" }),
  uploadMfCas: (file: File, password?: string) =>
    request<{ schemes: number }>(
      `/api/mf/upload${password ? `?${new URLSearchParams({ password })}` : ""}`,
      { method: "POST", body: file, headers: { "Content-Type": "application/pdf" } },
    ),
  mfSettings: () => request<MfSettingsOut>("/api/mf/settings"),
  saveMfSettings: (email: string, pdfPassword: string) =>
    request<MfSettingsOut>("/api/mf/settings", {
      method: "PUT",
      body: JSON.stringify({ email, pdf_password: pdfPassword }),
    }),
  deleteMfSettings: () => request<void>("/api/mf/settings", { method: "DELETE" }),
};

export const algoApi = {
  status: () => request<AlgoStatus>("/api/algo/status"),
  config: () => request<AlgoConfig>("/api/algo/config"),
  saveConfig: (config: AlgoConfig, confirmLive = false) =>
    request<AlgoConfig>(`/api/algo/config${confirmLive ? "?confirm_live=true" : ""}`, {
      method: "PUT",
      body: JSON.stringify(config),
    }),
  kill: () => request<AlgoStatus>("/api/algo/kill", { method: "POST" }),
  resume: () => request<AlgoStatus>("/api/algo/resume", { method: "POST" }),
  reconnectFeed: () => request<AlgoStatus>("/api/algo/feed/reconnect", { method: "POST" }),
  scanner: () => request<ScannerPayload>("/api/algo/scanner"),
  trades: (status?: "open" | "closed") =>
    request<AlgoTrade[]>(`/api/algo/trades${status ? `?status=${status}` : ""}`),
  executionStats: () => request<ExecutionStats>("/api/algo/execution-stats"),
  tradeOrders: (id: string) => request<AlgoOrder[]>(`/api/algo/trades/${id}/orders`),
  closeTrade: (id: string) =>
    request<{ status: string }>(`/api/algo/trades/${id}/close`, { method: "POST" }),
  whatIfs: (status?: "open" | "closed") =>
    request<WhatIf[]>(`/api/algo/what-ifs${status ? `?status=${status}` : ""}`),
  events: () => request<AlgoEvent[]>("/api/algo/events"),
  recordings: () => request<string[]>("/api/algo/recordings"),
  backtests: () => request<BacktestRunListItem[]>("/api/algo/backtests"),
  backtest: (id: string) => request<BacktestRun>(`/api/algo/backtests/${id}`),
  runBacktest: (body: {
    source: "bhavcopy" | "recordings";
    start: string;
    end: string;
    half_spread_pct?: string;
    overrides?: Partial<AlgoConfig>;
  }) =>
    request<{ id: string }>("/api/algo/backtests", {
      method: "POST",
      body: JSON.stringify(body),
    }),
};
