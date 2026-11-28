import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import type { AlgoWsMessage } from "../types/algo";
import type { DashboardOut, HoldingOut, WsMessage } from "../types/api";

function wsEndpoint(): string {
  // Optional override, e.g. VITE_WS_URL=ws://127.0.0.1:8000/ws/portfolio
  const explicit = import.meta.env.VITE_WS_URL as string | undefined;
  if (explicit) return explicit;

  const url = new URL(window.location.href);
  const protocol = url.protocol === "https:" ? "wss:" : "ws:";

  // In local Vite dev, connect directly to backend to avoid ws proxy churn.
  if (url.port === "5173" || url.port === "4173") {
    return `${protocol}//${url.hostname}:8000/ws/portfolio`;
  }

  return `${protocol}//${url.host}/ws/portfolio`;
}

// Merges WS deltas into the TanStack Query cache so REST and WS share one
// state tree; no full refetch when only a price changes.
export function usePortfolioSocket() {
  const queryClient = useQueryClient();
  const [connected, setConnected] = useState(false);
  const backoffRef = useRef(1000);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let cancelled = false;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let positionsRefreshTimer: ReturnType<typeof setTimeout> | undefined;

    const refreshPositions = () => {
      if (positionsRefreshTimer) clearTimeout(positionsRefreshTimer);
      positionsRefreshTimer = setTimeout(() => {
        void queryClient.invalidateQueries({ queryKey: ["positions"] });
      }, 250);
    };

    const connect = () => {
      if (cancelled) return;
      ws = new WebSocket(wsEndpoint());

      ws.onopen = () => {
        backoffRef.current = 1000;
      };

      ws.onmessage = (event) => {
        let parsed: WsMessage | AlgoWsMessage;
        try {
          parsed = JSON.parse(event.data as string) as WsMessage | AlgoWsMessage;
        } catch {
          return;
        }
        if (parsed.type === "algo_scanner") {
          const { type: _type, ...payload } = parsed;
          queryClient.setQueryData(["algo", "scanner"], payload);
          return;
        }
        if (parsed.type === "algo_status") {
          const { type: _type, ...payload } = parsed;
          queryClient.setQueryData(["algo", "status"], payload);
          return;
        }
        if (parsed.type === "algo_event") {
          void queryClient.invalidateQueries({ queryKey: ["algo", "events"] });
          void queryClient.invalidateQueries({ queryKey: ["algo", "trades"] });
          void queryClient.invalidateQueries({ queryKey: ["algo", "what-ifs"] });
          return;
        }
        const message: WsMessage = parsed;
        if (message.type === "market_data_status") {
          setConnected(message.connected);
          return;
        }
        if (message.type === "position_price_update") {
          refreshPositions();
          return;
        }
        if (message.type === "snapshot") {
          setConnected(message.live_prices_connected);
        }
        queryClient.setQueryData<DashboardOut>(["dashboard"], (old) => {
          if (!old) return old;
          const s = message.summary;
          if (!("current_value" in s)) return old;
          const updated = {
            ...old,
            summary: {
              ...old.summary,
              current_value: s.current_value,
              invested_value: s.invested_value,
              unrealized_pnl: s.unrealized_pnl,
              pnl_percent: s.pnl_percent,
              day_pnl: s.day_pnl,
              day_pnl_percent: s.day_pnl_percent,
              updated_at: s.updated_at,
            },
          };
          if (message.type !== "price_update") return updated;
          return {
            ...updated,
            top_holdings: updated.top_holdings.map((holding) =>
              holding.symbol === message.security
                ? {
                    ...holding,
                    ltp: message.ltp,
                    current_value: message.current_value,
                    pnl: message.unrealized_pnl,
                    pnl_percent: message.pnl_percent,
                    day_pnl: message.day_pnl,
                    stale: false,
                  }
                : holding,
            ),
          };
        });
        if (message.type === "price_update") {
          refreshPositions();
          queryClient.setQueriesData<HoldingOut[]>({ queryKey: ["holdings"] }, (old) =>
            old?.map((holding) =>
              holding.symbol === message.security
                ? {
                    ...holding,
                    ltp: message.ltp,
                    current_value: message.current_value,
                    pnl: message.unrealized_pnl,
                    pnl_percent: message.pnl_percent,
                    day_pnl: message.day_pnl,
                    stale: false,
                  }
                : holding,
            ),
          );
        }
      };

      ws.onclose = () => {
        setConnected(false);
        if (cancelled) return;
        const delay = Math.min(backoffRef.current, 30_000);
        backoffRef.current = delay * 2;
        retryTimer = setTimeout(connect, delay + Math.random() * 500);
      };
    };

    connect();
    return () => {
      cancelled = true;
      if (retryTimer) clearTimeout(retryTimer);
      if (positionsRefreshTimer) clearTimeout(positionsRefreshTimer);
      ws?.close();
    };
  }, [queryClient]);

  return { connected };
}
