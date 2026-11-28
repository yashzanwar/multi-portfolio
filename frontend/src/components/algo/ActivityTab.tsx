import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { algoApi } from "../../services/api";
import { EmptyState } from "../common/primitives";
import { shortDateTime } from "./shared";

export function ActivityTab() {
  const { data = [] } = useQuery({ queryKey: ["algo", "events"], queryFn: algoApi.events });
  return (
    <section className="surface-strong overflow-hidden">
      <div className="border-b border-border/60 px-4 py-3">
        <h2 className="display text-[16px] font-semibold">Activity log</h2>
      </div>
      {data.length === 0 ? (
        <EmptyState title="No activity yet." body="Entries, exits, unwinds, setting changes and errors are logged here." />
      ) : (
        <ul className="divide-y divide-border/50">
          {data.map((e, i) => (
            <li key={e.id ?? i} className="flex gap-3 px-4 py-2.5 text-[13px]">
              <span className="num w-28 shrink-0 text-ink-muted">{shortDateTime(e.created_at)}</span>
              <span
                className={clsx(
                  "mt-1.5 h-2 w-2 shrink-0 rounded-full",
                  e.level === "error" ? "bg-negative" : e.level === "warning" ? "bg-warning" : "bg-teal",
                )}
              />
              <span className={clsx(e.level === "error" && "text-negative")}>{e.message}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
