"use client";
import { useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
import { axis, C, Chart } from "@/components/Chart";
import { RecordTable } from "@/components/RecordTable";
import { BASELINE, Scenario, ScenarioForm } from "@/components/ScenarioForm";
import { Async, Badge, DataTable, ErrorBox, Field, KV, Loading, Note, PageHeader, Panel, Stat, Tabs, statusTone } from "@/components/ui";
import { useApi, useMutation, useToken } from "@/lib/api";
import { dt, money, num, pct } from "@/lib/format";

 
type Any = any;

export default function OptimizationPage() {
  return <Suspense fallback={<Loading />}><Optimization /></Suspense>;
}

function Optimization() {
  const params = useSearchParams();
  const [tab, setTab] = useState<"redistribution" | "allocation">(params.get("tab") === "allocation" ? "allocation" : "redistribution");
  const sup = params.get("supplier");
  const wh = params.get("warehouse");
  const runs = useApi<{ id: number; kind: string; created_at: string; status: string; objective: number | null; params: unknown }[]>("/optimize/runs");
  return (
    <>
      <PageHeader title="Optimization workspace"
        subtitle="Prescriptive models solved with Google OR-Tools. Each result shows the objective, constraint families, decisions, savings against explicit baselines, trade-offs and the solver status, including when a request is infeasible." />
      <Tabs value={tab} onChange={setTab} tabs={[{ key: "redistribution", label: "Inventory redistribution (LP)" }, { key: "allocation", label: "Supplier allocation (MIP)" }]} />
      {tab === "redistribution" ? <Redistribution warehouse={wh} onDone={runs.reload} /> : <Allocation supplier={sup} onDone={runs.reload} />}
      <Panel title="Run history" pad={false} className="mt-3">
        <Async state={runs}>{(r) => <DataTable rows={r} dense maxHeight={220} columns={[
          { key: "id", label: "#", align: "right" }, { key: "kind", label: "Kind" },
          { key: "status", label: "Status", render: (x) => <Badge tone={statusTone(x.status)}>{x.status}</Badge> },
          { key: "objective", label: "Objective", align: "right", render: (x) => money(x.objective) },
          { key: "params", label: "Parameters", render: (x) => <span className="mono text-[11px] text-muted">{paramSummary(x.params)}</span> },
          { key: "created_at", label: "At", render: (x) => <span className="num text-muted">{dt(x.created_at)}</span> },
        ]} />}</Async>
      </Panel>
    </>
  );
}

function ScenarioToggle({ sc, setSc }: { sc: Scenario | null; setSc: (s: Scenario | null) => void }) {
  return (
    <div className="mt-3 border-t border-line pt-3">
      <label className="flex items-center gap-2 text-[12px] text-muted"><input type="checkbox" checked={!!sc} onChange={(e) => setSc(e.target.checked ? { ...BASELINE, name: "what-if" } : null)} /> plan under a what-if scenario</label>
      {sc && <div className="mt-2"><ScenarioForm value={sc} onChange={setSc} /></div>}
    </div>
  );
}

function SolverHeader({ r }: { r: Any }) {
  return (
    <div className="flex flex-wrap items-center gap-2 text-[12px] text-muted">
      <Badge tone={statusTone(r.status)}>{r.status}</Badge><Badge tone="blue">run #{r.run_id}</Badge>{r.cached && <Badge>cached</Badge>}
      <span>{r.model.solver} · {num(r.model.variables)} variables · {num(r.model.constraints)} constraints · {num(r.solve_ms, 0)} ms{r.mip_gap !== undefined ? ` · MIP gap ${pct(r.mip_gap, 2)}` : ""}</span>
      {(r.scenario_notes ?? []).map((n: string) => <Badge key={n} tone="amber">{n}</Badge>)}
    </div>
  );
}

function ModelPanel({ r }: { r: Any }) {
  return (
    <Panel title="Model">
      <p className="mb-2 text-[12px]"><span className="text-muted">Objective:</span> {r.model.objective}</p>
      <ul className="list-disc space-y-0.5 pl-4 text-[12px] text-muted">{r.model.constraint_families.map((c: string) => <li key={c}>{c}</li>)}</ul>
    </Panel>
  );
}

function Redistribution({ warehouse, onDone }: { warehouse: string | null; onDone: () => void }) {
  const [p, setP] = useState({ horizon_days: 14, keep_safety_factor: 1, min_service_level: "" as string, transfer_budget: "" as string });
  const [sc, setSc] = useState<Scenario | null>(null);
  const [only, setOnly] = useState(!!warehouse);
  const m = useMutation<Any>();
  const solve = async () => {
    const body: Any = { horizon_days: p.horizon_days, keep_safety_factor: p.keep_safety_factor };
    if (p.min_service_level) body.min_service_level = Number(p.min_service_level);
    if (p.transfer_budget) body.transfer_budget = Number(p.transfer_budget);
    if (only && warehouse) body.warehouse_ids = [warehouse];
    if (sc) body.scenario = sc;
    if (await m.run("/optimize/redistribution", body)) onDone();
  };
  return (
    <div className="grid gap-3 xl:grid-cols-[320px_1fr]">
      <Panel title="Parameters">
        <div className="space-y-2">
          <Field label={`Planning horizon: ${p.horizon_days} days`}><input type="range" min={3} max={60} value={p.horizon_days} onChange={(e) => setP({ ...p, horizon_days: Number(e.target.value) })} /></Field>
          <Field label={`Donor keeps ${p.keep_safety_factor.toFixed(1)} × safety stock`}><input type="range" min={0} max={3} step={0.1} value={p.keep_safety_factor} onChange={(e) => setP({ ...p, keep_safety_factor: Number(e.target.value) })} /></Field>
          <Field label="Minimum fill rate (optional, 0.5-1)" hint="Try 0.995 to see an infeasible request and its diagnosis.">
            <input className="input num" placeholder="e.g. 0.99" value={p.min_service_level} onChange={(e) => setP({ ...p, min_service_level: e.target.value })} />
          </Field>
          <Field label="Transfer budget (optional)"><input className="input num" placeholder="e.g. 3000" value={p.transfer_budget} onChange={(e) => setP({ ...p, transfer_budget: e.target.value })} /></Field>
          {warehouse && <label className="flex items-center gap-2 text-[12px] text-muted"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} /> only transfers touching {warehouse}</label>}
          <ScenarioToggle sc={sc} setSc={setSc} />
          <button className="btn btn-primary w-full justify-center" disabled={m.loading} onClick={solve}>{m.loading && <span className="spinner" />}Solve</button>
        </div>
      </Panel>
      <div className="min-w-0 space-y-3">
        {m.error && <ErrorBox error={m.error} />}
        {!m.data && !m.loading && <Note>Moves stock from warehouses with surplus (above the safety buffer and projected need) to those projected to run short over the horizon, minimising transfer cost plus lost-sale penalties. Projection = on hand + expected inbound - forecast demand.</Note>}
        {m.loading && <Loading label="Solving LP" />}
        {m.data && <RedistResult r={m.data} />}
      </div>
    </div>
  );
}

function RedistResult({ r }: { r: Any }) {
  const ok = r.status === "OPTIMAL" || r.status === "FEASIBLE";
  const cmp = useMemo(() => {
    const rows = [["No transfers", r.baseline], ["Greedy nearest-surplus", r.greedy_baseline], ...(ok ? [["LP optimum", r.optimized]] : [])] as [string, Any][];
    return {
      tooltip: { trigger: "axis" as const, valueFormatter: (v: unknown) => money(v) }, legend: {},
      grid: { left: 64, right: 10, top: 28, bottom: 24 },
      xAxis: { type: "category" as const, data: rows.map((x) => x[0]), ...axis },
      yAxis: { type: "value" as const, ...axis, axisLabel: { ...axis.axisLabel, formatter: (v: number) => money(v, true) } },
      series: [
        { type: "bar" as const, stack: "c", name: "transfer cost", data: rows.map((x) => x[1].transfer_cost), itemStyle: { color: C.accent } },
        { type: "bar" as const, stack: "c", name: "lost-sale penalty", data: rows.map((x) => x[1].shortage_cost), itemStyle: { color: C.bad } },
      ],
    };
  }, [r, ok]);
  return (
    <>
      <SolverHeader r={r} />
      {!ok && <Note tone="red"><b>{r.status}.</b> {r.diagnosis}</Note>}
      {ok && (
        <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
          <Stat label="Total cost (LP)" value={money(r.optimized.total_cost)} tone="green" />
          <Stat label="Savings vs no action" value={money(r.savings_vs_baseline)} />
          <Stat label="Savings vs greedy" value={money(r.savings_vs_greedy)} />
          <Stat label="Fill rate" value={pct(r.optimized.service_level, 2)} sub={`none ${pct(r.baseline.service_level, 2)} · greedy ${pct(r.greedy_baseline.service_level, 2)}`} />
          <Stat label="Transfers" value={num(r.optimized.n_transfers)} sub={`${num(r.optimized.shortage_units)} units still short`} />
        </div>
      )}
      <div className="grid gap-3 xl:grid-cols-2">
        <Panel title="Cost vs baselines"><Chart option={cmp} height={240} ariaLabel="cost comparison" /></Panel>
        <div className="space-y-3">
          <ModelPanel r={r} />
          {r.tradeoffs && <Panel title="Trade-offs"><ul className="list-disc space-y-1 pl-4 text-[12px]">{r.tradeoffs.map((t: string) => <li key={t}>{t}</li>)}</ul></Panel>}
          {r.shadow_prices && Object.keys(r.shadow_prices).length > 0 && <Panel title="Shadow prices (binding constraints)"><KV items={Object.entries(r.shadow_prices).map(([k, v]) => [k, num(v as number, 2)])} /></Panel>}
        </div>
      </div>
      {ok && <Panel title="Transfer decisions" pad={false}><RecordTable rows={r.transfers} maxHeight={360} /></Panel>}
    </>
  );
}

function Allocation({ supplier, onDone }: { supplier: string | null; onDone: () => void }) {
  const [p, setP] = useState({ weeks: 4, risk_aversion: 0.5, max_supplier_share: 0.8, min_on_time_rate: "" as string });
  const [sc, setSc] = useState<Scenario | null>(supplier ? { ...BASELINE, name: `${supplier} unavailable`, failed_suppliers: [supplier], failure_days: 28 } : null);
  const m = useMutation<Any>();
  const token = useToken();
  const propose = useMutation<{ id: number }>();
  const solve = async () => {
    const body: Any = { weeks: p.weeks, risk_aversion: p.risk_aversion, max_supplier_share: p.max_supplier_share };
    if (p.min_on_time_rate) body.min_on_time_rate = Number(p.min_on_time_rate);
    if (sc) body.scenario = sc;
    if (await m.run("/optimize/allocation", body)) onDone();
  };
  return (
    <div className="grid gap-3 xl:grid-cols-[320px_1fr]">
      <Panel title="Parameters">
        <div className="space-y-2">
          <Field label={`Planning window: ${p.weeks} weeks`}><input type="range" min={1} max={12} value={p.weeks} onChange={(e) => setP({ ...p, weeks: Number(e.target.value) })} /></Field>
          <Field label={`Risk aversion λ = ${p.risk_aversion.toFixed(2)}`} hint="Penalty per expected late unit, scaled by unit value."><input type="range" min={0} max={5} step={0.05} value={p.risk_aversion} onChange={(e) => setP({ ...p, risk_aversion: Number(e.target.value) })} /></Field>
          <Field label={`Max share per supplier and product: ${pct(p.max_supplier_share, 0)}`}><input type="range" min={0.3} max={1} step={0.05} value={p.max_supplier_share} onChange={(e) => setP({ ...p, max_supplier_share: Number(e.target.value) })} /></Field>
          <Field label="Minimum expected on-time rate (optional)" hint="Try 0.95: the network cannot reach it, and the solver says so.">
            <input className="input num" placeholder="e.g. 0.75" value={p.min_on_time_rate} onChange={(e) => setP({ ...p, min_on_time_rate: e.target.value })} />
          </Field>
          <ScenarioToggle sc={sc} setSc={setSc} />
          <button className="btn btn-primary w-full justify-center" disabled={m.loading} onClick={solve}>{m.loading && <span className="spinner" />}Solve</button>
        </div>
      </Panel>
      <div className="min-w-0 space-y-3">
        {m.error && <ErrorBox error={m.error} />}
        {!m.data && !m.loading && <Note>Chooses how much to order from each qualified supplier for each product and warehouse over the window: purchase + transport cost + a risk penalty on expected late units, subject to demand, supplier capacity × availability, minimum order quantities (binary variables) and diversification.</Note>}
        {m.loading && <Loading label="Solving MIP" />}
        {m.data && (
          <>
            <SolverHeader r={m.data} />
            {m.data.status !== "OPTIMAL" && m.data.status !== "FEASIBLE" ? <Note tone="red"><b>{m.data.status}.</b> {m.data.diagnosis}</Note> : (
              <>
                <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
                  <Stat label="Purchase + transport" value={money(m.data.optimized.purchase_and_transport, true)} sub={`incumbent ${money(m.data.baseline.purchase_and_transport, true)}`} />
                  <Stat label="Savings vs incumbent" value={money(m.data.savings_vs_baseline)} tone={m.data.savings_vs_baseline > 0 ? "green" : "amber"} sub="cost ex. risk, incl. unmet penalty" />
                  <Stat label="Expected on-time" value={pct(m.data.optimized.expected_on_time_rate)} sub={`incumbent ${pct(m.data.baseline.expected_on_time_rate)}`} />
                  <Stat label="Unmet units" value={num(m.data.optimized.unmet_units, 1)} sub={`incumbent ${num(m.data.baseline.unmet_units, 1)}`} />
                  <Stat label="Orders" value={num(m.data.optimized.orders)} />
                </div>
                <div className="grid gap-3 xl:grid-cols-2">
                  <Panel title="Volume by supplier (units)">
                    <Chart height={280} option={{
                      grid: { left: 64, right: 10, top: 6, bottom: 20 }, tooltip: { trigger: "axis" },
                      xAxis: { type: "value", ...axis }, yAxis: { type: "category", data: Object.keys(m.data.optimized.supplier_volume).reverse(), ...axis },
                      series: [{ type: "bar", data: Object.values(m.data.optimized.supplier_volume).reverse(), itemStyle: { color: C.accent } }],
                    }} />
                  </Panel>
                  <div className="space-y-3">
                    <ModelPanel r={m.data} />
                    <Panel title="Trade-offs"><ul className="list-disc space-y-1 pl-4 text-[12px]">{m.data.tradeoffs.map((t: string) => <li key={t}>{t}</li>)}</ul></Panel>
                  </div>
                </div>
                <Panel title={`Allocation decisions (${m.data.allocations.length})`} pad={false} right={
                  <button className="btn btn-sm btn-primary" disabled={!token || propose.loading || !!propose.data} title={token ? "Create a pending decision" : "Requires operator token"}
                    onClick={() => propose.run("/decisions", { title: `Re-allocate sourcing (${p.weeks} weeks${sc ? `, ${sc.name}` : ""})`.slice(0, 200), kind: "supplier_reallocation", payload: { allocations: m.data.allocations, params: p, scenario: sc }, evidence: [`optimization_run:${m.data.run_id}`], expected_impact: { savings_vs_baseline: m.data.savings_vs_baseline, expected_on_time_rate: m.data.optimized.expected_on_time_rate } })}>
                    {propose.data ? `Decision #${propose.data.id} created` : "Propose for approval"}
                  </button>}>
                  {propose.error && <div className="p-2"><ErrorBox error={propose.error} /></div>}
                  <RecordTable rows={m.data.allocations} maxHeight={360} />
                </Panel>
              </>
            )}
          </>
        )}
      </div>
    </div>
  );
}

/** Compact "key=value" summary of solver parameters (JSON may arrive as an object or a string, depending on the database). */
function paramSummary(raw: unknown): string {
  let p: unknown = raw;
  if (typeof raw === "string") { try { p = JSON.parse(raw); } catch { return raw.slice(0, 140); } }
  if (!p || typeof p !== "object") return "";
  const parts = Object.entries(p as Record<string, unknown>)
    .filter(([, v]) => v !== null && (typeof v !== "object" || (Array.isArray(v) && v.length > 0)))
    .map(([k, v]) => `${k}=${Array.isArray(v) ? v.join(",") : String(v)}`);
  const sc = (p as { scenario?: { name?: string } }).scenario;
  if (sc?.name && sc.name !== "baseline") parts.push(`scenario=${sc.name}`);
  return parts.join(" · ").slice(0, 160);
}
