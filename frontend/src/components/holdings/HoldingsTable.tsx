import {
  createColumnHelper,
  flexRender,
  getCoreRowModel,
  getSortedRowModel,
  useReactTable,
  type SortingState,
} from "@tanstack/react-table";
import clsx from "clsx";
import { ArrowDown, ArrowUp } from "lucide-react";
import { useMemo, useState } from "react";
import type { HoldingOut } from "../../types/api";
import { formatINR, formatQty, formatSignedINR, pnlTone } from "../../utils/format";

const col = createColumnHelper<HoldingOut>();

function Num({ children, tone }: { children: React.ReactNode; tone?: "positive" | "negative" | "neutral" }) {
  return (
    <span
      className={clsx(
        "num block text-right",
        tone === "positive" && "text-positive",
        tone === "negative" && "text-negative",
      )}
    >
      {children}
    </span>
  );
}

function columns(masked: boolean) {
  const value = (formatted: string) => (masked ? "••••••" : formatted);
  return [
  col.accessor((h) => h.symbol, {
    id: "symbol",
    header: "Security",
    cell: (c) => (
      <div>
        <div className="font-medium text-ink">{c.row.original.symbol}</div>
        <div className="max-w-52 truncate text-xs text-ink-muted">
          {c.row.original.company_name ?? c.row.original.isin ?? ""}
        </div>
      </div>
    ),
  }),
  col.accessor((h) => Number(h.quantity), {
    id: "quantity",
    header: () => <span className="block text-right">Qty</span>,
    cell: (c) => <Num>{value(formatQty(c.row.original.quantity))}</Num>,
  }),
  col.accessor((h) => Number(h.average_cost), {
    id: "average_cost",
    header: () => <span className="block text-right">Avg. cost</span>,
    cell: (c) => <Num>{value(formatINR(c.row.original.average_cost))}</Num>,
  }),
  col.accessor((h) => Number(h.ltp ?? NaN), {
    id: "ltp",
    header: () => <span className="block text-right">LTP</span>,
    cell: (c) => (
      <Num tone={c.row.original.stale ? "neutral" : undefined}>
        {c.row.original.stale && !masked ? (
          <span title="Price may be stale">{formatINR(c.row.original.ltp)} ⚠</span>
        ) : (
          value(formatINR(c.row.original.ltp))
        )}
      </Num>
    ),
  }),
  col.accessor((h) => Number(h.invested_value), {
    id: "invested_value",
    header: () => <span className="block text-right">Invested</span>,
    cell: (c) => <Num>{value(formatINR(c.row.original.invested_value))}</Num>,
  }),
  col.accessor((h) => Number(h.current_value ?? NaN), {
    id: "current_value",
    header: () => <span className="block text-right">Current value</span>,
    cell: (c) => <Num>{value(formatINR(c.row.original.current_value))}</Num>,
  }),
  col.accessor((h) => Number(h.day_pnl ?? NaN), {
    id: "day_pnl",
    header: () => <span className="block text-right">Day P&L</span>,
    cell: (c) => (
      <Num tone={masked ? "neutral" : pnlTone(c.row.original.day_pnl)}>
        {value(formatSignedINR(c.row.original.day_pnl))}
      </Num>
    ),
  }),
  col.accessor((h) => Number(h.pnl ?? NaN), {
    id: "pnl",
    header: () => <span className="block text-right">Overall P&L</span>,
    cell: (c) => (
      <Num tone={masked ? "neutral" : pnlTone(c.row.original.pnl)}>
        {value(formatSignedINR(c.row.original.pnl))}
      </Num>
    ),
  }),
  ];
}

export function HoldingsTable({
  holdings,
  onSelect,
  masked,
}: {
  holdings: HoldingOut[];
  onSelect: (symbol: string) => void;
  masked: boolean;
}) {
  const [sorting, setSorting] = useState<SortingState>([{ id: "current_value", desc: true }]);
  const data = useMemo(() => holdings, [holdings]);
  const tableColumns = useMemo(() => columns(masked), [masked]);

  const table = useReactTable({
    data,
    columns: tableColumns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[880px] border-collapse text-[13px]">
      <thead>
        {table.getHeaderGroups().map((hg) => (
          <tr key={hg.id} className="border-b border-border bg-surface-subtle/70">
            {hg.headers.map((header) => (
              <th
                key={header.id}
                onClick={header.column.getToggleSortingHandler()}
                className="cursor-pointer select-none px-3 py-3 text-left text-[11px] font-semibold uppercase tracking-[0.1em] text-ink-muted hover:text-ink"
              >
                <span className="inline-flex items-center gap-1">
                  {flexRender(header.column.columnDef.header, header.getContext())}
                  {header.column.getIsSorted() === "asc" && <ArrowUp size={11} />}
                  {header.column.getIsSorted() === "desc" && <ArrowDown size={11} />}
                </span>
              </th>
            ))}
          </tr>
        ))}
      </thead>
      <tbody>
        {table.getRowModel().rows.map((row) => (
          <tr
            key={row.id}
            onClick={() => onSelect(row.original.symbol)}
            className="cursor-pointer border-b border-border/35 transition-colors last:border-0 hover:bg-surface-subtle"
          >
            {row.getVisibleCells().map((cell) => (
              <td key={cell.id} className="px-3 py-3.5">
                {flexRender(cell.column.columnDef.cell, cell.getContext())}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
      </table>
    </div>
  );
}
