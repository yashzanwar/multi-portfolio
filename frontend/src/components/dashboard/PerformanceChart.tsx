import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { useState } from "react";
import {
  Area,
  AreaChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../../services/api";
import { formatINRCompact, formatSignedINR } from "../../utils/format";
import { Skeleton } from "../common/primitives";

const RANGES = ["1D", "1W", "1M", "3M", "6M", "1Y", "ALL"] as const;

export function PerformanceChart() {
  const [range, setRange] = useState<(typeof RANGES)[number]>("1M");
  const { data, isLoading } = useQuery({
    queryKey: ["performance", range],
    queryFn: () => api.performance(range),
  });

  const points =
    data?.points.map((p) => ({
      date: p.captured_on,
      value: Number(p.current_value),
      pnl: Number(p.pnl),
    })) ?? [];

  const positive = points.length > 1 && points[points.length - 1]!.pnl >= 0;
  const stroke = positive ? "#16805D" : "#C94B50";

  return (
    <section className="surface-strong p-4 md:p-5">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="display text-[18px] font-semibold tracking-tight">Performance</h2>
        <div className="rounded-pill border border-border/70 bg-surface-subtle p-0.5">
          <div className="flex gap-0.5">
          {RANGES.map((r) => (
            <button
              key={r}
              onClick={() => setRange(r)}
              className={clsx(
                "rounded-pill px-2 py-1 text-xs font-medium transition-colors",
                range === r
                  ? "bg-teal text-white"
                  : "text-ink-muted hover:bg-surface hover:text-ink",
              )}
            >
              {r}
            </button>
          ))}
          </div>
        </div>
      </div>

      {isLoading ? (
        <Skeleton className="h-48 w-full" />
      ) : points.length < 2 ? (
        <div className="flex h-48 items-center justify-center text-[13px] text-ink-muted">
          Building history — the chart fills in as daily snapshots accumulate.
        </div>
      ) : (
        <div className="h-48">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={points} margin={{ top: 4, right: 0, bottom: 0, left: 0 }}>
              <XAxis
                dataKey="date"
                tick={{ fontSize: 11, fill: "#9A9D9F" }}
                tickLine={false}
                axisLine={false}
                minTickGap={48}
              />
              <YAxis
                domain={["auto", "auto"]}
                tick={{ fontSize: 11, fill: "#9A9D9F" }}
                tickLine={false}
                axisLine={false}
                tickFormatter={(v: number) => formatINRCompact(v)}
                width={64}
              />
              <Tooltip
                formatter={(value) => [formatINRCompact(value as number), "Value"]}
                labelFormatter={(label) => `As of ${label}`}
                contentStyle={{
                  fontSize: 12,
                  border: "1px solid #E5E3DF",
                  borderRadius: 6,
                  boxShadow: "none",
                }}
              />
              {/* Restrained: flat stroke, faint same-tone fill, no gradient glow. */}
              <Area
                type="monotone"
                dataKey="value"
                stroke={stroke}
                strokeWidth={1.5}
                fill={stroke}
                fillOpacity={0.06}
                dot={false}
                isAnimationActive={false}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      )}
      {points.length >= 2 && (
        <div className="mt-2 text-right text-xs text-ink-secondary">
          Change over period:{" "}
          <span className={positive ? "text-positive" : "text-negative"}>
            {formatSignedINR(points[points.length - 1]!.pnl - points[0]!.pnl)}
          </span>
        </div>
      )}
    </section>
  );
}
