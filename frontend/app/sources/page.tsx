"use client";
import { useState } from "react";
import { Async, Badge, DataTable, PageHeader, Panel, statusTone } from "@/components/ui";
import { useApi } from "@/lib/api";
import { dt, num } from "@/lib/format";

interface Col { name: string; type: string; required: boolean; fk: string | null; impute: string | null; allowed: string[] | null; min: number | null; max: number | null }
interface Source {
  id: string; kind: string; location: string; target_table: string; description: string; watermark: string | null;
  last_run_at: string | null; last_status: string | null; rows_in_target: number; incremental: boolean;
  watermark_column: string | null; schema: Col[]; key: string[];
}

export default function SourcesPage() {
  const s = useApi<Source[]>("/sources");
  const [sel, setSel] = useState<string>("purchase_orders");
  return (
    <>
      <PageHeader title="Data sources"
        subtitle="Fourteen heterogeneous source systems (CSV exports, JSON documents, a paginated REST feed and a legacy SQL database) feed the platform. Each has a declared schema, natural key and quality rules." />
      <Async state={s}>{(rows) => {
        const cur = rows.find((r) => r.id === sel) ?? rows[0];
        return (
          <div className="grid gap-3 xl:grid-cols-5">
            <Panel title={`${rows.length} sources`} className="xl:col-span-3" pad={false}>
              <DataTable rows={rows} onRowClick={(r) => setSel(r.id)} rowKey={(r) => r.id} maxHeight={640} columns={[
                { key: "id", label: "Source", render: (r) => <span className={`mono ${r.id === cur.id ? "text-accent" : ""}`}>{r.id}</span> },
                { key: "kind", label: "Kind", render: (r) => <Badge tone="blue">{r.kind}</Badge> },
                { key: "location", label: "Location", render: (r) => <span className="mono text-muted">{r.location}</span> },
                { key: "incremental", label: "Load", render: (r) => r.incremental ? <span title={`watermark on ${r.watermark_column}`}>incremental</span> : <span className="text-muted">full + hash</span> },
                { key: "rows_in_target", label: "Rows", align: "right", render: (r) => num(r.rows_in_target) },
                { key: "last_status", label: "Last run", render: (r) => <Badge tone={statusTone(r.last_status)}>{r.last_status ?? "never"}</Badge> },
                { key: "last_run_at", label: "At", render: (r) => <span className="num text-muted">{dt(r.last_run_at)}</span> },
              ]} />
            </Panel>
            <div className="space-y-3 xl:col-span-2">
              <Panel title={<>Schema · <span className="mono normal-case">{cur.id}</span></>}>
                <p className="mb-2 text-[12px] text-muted">{cur.description}. Target table <span className="mono text-fg">{cur.target_table}</span>, natural key <span className="mono text-fg">({cur.key.join(", ")})</span>{cur.watermark ? <>, watermark <span className="mono text-fg">{cur.watermark}</span></> : null}.</p>
                <DataTable rows={cur.schema} dense maxHeight={400} columns={[
                  { key: "name", label: "Column", render: (c) => <span className="mono">{c.name}</span> },
                  { key: "type", label: "Type" },
                  { key: "required", label: "Req.", render: (c) => c.required ? "yes" : <span className="text-muted">no</span> },
                  { key: "rules", label: "Rules", render: (c) => (
                    <span className="flex flex-wrap gap-1">
                      {c.fk && <Badge tone="violet">fk {c.fk}</Badge>}
                      {c.impute && <Badge tone="amber">impute {c.impute}</Badge>}
                      {c.allowed && <Badge>in [{c.allowed.join(", ")}]</Badge>}
                      {c.min !== null && <Badge>≥ {c.min}</Badge>}
                      {c.max !== null && <Badge>≤ {c.max}</Badge>}
                    </span>) },
                ]} />
              </Panel>
              {cur.kind === "rest" && cur.location.startsWith("internal://") && <MockFeed name={cur.location.replace("internal://", "")} />}
            </div>
          </div>
        );
      }}</Async>
    </>
  );
}

function MockFeed({ name }: { name: string }) {
  const [page, setPage] = useState(1);
  const s = useApi<{ items: unknown[]; page: number; next_page: number | null; synthetic: boolean }>(`/mock/feeds/${name}?page=${page}`);
  return (
    <Panel title="REST feed preview (internal mock endpoint)" right={
      <>
        <button className="btn btn-sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Prev</button>
        <span className="num text-muted">page {page}</span>
        <button className="btn btn-sm" disabled={!s.data?.next_page} onClick={() => setPage((p) => p + 1)}>Next</button>
      </>}>
      <Async state={s}>{(d) => <pre className="mono max-h-64 overflow-auto whitespace-pre-wrap text-[11px] text-muted">{JSON.stringify(d, null, 1)}</pre>}</Async>
    </Panel>
  );
}
