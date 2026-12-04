"use client";
import { DataTable, EntityLink } from "./ui";
import { num } from "@/lib/format";

const ID_RE = /^(SUP|WH|PRD|CUS|PO|SH|DIS|R)-/;
/** Renders an array of flat records with auto columns; id-like strings become ontology links. */
export function RecordTable({ rows, maxHeight = 360, hide = [] }: { rows: Record<string, unknown>[]; maxHeight?: number; hide?: string[] }) {
  const keys = rows.length ? Object.keys(rows[0]).filter((k) => !hide.includes(k)) : [];
  return (
    <DataTable rows={rows} dense maxHeight={maxHeight} columns={keys.map((k) => ({
      key: k, label: k.replace(/_/g, " "),
      align: typeof rows[0][k] === "number" ? ("right" as const) : undefined,
      render: (r: Record<string, unknown>) => {
        const v = r[k];
        if (typeof v === "number") return num(v, Number.isInteger(v) ? 0 : 2);
        if (typeof v === "string" && ID_RE.test(v) && !k.includes("route")) return <EntityLink id={v} />;
        if (v === null || v === undefined) return <span className="text-muted">-</span>;
        if (typeof v === "object") return <span className="mono text-[11px] text-muted">{JSON.stringify(v).slice(0, 120)}</span>;
        return String(v);
      },
    }))} />
  );
}
