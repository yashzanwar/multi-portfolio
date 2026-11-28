import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { SectionHeading } from "../components/common/primitives";
import { api, ApiError } from "../services/api";
import type { GmailStatusOut } from "../types/api";
import { formatRelativeTime } from "../utils/format";

const INPUT =
  "mt-1 w-full rounded-card border border-border bg-surface px-3 py-2 text-[13px] text-ink outline-none focus:border-teal";

function GmailSection() {
  const queryClient = useQueryClient();
  const { data: status } = useQuery({ queryKey: ["gmail"], queryFn: api.gmailStatus });
  const [editing, setEditing] = useState(false);
  const [address, setAddress] = useState("");
  const [password, setPassword] = useState("");
  const [result, setResult] = useState<GmailStatusOut | null>(null);
  const [error, setError] = useState<string | null>(null);

  const onDone = (data: GmailStatusOut) => {
    setResult(data);
    setError(null);
    setEditing(false);
    setPassword("");
    queryClient.invalidateQueries({ queryKey: ["gmail"] });
  };
  const onFail = (err: unknown) =>
    setError(err instanceof ApiError ? err.message : "Could not connect to Gmail.");

  const save = useMutation({
    mutationFn: () => api.saveGmail(address, password),
    onSuccess: onDone,
    onError: onFail,
  });
  const test = useMutation({ mutationFn: api.testGmail, onSuccess: onDone, onError: onFail });
  const remove = useMutation({
    mutationFn: api.deleteGmail,
    onSuccess: () => {
      setResult(null);
      queryClient.invalidateQueries({ queryKey: ["gmail"] });
    },
  });

  const showForm = editing || (status && !status.configured);

  return (
    <section className="surface-strong p-5">
      <SectionHeading>Gmail for OTPs</SectionHeading>
      <p className="mb-3 text-xs leading-relaxed text-ink-muted">
        Reads Angel One's login OTP from your inbox so its reports can be fetched automatically.
        Uses a Google App Password; the inbox is opened read-only.
      </p>

      {status?.configured && !editing && (
        <div className="flex items-center justify-between py-1">
          <span className="text-[13.5px] font-medium">{status.address}</span>
          <div className="flex items-center gap-3 text-xs font-medium">
            <button
              onClick={() => test.mutate()}
              disabled={test.isPending}
              className="text-teal hover:underline disabled:opacity-50"
            >
              {test.isPending ? "Testing…" : "Test"}
            </button>
            <button onClick={() => setEditing(true)} className="text-ink-secondary hover:text-ink">
              Change
            </button>
            <button onClick={() => remove.mutate()} className="text-negative hover:underline">
              Remove
            </button>
          </div>
        </div>
      )}

      {showForm && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setError(null);
            save.mutate();
          }}
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="text-xs font-medium text-ink-secondary">
              Gmail address
              <input
                type="email"
                autoComplete="username"
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                className={INPUT}
              />
            </label>
            <label className="text-xs font-medium text-ink-secondary">
              App Password (16 letters)
              <input
                type="password"
                autoComplete="new-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className={INPUT}
              />
            </label>
          </div>
          <div className="mt-3 flex items-center gap-2">
            <button
              type="submit"
              disabled={!address || password.replace(/\s/g, "").length < 16 || save.isPending}
              className="rounded-pill bg-teal px-4 py-2 text-[13px] font-semibold text-white disabled:opacity-50"
            >
              {save.isPending ? "Checking…" : "Save & test"}
            </button>
            {status?.configured && (
              <button
                type="button"
                onClick={() => setEditing(false)}
                className="px-3 py-2 text-[13px] font-medium text-ink-muted hover:text-ink"
              >
                Cancel
              </button>
            )}
          </div>
        </form>
      )}

      {error && <div className="mt-3 text-[13px] text-negative">{error}</div>}
      {result?.ok && (
        <div className="mt-3 text-xs text-ink-secondary">
          <div className="font-medium text-positive">Connected.</div>
          {result.angel_emails.length === 0 ? (
            <div className="mt-1 text-ink-muted">No Angel One emails in the last 30 days.</div>
          ) : (
            <ul className="mt-1 space-y-0.5 text-ink-muted">
              {result.angel_emails.map((m) => (
                <li key={m.received_at + m.subject}>
                  {m.sender} — {m.subject} · {formatRelativeTime(m.received_at)}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

export function Settings() {
  const { data: brokers } = useQuery({ queryKey: ["brokers"], queryFn: api.brokers });

  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <h1 className="display text-[26px] font-semibold tracking-tight">Settings</h1>

      <section className="surface-strong p-5">
        <SectionHeading>Pricing</SectionHeading>
        <div className="flex items-center justify-between py-2">
          <div>
            <div className="text-[13.5px] font-medium">Preferred exchange</div>
            <div className="text-xs text-ink-muted">
              Used when a security trades on both NSE and BSE.
            </div>
          </div>
          <span className="num rounded-pill border border-border bg-surface-subtle px-3 py-1 text-[13px]">NSE</span>
        </div>
        <div className="flex items-center justify-between py-2">
          <div>
            <div className="text-[13.5px] font-medium">Market data provider</div>
            <div className="text-xs text-ink-muted">Source for live prices.</div>
          </div>
          <span className="rounded-pill border border-border bg-surface-subtle px-3 py-1 text-[13px]">
            Angel One
          </span>
        </div>
      </section>

      <section className="surface-strong p-5">
        <SectionHeading>Brokers</SectionHeading>
        <div className="space-y-1.5">
          {(brokers ?? []).map((b) => (
            <div key={b.name} className="flex items-center justify-between py-1 text-[13px]">
              <span>{b.display_name}</span>
              <span className="text-xs text-ink-muted">
                {b.auth_kind === "automated_totp" ? "Automated daily login" : "Daily reconnect"}
              </span>
            </div>
          ))}
        </div>
      </section>

      <GmailSection />

      <section className="surface-strong p-5">
        <SectionHeading>Data</SectionHeading>
        <p className="text-[13px] leading-relaxed text-ink-secondary">
          Everything runs locally. Holdings, tokens (encrypted), and price history stay in the
          SQLite database on this machine; nothing is sent anywhere except your brokers' APIs.
        </p>
      </section>
    </div>
  );
}
