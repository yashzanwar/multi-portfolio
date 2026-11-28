import clsx from "clsx";
import {
  Bot,
  Building2,
  LayoutDashboard,
  PiggyBank,
  Receipt,
  Settings as SettingsIcon,
  TrendingUp,
  Wallet,
} from "lucide-react";
import type { ReactNode } from "react";
import { NavLink } from "react-router-dom";

const NAV = [
  { to: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { to: "/holdings", label: "Holdings", icon: Wallet },
  { to: "/mutual-funds", label: "Mutual Funds", icon: PiggyBank },
  { to: "/positions", label: "Positions", icon: TrendingUp },
  { to: "/realised", label: "Realised P&L", icon: Receipt },
  { to: "/algo", label: "Algo", icon: Bot },
  { to: "/accounts", label: "Accounts", icon: Building2 },
  { to: "/settings", label: "Settings", icon: SettingsIcon },
];

export function AppShell({
  children,
  liveConnected,
}: {
  children: ReactNode;
  liveConnected: boolean;
}) {
  return (
    <div className="min-h-screen">
      <header className="mx-auto flex w-full max-w-[1400px] items-center justify-between px-4 pb-3 pt-4 md:hidden">
        <div>
          <div className="display text-lg font-semibold leading-none">Portfolio</div>
          <div className="mt-1 flex items-center gap-1.5 text-xs text-ink-muted">
            <span
              className={clsx(
                "inline-block h-1.5 w-1.5 rounded-full",
                liveConnected ? "bg-positive" : "bg-ink-muted",
              )}
            />
            {liveConnected ? "Live prices" : "Prices offline"}
          </div>
        </div>
        <nav className="flex gap-1 overflow-x-auto rounded-pill border border-border/70 bg-surface px-1 py-1 shadow-soft">
          {NAV.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              className={({ isActive }) =>
                clsx(
                  "flex items-center gap-1.5 rounded-pill px-2.5 py-1.5 text-[12px] font-medium transition-colors",
                  isActive
                    ? "bg-teal text-white"
                    : "text-ink-secondary hover:bg-surface-subtle hover:text-ink",
                )
              }
            >
              <Icon size={13} strokeWidth={1.9} />
              {label}
            </NavLink>
          ))}
        </nav>
      </header>

      <div className="mx-auto flex w-full max-w-[1400px] gap-4 px-3 pb-4 md:px-5 md:pb-6">
        <aside className="surface-strong sticky top-4 hidden h-[calc(100vh-2rem)] w-64 shrink-0 p-4 md:block">
          <div className="mb-8 border-b border-border/80 pb-4">
            <div className="display text-[24px] font-semibold leading-none">Portfolio</div>
            <div className="mt-2 flex items-center gap-2 text-xs text-ink-muted">
              <span
                className={clsx(
                  "inline-block h-2 w-2 rounded-full",
                  liveConnected ? "bg-positive" : "bg-ink-muted",
                )}
              />
              {liveConnected ? "Live prices connected" : "Prices offline"}
            </div>
          </div>
          <nav className="space-y-1.5">
            {NAV.map(({ to, label, icon: Icon }) => (
              <NavLink
                key={to}
                to={to}
                className={({ isActive }) =>
                  clsx(
                    "flex items-center gap-2.5 rounded-card px-3 py-2.5 text-[14px] font-medium transition-colors",
                    isActive
                      ? "bg-teal text-white shadow-soft"
                      : "text-ink-secondary hover:bg-surface-subtle hover:text-ink",
                  )
                }
              >
                <Icon size={16} strokeWidth={1.9} />
                {label}
              </NavLink>
            ))}
          </nav>
        </aside>

        <main className="min-w-0 flex-1 pb-6 pt-1 md:pt-4">
          <div className="fade-up">{children}</div>
        </main>
      </div>
    </div>
  );
}
