// INR formatting. Display-only — no financial arithmetic happens here.

const inrFull = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  maximumFractionDigits: 2,
  minimumFractionDigits: 2,
});

const inrCompact = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 2,
  minimumFractionDigits: 2,
});

export function parseMoney(value: string | null | undefined): number {
  if (value == null) return NaN;
  return Number(value);
}

export function formatINR(value: string | number | null | undefined): string {
  const n = typeof value === "string" ? Number(value) : value;
  if (n == null || Number.isNaN(n)) return "—";
  return inrFull.format(n);
}

// Indian lakh/crore abbreviation for large figures: ₹42.84L, ₹1.2Cr.
export function formatINRCompact(value: string | number | null | undefined): string {
  const n = typeof value === "string" ? Number(value) : value;
  if (n == null || Number.isNaN(n)) return "—";
  const abs = Math.abs(n);
  const sign = n < 0 ? "-" : "";
  if (abs >= 1e7) return `${sign}₹${inrCompact.format(abs / 1e7)}Cr`;
  if (abs >= 1e5) return `${sign}₹${inrCompact.format(abs / 1e5)}L`;
  return `${sign}₹${inrCompact.format(abs)}`;
}

export function formatSignedINR(value: string | number | null | undefined): string {
  const n = typeof value === "string" ? Number(value) : value;
  if (n == null || Number.isNaN(n)) return "—";
  const formatted = inrFull.format(Math.abs(n));
  return n >= 0 ? `+${formatted}` : `-${formatted}`;
}

export function formatPercent(value: string | number | null | undefined): string {
  const n = typeof value === "string" ? Number(value) : value;
  if (n == null || Number.isNaN(n)) return "—";
  const sign = n >= 0 ? "+" : "";
  return `${sign}${n.toFixed(2)}%`;
}

export function formatQty(value: string | number | null | undefined): string {
  const n = typeof value === "string" ? Number(value) : value;
  if (n == null || Number.isNaN(n)) return "—";
  return Number.isInteger(n) ? n.toLocaleString("en-IN") : n.toLocaleString("en-IN", { maximumFractionDigits: 4 });
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "Never";
  // Backend emits naive UTC; without a suffix the browser would parse as local.
  const normalized = /Z|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`;
  const then = new Date(normalized).getTime();
  if (Number.isNaN(then)) return "Never";
  const seconds = Math.max(0, Math.floor((Date.now() - then) / 1000));
  if (seconds < 10) return "just now";
  if (seconds < 60) return `${seconds} sec ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} hr ago`;
  const days = Math.floor(hours / 24);
  return `${days} day${days === 1 ? "" : "s"} ago`;
}

export function pnlTone(value: string | number | null | undefined): "positive" | "negative" | "neutral" {
  const n = typeof value === "string" ? Number(value) : value;
  if (n == null || Number.isNaN(n) || n === 0) return "neutral";
  return n > 0 ? "positive" : "negative";
}
