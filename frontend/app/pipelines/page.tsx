"use client";
import { useMemo, useState } from "react";
import { C } from "@/components/Chart";
import { Dag } from "@/components/Dag";
import { Async, Badge, DataTable, ErrorBox, KV, Note, PageHeader, Panel, Stat, Tabs, statusTone } from "@/components/ui";
import { useApi, useMutation, useToken } from "@/lib/api";
import { dt, num, seconds } from "@/lib/format";

interface PNode { id: string; kind: string; target: string; status: string | null; last_run_id: number | null; last_run_at: string | null; last_success_at: string | null; rows_written: number | null; rows_rejected: number | null; depth: number }
interface Run { id: number; pipeline: string; trigger: string; status: string; started_at: string; finished_at: string | null; duration_s: number | null; rows_read: number; rows_valid: number; rows_rejected: number; rows_deduplicated: number; rows_imputed: number; rows_written: number; error: string | null }
interface RunDetail extends Run {
  steps: ({ step: string; ms: number } & Record<string, unknown>)[];
  quality: { check: string; column: string | null; passed: boolean; severity: string; observed: number | null; threshold: number | null; detail?: string | null }[];
  rejected_samples: { reason: string; payload: Record<string, unknown> }[];
}
interface Quality { [p: string]: { run_id: number; passed: number; failed: number; checks: { check_name: string; column_name: string | null; passed: number; severity: string; observed: number | null; threshold: number | null }[] } }

const statusColor = (s: string | null) => s === "success" ? C.good : s === "failed" ? C.bad : s === "blocked" ? C.warn : s === "skipped" ? C.accent : C.line;

export default function PipelinesPage() {
  const [tab, setTab] = useState<"dag" | "runs" | "quality" | "lineage">("dag");
  const [sel, setSel] = useState<string | null>(null);
  const [runId, setRunId] = useState<number | null>(null);
  const [force, setForce] = useState(false);
  const [statusF, setStatusF] = useState("");
  const dag = useApi<{ nodes: PNode[]; edges: { source: string; target: string }[]; run_stats: Record<string, number> }>("/pipelines");
  const runs = useApi<{ total: number; runs: Run[] }>(`/pipelines/runs?limit=200${sel ? `&pipeline=${sel}` : ""}${statusF ? `&status=${statusF}` : ""}`);
  const token = useToken();
  const trigger = useMutation<{ results: { pipeline: string; status: string; rows_written?: number; reason?: string }[] }>();

  const runNow = async () => {
    const r = await trigger.run("/pipelines/run", { pipeline: sel, force });
    if (r) { dag.reload(); runs.reload(); }
  };

  return (
    <>
      <PageHeader title="Pipeline monitoring"
        subtitle="Extract → validate → deduplicate → impute → check foreign keys → upsert. Unchanged sources are skipped (content hash or watermark), so re-runs are idempotent; failures block downstream pipelines."
        actions={<>
          <label className="flex items-center gap-1 text-[12px] text-muted"><input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} /> force</label>
          <button className="btn btn-primary" disabled={!token || trigger.loading} onClick={runNow}
            title={token ? "" : "Requires an operator token (System health page). The public demo is read-only."}>
            {trigger.loading ? <span className="spinner" /> : null}Run {sel ?? "all pipelines"}
          </button>
        </>} />
      {trigger.error && <div className="mb-3"><ErrorBox error={trigger.error} /></div>}
      {trigger.data && (
        <div className="mb-3"><Note tone="blue">Run finished: {trigger.data.results.map((r) => `${r.pipeline}=${r.status}`).join(", ")}</Note></div>
      )}
      <Async state={dag}>{(d) => (
        <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-5">
          <Stat label="Pipelines" value={d.nodes.length} />
          <Stat label="Healthy (last run)" value={d.nodes.filter((n) => n.status === "success" || n.status === "skipped").length} tone="green" />
          <Stat label="Failed / blocked" value={d.nodes.filter((n) => n.status === "failed" || n.status === "blocked").length} tone={d.nodes.some((n) => n.status === "failed") ? "red" : undefined} />
          <Stat label="Rows rejected (last runs)" value={num(d.nodes.reduce((a, n) => a + (n.rows_rejected ?? 0), 0))} tone="amber" />
          <Stat label="Runs recorded" value={num(Object.values(d.run_stats).reduce((a, b) => a + b, 0))} sub={Object.entries(d.run_stats).map(([k, v]) => `${k} ${v}`).join(" · ")} />
        </div>
      )}</Async>
      <Tabs value={tab} onChange={setTab} tabs={[{ key: "dag", label: "Dependency graph" }, { key: "runs", label: "Run history" }, { key: "quality", label: "Data quality" }, { key: "lineage", label: "Lineage" }]} />
      {tab === "dag" && <Async state={dag}>{(d) => (
        <div className="grid gap-3 xl:grid-cols-3">
          <Panel title="Pipeline DAG (click a node)" className="xl:col-span-2" right={sel && <button className="btn btn-sm" onClick={() => setSel(null)}>clear selection</button>}>
            <Dag height={400} selected={sel} onSelect={(id) => setSel(id === sel ? null : id)}
              nodes={d.nodes.map((n) => ({ id: n.id, layer: n.depth, color: statusColor(n.status), tooltip: `${n.id} (${n.kind})<br/>status: ${n.status ?? "never run"}<br/>rows written: ${num(n.rows_written)} · rejected: ${num(n.rows_rejected)}<br/>last success: ${dt(n.last_success_at)}` }))}
              edges={d.edges} />
            <div className="mt-2 flex gap-3 text-[11px] text-muted">
              {["success", "skipped", "blocked", "failed"].map((s) => <span key={s} className="flex items-center gap-1"><span className="inline-block h-2 w-2 rounded-sm" style={{ background: statusColor(s) }} />{s}</span>)}
            </div>
          </Panel>
          <Panel title={sel ? `Recent runs · ${sel}` : "Recent runs"} pad={false}>
            <Async state={runs}>{(r) => <RunsTable runs={r.runs.slice(0, 25)} onOpen={(id) => { setRunId(id); }} compact />}</Async>
          </Panel>
        </div>
      )}</Async>}
      {tab === "runs" && (
        <Panel title={`Run history${sel ? ` · ${sel}` : ""}`} pad={false} right={
          <select className="input" value={statusF} onChange={(e) => setStatusF(e.target.value)} aria-label="Filter by status">
            <option value="">all statuses</option>
            {["success", "skipped", "failed", "blocked"].map((s) => <option key={s}>{s}</option>)}
          </select>}>
          <Async state={runs}>{(r) => <RunsTable runs={r.runs} onOpen={setRunId} />}</Async>
        </Panel>
      )}
      {tab === "quality" && <QualityView />}
      {tab === "lineage" && <LineageView />}
      {runId !== null && <RunDrawer id={runId} onClose={() => setRunId(null)} />}
    </>
  );
}

function RunsTable({ runs, onOpen, compact }: { runs: Run[]; onOpen: (id: number) => void; compact?: boolean }) {
  return (
    <DataTable rows={runs} onRowClick={(r) => onOpen(r.id)} dense maxHeight={compact ? 400 : 600} rowKey={(r) => String(r.id)} columns={[
      { key: "id", label: "#", align: "right" },
      { key: "pipeline", label: "Pipeline", render: (r) => <span className="mono">{r.pipeline}</span> },
      { key: "status", label: "Status", render: (r) => <Badge tone={statusTone(r.status)}>{r.status}</Badge> },
      ...(compact ? [] : [
        { key: "trigger", label: "Trigger" },
        { key: "started_at", label: "Started", render: (r: Run) => <span className="num text-muted">{dt(r.started_at)}</span> },
        { key: "duration_s", label: "Duration", align: "right" as const, render: (r: Run) => seconds(r.duration_s) },
        { key: "rows_read", label: "Read", align: "right" as const, render: (r: Run) => num(r.rows_read) },
        { key: "rows_deduplicated", label: "Dedup", align: "right" as const, render: (r: Run) => num(r.rows_deduplicated) },
        { key: "rows_imputed", label: "Imputed", align: "right" as const, render: (r: Run) => num(r.rows_imputed) },
      ]),
      { key: "rows_written", label: "Written", align: "right", render: (r) => num(r.rows_written) },
      { key: "rows_rejected", label: "Rejected", align: "right", render: (r) => <span className={r.rows_rejected ? "text-warn" : ""}>{num(r.rows_rejected)}</span> },
    ]} />
  );
}

function RunDrawer({ id, onClose }: { id: number; onClose: () => void }) {
  const s = useApi<RunDetail>(`/pipelines/runs/${id}`);
  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/50" onClick={onClose}>
      <div role="dialog" aria-label={`Run ${id}`} className="h-full w-[min(720px,95vw)] overflow-y-auto border-l border-line bg-bg p-4" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-[15px] font-semibold">Run #{id}</h2>
          <button className="btn btn-sm" onClick={onClose}>Close</button>
        </div>
        <Async state={s}>{(r) => (
          <div className="space-y-3">
            <Panel title="Summary">
              <KV items={[
                ["Pipeline", <span key="p" className="mono">{r.pipeline}</span>], ["Status", <Badge key="s" tone={statusTone(r.status)}>{r.status}</Badge>],
                ["Trigger", r.trigger], ["Started", dt(r.started_at)], ["Duration", seconds(r.duration_s)],
                ["Read / valid / written", `${num(r.rows_read)} / ${num(r.rows_valid)} / ${num(r.rows_written)}`],
                ["Rejected / deduplicated / imputed", `${num(r.rows_rejected)} / ${num(r.rows_deduplicated)} / ${num(r.rows_imputed)}`],
              ]} />
              {r.error && <div className="mt-2"><ErrorBox error={r.error} /></div>}
            </Panel>
            <Panel title="Steps" pad={false}>
              <DataTable rows={r.steps} dense columns={[
                { key: "step", label: "Step", render: (x) => <span className="mono">{x.step}</span> },
                { key: "ms", label: "ms", align: "right", render: (x) => num(x.ms, 1) },
                { key: "detail", label: "Detail", render: (x) => <span className="mono text-[11px] text-muted">{Object.entries(x).filter(([k]) => k !== "step" && k !== "ms").map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : String(v)}`).join("  ")}</span> },
              ]} />
            </Panel>
            <Panel title="Quality checks" pad={false}>
              <DataTable rows={r.quality} dense columns={[
                { key: "check", label: "Check", render: (q) => <span className="mono">{q.check}</span> },
                { key: "column", label: "Column", render: (q) => <span className="mono text-muted">{q.column ?? "-"}</span> },
                { key: "passed", label: "Result", render: (q) => <Badge tone={q.passed ? "green" : q.severity === "error" ? "red" : "amber"}>{q.passed ? "pass" : `fail (${q.severity})`}</Badge> },
                { key: "observed", label: "Observed", align: "right", render: (q) => num(q.observed, 4) },
                { key: "threshold", label: "Threshold", align: "right", render: (q) => num(q.threshold, 4) },
              ]} />
            </Panel>
            <Panel title={`Rejected rows (sample of ${r.rejected_samples.length})`} pad={false}>
              <DataTable rows={r.rejected_samples} dense empty="No rejected rows" columns={[
                { key: "reason", label: "Reason", render: (x) => <span className="text-warn">{x.reason}</span> },
                { key: "payload", label: "Row", render: (x) => <span className="mono text-[11px] text-muted">{JSON.stringify(x.payload).slice(0, 220)}</span> },
              ]} />
            </Panel>
          </div>
        )}</Async>
      </div>
    </div>
  );
}

function QualityView() {
  const s = useApi<Quality>("/quality");
  return <Async state={s}>{(q) => {
    const rows = Object.entries(q).flatMap(([p, v]) => v.checks.map((c) => ({ ...c, pipeline: p })));
    const failed = rows.filter((r) => !r.passed);
    return (
      <div className="grid gap-3 xl:grid-cols-3">
        <Panel title="Latest run per pipeline" pad={false}>
          <DataTable rows={Object.entries(q).map(([p, v]) => ({ p, ...v }))} dense columns={[
            { key: "p", label: "Pipeline", render: (r) => <span className="mono">{r.p}</span> },
            { key: "run_id", label: "Run", align: "right" },
            { key: "passed", label: "Passed", align: "right", render: (r) => <span className="text-good">{r.passed}</span> },
            { key: "failed", label: "Failed", align: "right", render: (r) => <span className={r.failed ? "text-warn" : "text-muted"}>{r.failed}</span> },
          ]} />
        </Panel>
        <Panel title={`All checks (${rows.length}) · ${failed.length} not passing`} className="xl:col-span-2" pad={false}>
          <DataTable rows={rows} dense maxHeight={560} initialSort={{ key: "passed", dir: "asc" }} columns={[
            { key: "pipeline", label: "Pipeline", render: (r) => <span className="mono">{r.pipeline}</span> },
            { key: "check_name", label: "Check", render: (r) => <span className="mono">{r.check_name}</span> },
            { key: "column_name", label: "Column", render: (r) => <span className="mono text-muted">{r.column_name ?? "-"}</span> },
            { key: "severity", label: "Severity" },
            { key: "passed", label: "Result", render: (r) => <Badge tone={r.passed ? "green" : r.severity === "error" ? "red" : "amber"}>{r.passed ? "pass" : "fail"}</Badge> },
            { key: "observed", label: "Observed", align: "right", render: (r) => num(r.observed, 4) },
            { key: "threshold", label: "Threshold", align: "right", render: (r) => num(r.threshold, 4) },
          ]} />
        </Panel>
      </div>
    );
  }}</Async>;
}

const LAYERS = ["source", "table", "model", "score", "engine"];
function LineageView() {
  const s = useApi<{ nodes: { id: string; layer: string }[]; edges: { upstream: string; downstream: string; transform: string; last_run_id: number | null }[] }>("/lineage");
  const [sel, setSel] = useState<string | null>(null);
  const colors: Record<string, string> = { source: C.muted, table: C.accent, model: C.violet, score: C.warn, engine: C.good };
  const view = useMemo(() => {
    if (!s.data) return null;
    const layerOf = (id: string) => {
      const l = id.split(":")[0];
      if (l === "score") return 3;
      if (l === "engine") return id.endsWith("simulation") ? 5 : 4;
      return LAYERS.indexOf(l);
    };
    return {
      nodes: s.data.nodes.map((n) => ({ id: n.id, label: n.id.split(":")[1], layer: layerOf(n.id), color: colors[n.layer] ?? C.line, tooltip: n.id })),
      edges: s.data.edges.map((e) => ({ source: e.upstream, target: e.downstream })),
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s.data]);
  return <Async state={s}>{(d) => (
    <div className="grid gap-3 xl:grid-cols-3">
      <Panel title="Lineage: source → table → model → score → engine" className="xl:col-span-2">
        {view && <Dag nodes={view.nodes} edges={view.edges} height={560} selected={sel} onSelect={setSel} />}
        <div className="mt-2 flex gap-3 text-[11px] text-muted">{Object.entries(colors).map(([k, v]) => <span key={k} className="flex items-center gap-1"><span className="inline-block h-2 w-2 rounded-sm" style={{ background: v }} />{k}</span>)}</div>
      </Panel>
      <Panel title={sel ? `Edges touching ${sel}` : "Edges (click a node to filter)"} pad={false}>
        <DataTable dense maxHeight={600} rows={d.edges.filter((e) => !sel || e.upstream === sel || e.downstream === sel)} columns={[
          { key: "upstream", label: "Upstream", render: (e) => <span className="mono">{e.upstream}</span> },
          { key: "downstream", label: "Downstream", render: (e) => <span className="mono">{e.downstream}</span> },
          { key: "transform", label: "Transform", render: (e) => <span className="text-muted">{e.transform}</span> },
        ]} />
      </Panel>
    </div>
  )}</Async>;
}
