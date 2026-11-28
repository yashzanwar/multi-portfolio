import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { RefreshCw, Upload } from "lucide-react";
import { Fragment, useMemo, useRef, useState } from "react";
import { EmptyState, PnlValue, Skeleton, SortTh } from "../components/common/primitives";
import { num, useSort } from "../hooks/useSort";
import { api, ApiError } from "../services/api";
import type { MfOut, MfSchemeOut, MfTransactionOut } from "../types/api";
import { formatINR, formatPercent, formatQty, formatRelativeTime, pnlTone } from "../utils/format";

const TD = "px-3 py-3";
const TD_R = "px-3 py-3 text-right num whitespace-nowrap";
const INPUT =
  "mt-1 w-full rounded-card border border-border bg-surface px-3 py-2 text-[13px] text-ink outline-none focus:border-teal";

const STEP_LABEL: Record<string, string> = {
  requesting: "Requesting statement from CAMS…",
  waiting_for_email: "Waiting for the CAS email (usually 5–20 min)…",
  importing: "Importing statement…",
};

function formatDate(iso: string | null) {
  if (!iso) return "—";
  return new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "2-digit",
  });
}

function titleCase(s: string) {
  return s.charAt(0) + s.slice(1).toLowerCase();
}

function Metric({
  label,
  value,
  signed,
  sub,
  percent,
}: {
  label: string;
  value: string | null;
  signed?: boolean;
  sub?: string | null;
  percent?: boolean;
}) {
  const tone = signed ? pnlTone(value) : "neutral";
  return (
    <div className="min-w-0 px-4 py-4 md:px-5">
      <div className="text-[11px] font-semibold uppercase tracking-[0.1em] text-ink-muted">{label}</div>
      <div
        className={clsx(
          "display num mt-1 whitespace-nowrap text-[17px] font-semibold sm:text-[19px]",
          tone === "positive" && "text-positive",
          tone === "negative" && "text-negative",
          tone === "neutral" && "text-ink",
        )}
      >
        {percent ? formatPercent(value) : formatINR(value)}
      </div>
      {sub && <div className="num mt-0.5 text-xs text-ink-muted">{sub}</div>}
    </div>
  );
}

function SetupCard({ onSaved }: { onSaved: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const save = useMutation({
    mutationFn: () => api.saveMfSettings(email, password),
    onSuccess: onSaved,
  });
  return (
    <section className="surface-strong mb-5 p-5">
      <h2 className="display text-[16px] font-semibold">Set up automatic CAS</h2>
      <p className="mt-1 text-xs leading-relaxed text-ink-muted">
        Once a day the app requests a detailed CAMS + KFintech statement, reads it from your Gmail
        and imports every fund. Use the email registered with your folios. The PDF password is one
        you choose; it's stored encrypted.
      </p>
      <form
        className="mt-3"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="text-xs font-medium text-ink-secondary">
            Registered email
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} className={INPUT} />
          </label>
          <label className="text-xs font-medium text-ink-secondary">
            PDF password (8+ characters)
            <input
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className={INPUT}
            />
          </label>
        </div>
        <button
          type="submit"
          disabled={!email || password.length < 8 || save.isPending}
          className="mt-3 rounded-pill bg-teal px-4 py-2 text-[13px] font-semibold text-white disabled:opacity-50"
        >
          {save.isPending ? "Saving…" : "Save"}
        </button>
        {save.error && (
          <div className="mt-2 text-[13px] text-negative">
            {save.error instanceof ApiError ? save.error.message : "Could not save."}
          </div>
        )}
      </form>
    </section>
  );
}

const SCHEME_SORT = {
  name: (s: MfSchemeOut) => s.name.toLowerCase(),
  units: (s: MfSchemeOut) => num(s.units),
  nav: (s: MfSchemeOut) => num(s.nav),
  invested: (s: MfSchemeOut) => num(s.invested),
  current_value: (s: MfSchemeOut) => num(s.current_value),
  pnl: (s: MfSchemeOut) => num(s.pnl),
  pnl_percent: (s: MfSchemeOut) => num(s.pnl_percent),
  xirr: (s: MfSchemeOut) => num(s.xirr),
  day_change: (s: MfSchemeOut) => num(s.day_change),
};

function SchemesTable({ schemes }: { schemes: MfSchemeOut[] }) {
  const [open, setOpen] = useState<string | null>(null);
  const { sorted, sort, toggle } = useSort(schemes, SCHEME_SORT, { key: "current_value", dir: "desc" });
  const th = (key: keyof typeof SCHEME_SORT, label: string, align: "left" | "right" = "right") => (
    <SortTh
      label={label}
      active={sort.key === key}
      dir={sort.dir}
      align={align}
      onClick={() => toggle(key, key === "name" ? "asc" : "desc")}
    />
  );
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[980px] border-collapse text-[13px]">
        <thead>
          <tr className="border-b border-border bg-surface-subtle/70">
            {th("name", "Fund", "left")}
            {th("units", "Units")}
            {th("nav", "NAV")}
            {th("invested", "Invested")}
            {th("current_value", "Current")}
            {th("pnl", "P&L")}
            {th("xirr", "XIRR")}
            {th("day_change", "Day")}
          </tr>
        </thead>
        <tbody>
          {sorted.map((s) => (
            <Fragment key={s.isin}>
              <tr
                onClick={() => setOpen(open === s.isin ? null : s.isin)}
                className="cursor-pointer border-b border-border/35 hover:bg-surface-subtle"
              >
                <td className={TD}>
                  <div className="font-semibold" title={s.scheme}>
                    {s.name}
                  </div>
                  <div className="text-xs text-ink-muted">
                    {[s.plan, titleCase(s.category), s.folios.length > 1 ? `${s.folios.length} folios` : null]
                      .filter(Boolean)
                      .join(" · ")}
                  </div>
                </td>
                <td className={TD_R}>{formatQty(s.units)}</td>
                <td className={TD_R}>
                  {s.nav ?? "—"}
                  <div className="text-xs text-ink-muted">{formatDate(s.nav_date)}</div>
                </td>
                <td className={TD_R}>{formatINR(s.invested)}</td>
                <td className={clsx(TD_R, "font-medium")}>{formatINR(s.current_value)}</td>
                <td className={TD_R}>
                  <PnlValue value={s.pnl} />
                  <div className="text-xs text-ink-muted">{formatPercent(s.pnl_percent)}</div>
                </td>
                <td className={TD_R}>
                  {s.xirr == null ? (
                    <span className="text-ink-muted" title="Needs full transaction history">
                      —
                    </span>
                  ) : (
                    <span className={clsx("font-medium", pnlTone(s.xirr) === "negative" ? "text-negative" : "text-positive")}>
                      {formatPercent(s.xirr)}
                    </span>
                  )}
                </td>
                <td className={TD_R}>
                  {s.day_change == null ? (
                    <span className="text-ink-muted">—</span>
                  ) : (
                    <>
                      <PnlValue value={s.day_change} />
                      <div className="text-xs text-ink-muted">{formatPercent(s.day_change_percent)}</div>
                    </>
                  )}
                </td>
              </tr>
              {open === s.isin && (
                <>
                  {s.folios.map((f) => (
                    <tr key={f.folio} className="border-b border-border/35 bg-surface-subtle/50 text-xs">
                      <td className={clsx(TD, "pl-8 text-ink-secondary")}>Folio {f.folio}</td>
                      <td className={TD_R}>{formatQty(f.units)}</td>
                      <td />
                      <td className={TD_R}>{formatINR(f.cost)}</td>
                      <td colSpan={4} />
                    </tr>
                  ))}
                  <tr className="border-b border-border/35 bg-surface-subtle/50 text-xs text-ink-muted">
                    <td colSpan={8} className={clsx(TD, "pl-8")}>
                      {s.scheme} · {s.amc}
                      {s.first_investment && ` · investing since ${formatDate(s.first_investment)}`}
                    </td>
                  </tr>
                </>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const TXN_SORT = {
  date: (t: MfTransactionOut) => t.date,
  name: (t: MfTransactionOut) => t.name.toLowerCase(),
  type: (t: MfTransactionOut) => t.type,
  amount: (t: MfTransactionOut) => num(t.amount),
  units: (t: MfTransactionOut) => num(t.units),
  nav: (t: MfTransactionOut) => num(t.nav),
};

function Transactions() {
  const { data } = useQuery({ queryKey: ["mf-transactions"], queryFn: () => api.mfTransactions() });
  const [showAll, setShowAll] = useState(false);
  // Tax lines (stamp duty, STT) clutter the list; they're folded into cost and gains.
  const rows = useMemo(() => (data ?? []).filter((t) => t.units != null && Number(t.units) !== 0), [data]);
  const { sorted, sort, toggle } = useSort(rows, TXN_SORT, { key: "date", dir: "desc" });
  if (!rows.length) return null;
  const shown = showAll ? sorted : sorted.slice(0, 50);
  const th = (key: keyof typeof TXN_SORT, label: string, align: "left" | "right" = "right") => (
    <SortTh
      label={label}
      active={sort.key === key}
      dir={sort.dir}
      align={align}
      onClick={() => toggle(key, key === "name" || key === "type" ? "asc" : "desc")}
    />
  );
  return (
    <section className="surface-strong mt-5 overflow-hidden">
      <div className="flex items-center justify-between border-b border-border/60 px-4 py-3">
        <h2 className="display text-[16px] font-semibold text-ink">Transactions</h2>
        <span className="text-xs text-ink-muted">{rows.length} total</span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[760px] border-collapse text-[13px]">
          <thead>
            <tr className="border-b border-border bg-surface-subtle/70">
              {th("date", "Date", "left")}
              {th("name", "Fund", "left")}
              {th("type", "Type", "left")}
              {th("amount", "Amount")}
              {th("units", "Units")}
              {th("nav", "NAV")}
            </tr>
          </thead>
          <tbody>
            {shown.map((t, i) => (
              <tr key={`${t.date}-${t.isin}-${t.folio}-${i}`} className="border-b border-border/35 last:border-0">
                <td className={clsx(TD, "whitespace-nowrap")}>{formatDate(t.date)}</td>
                <td className={TD} title={t.scheme}>
                  {t.name}
                </td>
                <td className={clsx(TD, "whitespace-nowrap text-xs text-ink-secondary")}>
                  {titleCase(t.type.replace(/_/g, " "))}
                </td>
                <td className={TD_R}>{formatINR(t.amount)}</td>
                <td className={TD_R}>{formatQty(t.units)}</td>
                <td className={TD_R}>{t.nav ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {sorted.length > 50 && (
        <button
          onClick={() => setShowAll(!showAll)}
          className="w-full border-t border-border/60 py-2.5 text-xs font-semibold text-teal hover:bg-surface-subtle"
        >
          {showAll ? "Show fewer" : `Show all ${sorted.length}`}
        </button>
      )}
    </section>
  );
}

function syncLine(data: MfOut, busy: boolean) {
  if (busy) return STEP_LABEL[data.sync.step ?? ""] ?? "Refreshing…";
  if (data.sync.status === "error") return `Last refresh failed: ${data.sync.error ?? "unknown error"}`;
  return `Statement ${formatRelativeTime(data.sync.last_success_at)} · NAV ${formatDate(data.totals.nav_date)} · auto-refreshes daily`;
}

export function MutualFunds() {
  const queryClient = useQueryClient();
  const fileInput = useRef<HTMLInputElement>(null);
  const [uploadMsg, setUploadMsg] = useState<string | null>(null);
  const query = useQuery({
    queryKey: ["mf"],
    queryFn: api.mf,
    refetchInterval: (q) => (q.state.data?.sync.running ? 5000 : 60_000),
  });
  const data = query.data;
  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["mf"] });
    queryClient.invalidateQueries({ queryKey: ["mf-transactions"] });
  };

  const refresh = useMutation({ mutationFn: (full: boolean) => api.refreshMf(full), onSuccess: invalidate });
  const upload = useMutation({
    mutationFn: (file: File) => api.uploadMfCas(file),
    onSuccess: (r) => {
      setUploadMsg(`Imported ${r.schemes} funds.`);
      invalidate();
    },
    onError: (e) => setUploadMsg(e instanceof ApiError ? e.message : "Upload failed."),
  });

  const busy = !!data?.sync.running || refresh.isPending;
  const canRefresh = !!data?.configured && !!data.gmail_configured && !busy;
  const allocation = data
    ? Object.entries(data.allocation).sort((a, b) => Number(b[1]) - Number(a[1]))
    : [];
  const total = data ? Number(data.totals.current_value) : 0;

  return (
    <div className="mx-auto max-w-6xl">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h1 className="display text-[26px] font-semibold tracking-tight">Mutual Funds</h1>
        <div className="flex items-center gap-2">
          {data && (
            <span
              className={clsx(
                "max-w-md truncate text-xs",
                data.sync.status === "error" && !busy ? "text-negative" : "text-ink-muted",
              )}
            >
              {syncLine(data, busy)}
            </span>
          )}
          <input
            ref={fileInput}
            type="file"
            accept="application/pdf"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) upload.mutate(file);
              e.target.value = "";
            }}
          />
          <button
            onClick={() => fileInput.current?.click()}
            disabled={upload.isPending || !data?.configured}
            className="rounded-card p-1.5 text-ink-muted hover:bg-border/50 hover:text-ink disabled:opacity-60"
            title="Upload a CAS PDF"
          >
            <Upload size={14} />
          </button>
          <button
            onClick={() => refresh.mutate(false)}
            disabled={!canRefresh}
            className="rounded-card p-1.5 text-ink-muted hover:bg-border/50 hover:text-ink disabled:opacity-60"
            title="Request a fresh CAS now (opens Chrome briefly)"
          >
            <RefreshCw size={14} className={busy ? "animate-spin" : ""} />
          </button>
        </div>
      </div>

      {uploadMsg && <div className="mb-3 text-xs text-ink-secondary">{uploadMsg}</div>}
      {data && !data.configured && <SetupCard onSaved={invalidate} />}
      {data?.configured && !data.gmail_configured && (
        <div className="mb-5 rounded-card border border-warning/40 bg-warning/10 px-4 py-3 text-[13px]">
          Connect Gmail in Settings so the CAS email can be read automatically.
        </div>
      )}
      {data?.configured && data.schemes.length > 0 && !data.history_complete && (
        <div className="mb-5 flex flex-wrap items-center justify-between gap-2 rounded-card border border-warning/40 bg-warning/10 px-4 py-3 text-[13px]">
          <span>
            XIRR and realised gains need your full transaction history; the imported statement
            starts later than some of your investments.
          </span>
          <button
            onClick={() => refresh.mutate(true)}
            disabled={!canRefresh}
            className="rounded-pill bg-teal px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
          >
            Fetch full history
          </button>
        </div>
      )}

      <section className="surface-strong mb-5 overflow-hidden">
        {!data ? (
          <div className="grid grid-cols-2 gap-px bg-border/60 md:grid-cols-5">
            {Array.from({ length: 5 }, (_, i) => (
              <div key={i} className="bg-surface p-4 md:p-5">
                <Skeleton className="h-3 w-20" />
                <Skeleton className="mt-2 h-6 w-28" />
              </div>
            ))}
          </div>
        ) : (
          <>
            <div className="grid grid-cols-2 divide-x divide-y divide-border/60 md:grid-cols-5 md:divide-y-0">
              <Metric label="Current value" value={data.totals.current_value} />
              <Metric label="Invested" value={data.totals.invested} />
              <Metric
                label="Total P&L"
                value={data.totals.pnl}
                signed
                sub={formatPercent(data.totals.pnl_percent)}
              />
              <Metric label="XIRR" value={data.totals.xirr} signed percent sub="annualised" />
              <Metric
                label="Day change"
                value={data.totals.day_change}
                signed
                sub={data.totals.day_change_percent ? formatPercent(data.totals.day_change_percent) : null}
              />
            </div>
            {allocation.length > 0 && (
              <div className="flex flex-wrap gap-x-5 gap-y-1 border-t border-border/60 px-4 py-2 text-xs text-ink-muted md:px-5">
                {allocation.map(([cat, value]) => (
                  <span key={cat}>
                    {titleCase(cat)}{" "}
                    <span className="num font-medium text-ink-secondary">
                      {total ? ((Number(value) / total) * 100).toFixed(1) : "0"}%
                    </span>
                  </span>
                ))}
              </div>
            )}
          </>
        )}
      </section>

      <section className="surface-strong overflow-hidden">
        <div className="border-b border-border/60 px-4 py-3">
          <h2 className="display text-[16px] font-semibold text-ink">Funds</h2>
        </div>
        {!data ? (
          <div className="space-y-2 p-5">
            {Array.from({ length: 5 }, (_, i) => (
              <Skeleton key={i} className="h-10 w-full" />
            ))}
          </div>
        ) : data.schemes.length === 0 ? (
          <EmptyState
            title={busy ? "Fetching your statement…" : "No mutual funds yet."}
            body={
              busy
                ? "CAMS emails the statement within a few minutes; it's imported automatically."
                : "Refresh to request your CAS, or upload a CAS PDF you already have."
            }
          />
        ) : (
          <SchemesTable schemes={data.schemes} />
        )}
      </section>

      <Transactions />

      <p className="mt-3 text-xs leading-relaxed text-ink-muted">
        Units and cost come from your CAMS + KFintech CAS; values use the latest AMFI NAV, published
        each evening. XIRR is the annualised return on every purchase and redemption (the CAGR
        equivalent for SIPs). Purchases show up after the next daily statement.
      </p>
    </div>
  );
}
