import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, MoreHorizontal } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { EmptyState, StatusPill } from "../components/common/primitives";
import { api, ApiError } from "../services/api";
import type { AccountOut } from "../types/api";
import { formatRelativeTime } from "../utils/format";

const BROKER_LABEL: Record<string, string> = {
  kite: "Zerodha",
  angel_one: "Angel One",
  upstox: "Upstox",
  groww: "Groww",
};

const INPUT =
  "mt-1 w-full rounded-card border border-border bg-surface px-3 py-2 text-[13px] text-ink outline-none focus:border-teal";
const LABEL = "text-xs font-medium text-ink-secondary";

function errorText(err: unknown, fallback: string) {
  return err instanceof ApiError ? err.message : fallback;
}

function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

type Panel = "credentials" | "autologin" | null;

function Menu({ children }: { children: (close: () => void) => ReactNode }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onClick = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, [open]);
  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setOpen(!open)}
        className="rounded-card p-1.5 text-ink-muted hover:bg-border/50 hover:text-ink"
        title="More"
      >
        <MoreHorizontal size={15} />
      </button>
      {open && (
        <div className="absolute right-0 z-10 mt-1 w-48 overflow-hidden rounded-card border border-border bg-surface py-1 shadow-lg">
          {children(() => setOpen(false))}
        </div>
      )}
    </div>
  );
}

function MenuItem({
  onClick,
  danger,
  children,
}: {
  onClick: () => void;
  danger?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      onClick={onClick}
      className={`block w-full px-3 py-1.5 text-left text-[13px] hover:bg-surface-subtle ${
        danger ? "text-negative" : "text-ink"
      }`}
    >
      {children}
    </button>
  );
}

function AccountRow({ account }: { account: AccountOut }) {
  const queryClient = useQueryClient();
  const needsReconnect =
    account.enabled && (account.status === "needs_reconnect" || account.status === "error");
  const [editing, setEditing] = useState(false);
  const [nickname, setNickname] = useState(account.nickname);
  const [otp, setOtp] = useState("");
  const [askOtp, setAskOtp] = useState(false);
  const [panel, setPanel] = useState<Panel>(null);
  const [note, setNote] = useState<{ text: string; error?: boolean } | null>(null);

  const done = () => queryClient.invalidateQueries();
  const fail = (err: unknown) => setNote({ text: errorText(err, "Something went wrong."), error: true });

  const sync = useMutation({ mutationFn: () => api.syncAccount(account.id), onSettled: done });
  const reconnect = useMutation({
    mutationFn: (totpCode?: string) => api.reconnectAccount(account.id, totpCode),
    onSuccess: (data) => {
      setNote(null);
      setOtp("");
      setAskOtp(false);
      if (data.login_url) window.open(data.login_url, "_blank", "width=520,height=720");
      done();
    },
    onError: fail,
  });
  const rename = useMutation({
    mutationFn: (name: string) => api.patchAccount(account.id, { nickname: name }),
    onSuccess: () => {
      setEditing(false);
      queryClient.invalidateQueries({ queryKey: ["accounts"] });
    },
  });
  const toggle = useMutation({
    mutationFn: (enabled: boolean) => api.patchAccount(account.id, { enabled }),
    onSuccess: done,
    onError: fail,
  });
  const remove = useMutation({
    mutationFn: () => api.deleteAccount(account.id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["accounts"] }),
  });

  const onReconnect = () => {
    setNote(null);
    if (account.broker === "angel_one") setAskOtp(true);
    else reconnect.mutate(undefined);
  };
  const busy = reconnect.isPending;
  const supportsAutoLogin = account.broker === "kite" || account.broker === "upstox";

  return (
    <div className={`border-b border-border/40 last:border-0 ${account.enabled ? "" : "opacity-60"}`}>
      <div className="flex items-center gap-4 px-4 py-3.5">
        <div className="min-w-0 flex-1">
          {editing ? (
            <input
              autoFocus
              value={nickname}
              onChange={(e) => setNickname(e.target.value)}
              onBlur={() => rename.mutate(nickname)}
              onKeyDown={(e) => e.key === "Enter" && rename.mutate(nickname)}
              className="w-48 rounded border border-teal bg-surface px-1.5 py-0.5 text-[13.5px] outline-none"
            />
          ) : (
            <div className="display text-[14px] font-semibold">
              {BROKER_LABEL[account.broker] ?? account.broker} · {account.nickname}
            </div>
          )}
          <div className="text-xs text-ink-muted">
            {account.masked_account_id}
            {account.last_sync_at && <> · Synced {formatRelativeTime(account.last_sync_at)}</>}
            {!account.enabled && account.broker === "angel_one" && (
              <> · Excluded, still used for live prices</>
            )}
          </div>
        </div>

        {needsReconnect && askOtp ? (
          <form
            className="flex items-center gap-1"
            onSubmit={(e) => {
              e.preventDefault();
              reconnect.mutate(otp || undefined);
            }}
          >
            <input
              autoFocus
              aria-label="Current Angel One OTP"
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              placeholder="OTP (optional)"
              value={otp}
              onChange={(e) => setOtp(e.target.value.replace(/\D/g, ""))}
              className="w-28 rounded-card border border-border bg-surface px-2 py-1 text-xs outline-none focus:border-teal"
            />
            <button
              type="submit"
              disabled={(otp.length > 0 && otp.length !== 6) || busy}
              className="rounded-pill bg-teal px-3 py-1 text-xs font-semibold text-white disabled:opacity-50"
            >
              Go
            </button>
          </form>
        ) : needsReconnect ? (
          <button
            onClick={onReconnect}
            disabled={busy}
            className="rounded-pill bg-teal px-3 py-1 text-xs font-semibold text-white disabled:opacity-50"
          >
            {busy ? "Connecting…" : "Reconnect"}
          </button>
        ) : (
          <StatusPill status={account.status} />
        )}

        <label
          className="flex items-center gap-1.5 text-xs text-ink-muted"
          title="Disabled accounts are left out of holdings, positions and realised P&L"
        >
          <input
            type="checkbox"
            checked={account.enabled}
            disabled={toggle.isPending}
            onChange={(e) => toggle.mutate(e.target.checked)}
          />
          Include
        </label>

        <Menu>
          {(close) => (
            <>
              {account.enabled && (
                <MenuItem onClick={() => { close(); sync.mutate(); }}>Sync now</MenuItem>
              )}
              <MenuItem onClick={() => { close(); setEditing(true); }}>Rename</MenuItem>
              {supportsAutoLogin && (
                <MenuItem onClick={() => { close(); setPanel("autologin"); }}>
                  Daily auto-login…
                </MenuItem>
              )}
              <MenuItem onClick={() => { close(); setPanel("credentials"); }}>
                Update API keys…
              </MenuItem>
              <MenuItem
                danger
                onClick={() => {
                  close();
                  if (window.confirm(`Remove ${account.nickname}?`)) remove.mutate();
                }}
              >
                Remove
              </MenuItem>
            </>
          )}
        </Menu>
      </div>

      {note && (
        <div className={`px-4 pb-3 text-xs ${note.error ? "text-negative" : "text-ink-muted"}`}>
          {note.text}
        </div>
      )}
      {panel === "credentials" && (
        <div className="px-4 pb-4">
          <ConnectForm
            broker={account.broker}
            account={account}
            onDone={() => setPanel(null)}
          />
        </div>
      )}
      {panel === "autologin" && (
        <div className="px-4 pb-4">
          <AutoLoginForm account={account} onDone={() => setPanel(null)} />
        </div>
      )}
    </div>
  );
}

type BrowserLogin = { userId: string; password: string; totpSecret: string; qr: File | null };

const LOGIN_LABELS: Record<string, { user: string; password: string; hint: string }> = {
  kite: {
    user: "Zerodha user ID",
    password: "Password",
    hint: "Logs in to Zerodha automatically every weekday morning.",
  },
  upstox: {
    user: "Mobile number",
    password: "6-digit PIN",
    hint: "Logs in to Upstox automatically every weekday morning. TOTP must be your Upstox 2FA method (Upstox app → Profile → Security), not SMS OTP.",
  },
};

function loginLabels(broker: string) {
  return LOGIN_LABELS[broker] ?? LOGIN_LABELS.kite!;
}

function BrowserLoginFields({
  broker,
  value,
  onChange,
}: {
  broker: string;
  value: BrowserLogin;
  onChange: (v: BrowserLogin) => void;
}) {
  const labels = loginLabels(broker);
  const isUpstox = broker === "upstox";
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <label className={LABEL}>
        {labels.user}
        <input
          autoComplete="username"
          inputMode={isUpstox ? "numeric" : undefined}
          value={value.userId}
          onChange={(e) =>
            onChange({ ...value, userId: isUpstox ? e.target.value.replace(/\D/g, "") : e.target.value })
          }
          className={INPUT}
        />
      </label>
      <label className={LABEL}>
        {labels.password}
        <input
          type="password"
          autoComplete="current-password"
          inputMode={isUpstox ? "numeric" : undefined}
          maxLength={isUpstox ? 6 : undefined}
          value={value.password}
          onChange={(e) => onChange({ ...value, password: e.target.value })}
          className={INPUT}
        />
      </label>
      <label className={LABEL}>
        2FA QR image
        <input
          type="file"
          accept="image/*"
          onChange={(e) => onChange({ ...value, qr: e.target.files?.[0] ?? null })}
          className="mt-1 block w-full text-xs text-ink-muted file:mr-2 file:rounded-pill file:border file:border-border file:bg-surface file:px-3 file:py-1 file:text-xs"
        />
      </label>
      <label className={LABEL}>
        or TOTP setup key
        <input
          type="password"
          autoComplete="off"
          value={value.totpSecret}
          onChange={(e) => onChange({ ...value, totpSecret: e.target.value })}
          className={INPUT}
        />
      </label>
    </div>
  );
}

const emptyLogin: BrowserLogin = { userId: "", password: "", totpSecret: "", qr: null };
const loginReady = (v: BrowserLogin) => !!v.userId && !!v.password && (!!v.qr || !!v.totpSecret);

async function loginPayload(v: BrowserLogin) {
  return {
    userId: v.userId,
    password: v.password,
    totpSecret: v.qr ? undefined : v.totpSecret,
    totpQrImage: v.qr ? await readFileAsDataUrl(v.qr) : undefined,
  };
}

function FormActions({
  label,
  disabled,
  pending,
  onCancel,
}: {
  label: string;
  disabled: boolean;
  pending: boolean;
  onCancel: () => void;
}) {
  return (
    <div className="mt-4 flex items-center gap-2">
      <button
        type="submit"
        disabled={disabled || pending}
        className="rounded-pill bg-teal px-4 py-2 text-[13px] font-semibold text-white disabled:opacity-50"
      >
        {pending ? "Working…" : label}
      </button>
      <button
        type="button"
        onClick={onCancel}
        className="px-3 py-2 text-[13px] font-medium text-ink-muted hover:text-ink"
      >
        Cancel
      </button>
    </div>
  );
}

function ErrorLine({ error }: { error: string | null }) {
  if (!error) return null;
  return (
    <div className="mt-3 flex items-center gap-2 text-[13px] text-negative">
      <AlertCircle size={13} /> {error}
    </div>
  );
}

function AutoLoginForm({ account, onDone }: { account: AccountOut; onDone: () => void }) {
  const queryClient = useQueryClient();
  const [login, setLogin] = useState(emptyLogin);
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: async () => api.saveAutoLogin(account.id, await loginPayload(login)),
    onSuccess: () => {
      queryClient.invalidateQueries();
      onDone();
    },
    onError: (err) => setError(errorText(err, "Login failed.")),
  });
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        setError(null);
        save.mutate();
      }}
    >
      <p className="mb-3 text-xs text-ink-muted">
        {loginLabels(account.broker).hint} Saved encrypted on this
        machine.
      </p>
      <BrowserLoginFields broker={account.broker} value={login} onChange={setLogin} />
      <FormActions
        label="Save & test"
        disabled={!loginReady(login)}
        pending={save.isPending}
        onCancel={onDone}
      />
      <ErrorLine error={error} />
    </form>
  );
}

function ConnectForm({
  broker,
  account,
  onDone,
}: {
  broker: string;
  account?: AccountOut;
  onDone: () => void;
}) {
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [apiKey, setApiKey] = useState("");
  const [apiSecret, setApiSecret] = useState("");
  const [clientCode, setClientCode] = useState("");
  const [pin, setPin] = useState("");
  const [totpSecret, setTotpSecret] = useState("");
  const supportsAutoLogin = broker === "kite" || broker === "upstox";
  const [autoLogin, setAutoLogin] = useState(supportsAutoLogin && !account);
  const [browserLogin, setBrowserLogin] = useState(emptyLogin);
  const popupRef = useRef<Window | null>(null);
  const isAngel = broker === "angel_one";
  const isGroww = broker === "groww";
  const usesTotpSecret = isAngel || isGroww;
  const useBrowserLogin = supportsAutoLogin && autoLogin;

  useEffect(() => {
    const handleConnected = (event: MessageEvent<unknown>) => {
      if (event.source !== popupRef.current || typeof event.data !== "object" || !event.data) {
        return;
      }
      const message = event.data as { type?: unknown; accountId?: unknown };
      if (message.type !== "account-connected" || typeof message.accountId !== "string") return;
      popupRef.current?.close();
      popupRef.current = null;
      void api
        .syncAccount(message.accountId)
        .catch((err: unknown) => setError(errorText(err, "Connected, but the first sync failed.")))
        .finally(() => {
          queryClient.invalidateQueries();
          onDone();
        });
    };
    window.addEventListener("message", handleConnected);
    return () => window.removeEventListener("message", handleConnected);
  }, [queryClient, onDone]);

  const connect = useMutation({
    mutationFn: async () =>
      api.connectAccount(
        broker,
        {
          apiKey,
          apiSecret: usesTotpSecret ? undefined : apiSecret,
          clientCode: isAngel ? clientCode : undefined,
          pin: isAngel ? pin : undefined,
          totpSecret: usesTotpSecret ? totpSecret : undefined,
          ...(useBrowserLogin ? await loginPayload(browserLogin) : {}),
        },
        account?.id,
      ),
    onSuccess: (data) => {
      setError(null);
      if (data.login_url) {
        popupRef.current = window.open(data.login_url, "_blank", "width=520,height=720");
        if (!popupRef.current) setError("Allow pop-ups to continue with broker sign-in.");
        queryClient.invalidateQueries({ queryKey: ["accounts"] });
        return;
      }
      queryClient.invalidateQueries();
      onDone();
    },
    onError: (err) => setError(errorText(err, "Connection failed.")),
  });

  const ready =
    !!apiKey &&
    (isAngel
      ? !!clientCode && !!pin && !!totpSecret
      : isGroww
        ? !!totpSecret
        : !!apiSecret) &&
    (!useBrowserLogin || loginReady(browserLogin));

  const redirectHint =
    broker === "kite"
      ? "Kite Connect app redirect URL: http://127.0.0.1:8000/api/accounts/callback/kite"
      : broker === "upstox"
        ? "Upstox redirect URI: http://127.0.0.1:8000/api/accounts/callback/upstox"
        : null;

  return (
    <form
      className="max-w-xl"
      onSubmit={(e) => {
        e.preventDefault();
        setError(null);
        connect.mutate();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <label className={LABEL}>
          {broker === "upstox"
            ? "API key / Client ID"
            : isGroww
              ? "TOTP token (API key)"
              : "API key"}
          <input
            autoComplete="off"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            className={INPUT}
          />
        </label>
        {isGroww && (
          <label className={LABEL}>
            TOTP secret
            <input
              type="password"
              autoComplete="new-password"
              value={totpSecret}
              onChange={(e) => setTotpSecret(e.target.value)}
              className={INPUT}
            />
          </label>
        )}
        {!usesTotpSecret && (
          <label className={LABEL}>
            API secret
            <input
              type="password"
              autoComplete="new-password"
              value={apiSecret}
              onChange={(e) => setApiSecret(e.target.value)}
              className={INPUT}
            />
          </label>
        )}
        {isAngel && (
          <>
            <label className={LABEL}>
              Client code
              <input
                autoComplete="username"
                value={clientCode}
                onChange={(e) => setClientCode(e.target.value)}
                className={INPUT}
              />
            </label>
            <label className={LABEL}>
              PIN
              <input
                type="password"
                inputMode="numeric"
                autoComplete="current-password"
                value={pin}
                onChange={(e) => setPin(e.target.value)}
                className={INPUT}
              />
            </label>
            <label className={LABEL}>
              TOTP setup key
              <input
                type="password"
                autoComplete="new-password"
                value={totpSecret}
                onChange={(e) => setTotpSecret(e.target.value)}
                className={INPUT}
              />
            </label>
          </>
        )}
      </div>

      {supportsAutoLogin && (
        <label className="mt-4 flex items-center gap-2 text-[13px] text-ink">
          <input
            type="checkbox"
            checked={autoLogin}
            onChange={(e) => setAutoLogin(e.target.checked)}
          />
          Log in automatically every day
        </label>
      )}
      {useBrowserLogin && (
        <div className="mt-3">
          <BrowserLoginFields broker={broker} value={browserLogin} onChange={setBrowserLogin} />
        </div>
      )}

      {isGroww && (
        <p className="mt-3 text-xs text-ink-muted">
          On groww.in/trade-api/api-keys choose Generate API key → Generate TOTP token, then paste
          the token and its secret. Groww logs in automatically every day. Saved encrypted on this
          machine.
        </p>
      )}
      {redirectHint && (
        <p className="mt-3 font-mono text-[11px] text-ink-muted">{redirectHint}</p>
      )}
      <FormActions
        label={account ? "Save" : "Connect"}
        disabled={!ready}
        pending={connect.isPending}
        onCancel={onDone}
      />
      <ErrorLine error={error} />
    </form>
  );
}

function AddAccount() {
  const { data: brokers } = useQuery({ queryKey: ["brokers"], queryFn: api.brokers });
  const [broker, setBroker] = useState<string | null>(null);

  if (!broker) {
    return (
      <div className="flex items-center gap-2">
        <select
          value=""
          onChange={(e) => setBroker(e.target.value || null)}
          className="rounded-pill border border-border bg-surface px-4 py-2 text-[13px] font-medium text-ink outline-none hover:border-teal"
        >
          <option value="">+ Add account</option>
          {(brokers ?? []).map((b) => (
            <option key={b.name} value={b.name}>
              {b.display_name}
            </option>
          ))}
        </select>
      </div>
    );
  }
  return (
    <div>
      <h3 className="display mb-3 text-[14px] font-semibold text-ink">
        Add {BROKER_LABEL[broker] ?? broker}
      </h3>
      <ConnectForm broker={broker} onDone={() => setBroker(null)} />
    </div>
  );
}

export function Accounts() {
  const { data, isLoading } = useQuery({ queryKey: ["accounts"], queryFn: api.accounts });

  return (
    <div className="mx-auto max-w-3xl">
      <h1 className="display mb-5 text-[26px] font-semibold tracking-tight">Accounts</h1>

      <section className="surface-strong mb-4">
        {isLoading ? (
          <div className="p-5 text-[13px] text-ink-muted">Loading…</div>
        ) : !data || data.length === 0 ? (
          <EmptyState
            title="No accounts connected."
            body="Add a brokerage account to start consolidating your portfolio."
          />
        ) : (
          data.map((a) => <AccountRow key={a.id} account={a} />)
        )}
      </section>

      <section className="surface-strong p-5">
        <AddAccount />
      </section>
    </div>
  );
}
