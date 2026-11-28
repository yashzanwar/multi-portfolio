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
import type { PositionOut } from "../../types/api";
import { formatINR, formatQty, formatSignedINR, pnlTone } from "../../utils/format";

const MASKED_VALUE = "••••••";
const column = createColumnHelper<PositionOut>();

function NumericValue({
  value,
  masked,
  signed = false,
}: {
  value: string | null;
  masked: boolean;
  signed?: boolean;
}) {
  const tone = masked || !signed ? "neutral" : pnlTone(value);
  return (
    <span
      className={clsx(
        "num block text-right font-medium",
        tone === "positive" && "text-positive",
        tone === "negative" && "text-negative",
        tone === "neutral" && "text-ink-secondary",
      )}
    >
      {masked ? MASKED_VALUE : signed ? formatSignedINR(value) : formatINR(value)}
    </span>
  );
}

function positionLabel(position: PositionOut): string {
  if (position.position_type === "DELIVERY") return "Delivery";
  if (position.position_type === "INTRADAY") return "Intraday";
  return position.instrument_type === "OPTIONS" ? "Option" : "Future";
}

function accountLabel(position: PositionOut): { primary: string; secondary: string } {
  if (position.accounts.length === 1) {
    const account = position.accounts[0]!;
    return { primary: account.account_name, secondary: brokerLabel(account.broker) };
  }
  const brokers = [...new Set(position.accounts.map((account) => brokerLabel(account.broker)))];
  return {
    primary: `${position.accounts.length} accounts`,
    secondary: brokers.join(" · "),
  };
}

function brokerLabel(broker: string): string {
  return { kite: "Zerodha", angel_one: "Angel One", upstox: "Upstox", groww: "Groww" }[broker] ?? broker;
}

function columns(masked: boolean) {
  return [
    column.accessor((position) => position.symbol, {
      id: "symbol",
      header: "Security / contract",
      cell: ({ row }) => (
        <div>
          <div className="font-medium text-ink">{row.original.symbol}</div>
          <div className="max-w-56 truncate text-xs text-ink-muted">
            {row.original.company_name ?? row.original.exchange}
          </div>
        </div>
      ),
    }),
    column.accessor((position) => position.position_type, {
      id: "position_type",
      header: "Type",
      cell: ({ row }) => (
        <div>
          <div className="font-medium text-ink-secondary">{positionLabel(row.original)}</div>
          <div className="text-xs text-ink-muted">{row.original.exchange}</div>
        </div>
      ),
    }),
    column.accessor((position) => position.accounts.length, {
      id: "accounts",
      header: "Account",
      cell: ({ row }) => {
        const label = accountLabel(row.original);
        return (
          <div>
            <div className="max-w-48 truncate text-ink">{label.primary}</div>
            <div className="max-w-48 truncate text-xs text-ink-muted">{label.secondary}</div>
          </div>
        );
      },
    }),
    column.accessor((position) => position.product, {
      id: "product",
      header: "Product",
      cell: ({ getValue }) => <span className="text-ink-secondary">{getValue() || "—"}</span>,
    }),
    column.accessor((position) => Number(position.quantity), {
      id: "quantity",
      header: () => <span className="block text-right">Qty</span>,
      cell: ({ row }) => (
        <span className="num block text-right">
          {masked ? MASKED_VALUE : formatQty(row.original.quantity)}
        </span>
      ),
    }),
    column.accessor((position) => Number(position.average_price), {
      id: "average_price",
      header: () => <span className="block text-right">Avg. price</span>,
      cell: ({ row }) => (
        <NumericValue value={row.original.average_price} masked={masked} />
      ),
    }),
    column.accessor((position) => Number(position.ltp ?? Number.NaN), {
      id: "ltp",
      header: () => <span className="block text-right">LTP</span>,
      cell: ({ row }) => (
        <span
          className="num block text-right font-medium text-ink-secondary"
          title={row.original.stale ? "Price may be stale" : undefined}
        >
          {masked ? MASKED_VALUE : formatINR(row.original.ltp)}
          {row.original.stale && !masked ? " *" : ""}
        </span>
      ),
    }),
    column.accessor((position) => Number(position.day_pnl ?? Number.NaN), {
      id: "day_pnl",
      header: () => <span className="block text-right">Day P&L</span>,
      cell: ({ row }) => (
        <NumericValue value={row.original.day_pnl} masked={masked} signed />
      ),
    }),
    column.accessor((position) => Number(position.total_pnl ?? Number.NaN), {
      id: "total_pnl",
      header: () => <span className="block text-right">Total P&L</span>,
      cell: ({ row }) => (
        <NumericValue value={row.original.total_pnl} masked={masked} signed />
      ),
    }),
  ];
}

export function PositionsTable({
  positions,
  masked,
}: {
  positions: PositionOut[];
  masked: boolean;
}) {
  const [sorting, setSorting] = useState<SortingState>([{ id: "total_pnl", desc: true }]);
  const tableColumns = useMemo(() => columns(masked), [masked]);
  const table = useReactTable({
    data: positions,
    columns: tableColumns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[1080px] border-collapse text-[13px]">
        <thead>
          {table.getHeaderGroups().map((group) => (
            <tr key={group.id} className="border-b border-border bg-surface-subtle/70">
              {group.headers.map((header) => (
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
              className="border-b border-border/35 transition-colors last:border-0 hover:bg-surface-subtle"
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
