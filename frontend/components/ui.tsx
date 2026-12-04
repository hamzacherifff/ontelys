"use client";
import Link from "next/link";
import { ReactNode, useMemo, useState } from "react";

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-4 flex items-end justify-between gap-4 border-b border-line pb-3">
      <div>
        <h1 className="text-[17px] font-semibold tracking-tight text-fg">{title}</h1>
        {subtitle && <p className="mt-0.5 max-w-4xl text-[12.5px] text-muted">{subtitle}</p>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Panel({ title, right, children, className = "", pad = true }: {
  title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string; pad?: boolean;
}) {
  return (
    <section className={`rounded-md border border-line bg-panel ${className}`}>
      {(title || right) && (
        <header className="flex items-center justify-between gap-2 border-b border-line px-3 py-2">
          <h2 className="text-[11px] font-semibold uppercase tracking-wider text-muted">{title}</h2>
          {right && <div className="flex items-center gap-2 text-xs">{right}</div>}
        </header>
      )}
      <div className={pad ? "p-3" : ""}>{children}</div>
    </section>
  );
}

export function Stat({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: Tone }) {
  return (
    <div className="rounded-md border border-line bg-panel px-3 py-2.5">
      <div className="text-[11px] uppercase tracking-wider text-muted">{label}</div>
      <div className={`num mt-1 text-[20px] font-semibold leading-tight ${tone ? toneText[tone] : "text-fg"}`}>{value}</div>
      {sub && <div className="mt-0.5 text-[11.5px] text-muted">{sub}</div>}
    </div>
  );
}

export type Tone = "red" | "amber" | "green" | "blue" | "gray" | "violet";
const toneText: Record<Tone, string> = {
  red: "text-bad", amber: "text-warn", green: "text-good", blue: "text-accent", gray: "text-muted", violet: "text-violet",
};
const toneBadge: Record<Tone, string> = {
  red: "bg-bad/12 text-bad border-bad/30",
  amber: "bg-warn/12 text-warn border-warn/30",
  green: "bg-good/12 text-good border-good/30",
  blue: "bg-accent/12 text-accent border-accent/30",
  gray: "bg-white/5 text-muted border-line",
  violet: "bg-violet/12 text-violet border-violet/30",
};
export function Badge({ tone = "gray", children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={`inline-flex items-center whitespace-nowrap rounded border px-1.5 py-[1px] text-[11px] font-medium ${toneBadge[tone]}`}>
      {children}
    </span>
  );
}

export function statusTone(s: string | null | undefined): Tone {
  switch ((s ?? "").toLowerCase()) {
    case "success": case "optimal": case "approved": case "low": case "ok": case "delivered": case "passed": return "green";
    case "failed": case "error": case "infeasible": case "rejected": case "high": case "cancelled": return "red";
    case "blocked": case "medium": case "pending": case "warn": case "feasible": case "partial": case "in_transit": return "amber";
    case "running": case "skipped": case "planned": return "blue";
    default: return "gray";
  }
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return <div className="flex items-center gap-2 py-6 text-xs text-muted"><span className="spinner" /> {label}...</div>;
}
export function ErrorBox({ error, onRetry }: { error: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="flex items-start justify-between gap-3 rounded border border-bad/40 bg-bad/10 px-3 py-2 text-xs text-bad">
      <span>{error}</span>
      {onRetry && <button className="btn btn-sm" onClick={onRetry}>Retry</button>}
    </div>
  );
}
export function Empty({ children }: { children: ReactNode }) {
  return <div className="py-6 text-center text-xs text-muted">{children}</div>;
}

/** Wraps a useApi() state: shows spinner / error, else renders children with data. */
export function Async<T>({ state, children, label }: {
  state: { data: T | null; error: string | null; loading: boolean; reload: () => void };
  children: (d: T) => ReactNode; label?: string;
}) {
  if (state.error) return <ErrorBox error={state.error} onRetry={state.reload} />;
  if (state.data === null) return <Loading label={label} />;
  return <>{children(state.data)}</>;
}

export function EntityLink({ id, label }: { id: string | null | undefined; label?: string }) {
  if (!id) return <span className="text-muted">-</span>;
  return <Link href={`/ontology/?id=${encodeURIComponent(id)}`} className="mono text-accent hover:underline">{label ?? id}</Link>;
}

export interface Column<T> {
  key: string;
  label: string;
  render?: (row: T) => ReactNode;
  sort?: (row: T) => number | string | null | undefined;
  align?: "left" | "right";
  className?: string;
}

export function DataTable<T>({ rows, columns, maxHeight = 420, empty = "No rows", initialSort, rowKey, onRowClick, dense }: {
  rows: T[]; columns: Column<T>[]; maxHeight?: number; empty?: string;
  initialSort?: { key: string; dir: "asc" | "desc" }; rowKey?: (r: T, i: number) => string;
  onRowClick?: (r: T) => void; dense?: boolean;
}) {
  const [sort, setSort] = useState(initialSort ?? null);
  const sorted = useMemo(() => {
    if (!sort) return rows;
    const col = columns.find((c) => c.key === sort.key);
    if (!col) return rows;
    const get = col.sort ?? ((r: T) => (r as Record<string, unknown>)[col.key] as number | string | null);
    return [...rows].sort((a, b) => {
      const va = get(a), vb = get(b);
      if (va === vb) return 0;
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      const c = va < vb ? -1 : 1;
      return sort.dir === "asc" ? c : -c;
    });
  }, [rows, sort, columns]);
  if (!rows.length) return <Empty>{empty}</Empty>;
  return (
    <div className="overflow-auto" style={{ maxHeight }}>
      <table className="w-full border-collapse text-[12px]">
        <thead className="sticky top-0 z-10 bg-panel2">
          <tr>
            {columns.map((c) => (
              <th key={c.key} scope="col"
                className={`cursor-pointer select-none whitespace-nowrap border-b border-line px-2 py-1.5 font-medium text-muted hover:text-fg ${c.align === "right" ? "text-right" : "text-left"}`}
                onClick={() => setSort((s) => ({ key: c.key, dir: s?.key === c.key && s.dir === "desc" ? "asc" : "desc" }))}>
                {c.label}{sort?.key === c.key ? (sort.dir === "desc" ? " ↓" : " ↑") : ""}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sorted.map((r, i) => (
            <tr key={rowKey ? rowKey(r, i) : i} onClick={onRowClick ? () => onRowClick(r) : undefined}
              className={`border-b border-line/60 hover:bg-white/[0.03] ${onRowClick ? "cursor-pointer" : ""}`}>
              {columns.map((c) => (
                <td key={c.key} className={`${dense ? "py-1" : "py-1.5"} px-2 ${c.align === "right" ? "num text-right" : ""} ${c.className ?? ""}`}>
                  {c.render ? c.render(r) : String((r as Record<string, unknown>)[c.key] ?? "-")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Tabs<K extends string>({ tabs, value, onChange }: { tabs: { key: K; label: string }[]; value: K; onChange: (k: K) => void }) {
  return (
    <div role="tablist" className="mb-3 flex gap-1 border-b border-line">
      {tabs.map((t) => (
        <button key={t.key} role="tab" aria-selected={value === t.key} onClick={() => onChange(t.key)}
          className={`-mb-px border-b-2 px-3 py-1.5 text-[12.5px] ${value === t.key ? "border-accent text-fg" : "border-transparent text-muted hover:text-fg"}`}>
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="flex flex-col gap-1 text-[11.5px] text-muted">
      <span>{label}</span>
      {children}
      {hint && <span className="text-[10.5px] text-muted/80">{hint}</span>}
    </label>
  );
}

export function KV({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-[12px]">
      {items.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted">{k}</dt>
          <dd className="num text-fg">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Note({ children, tone = "gray" }: { children: ReactNode; tone?: Tone }) {
  const border = tone === "amber" ? "border-warn/40 bg-warn/5" : tone === "red" ? "border-bad/40 bg-bad/5" : tone === "blue" ? "border-accent/40 bg-accent/5" : "border-line bg-white/[0.02]";
  return <div className={`rounded border px-3 py-2 text-[12px] leading-relaxed text-muted ${border}`}>{children}</div>;
}
