"use client";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import { axis, C, Chart } from "@/components/Chart";
import { RecordTable } from "@/components/RecordTable";
import { BASELINE, Scenario, ScenarioForm } from "@/components/ScenarioForm";
import { Async, Badge, DataTable, ErrorBox, Field, Loading, Note, PageHeader, Panel, Stat } from "@/components/ui";
import { useApi, useMutation, useToken } from "@/lib/api";
import { dt, money, num, pct } from "@/lib/format";

interface Dist { mean: number; std: number; p5: number; p50: number; p95: number; mean_ci95: [number, number] }
interface Arm { scenario: Scenario; scenario_notes: string[]; n_runs: number; horizon_days: number; seed: number; metrics: Record<string, Dist>; histogram: { counts: number[]; edges: number[] }; affected: Record<string, unknown>[]; by_warehouse: { warehouse_id: string; expected_lost_revenue: number; fill_rate: number }[] }
interface SimResult {
  run_id: number; cached: boolean; elapsed_ms: number; baseline: Arm; scenario: Arm; mitigated?: Arm;
  impact: { delta_total_cost: Dist; delta_lost_revenue: Dist; interpretation: string };
  mitigation?: { plan_status: string; n_transfers: number; transfer_cost: number; transfers: Record<string, unknown>[]; delta_vs_unmitigated: Dist; probability_mitigation_helps: number };
  recommendations: { action: string; priority: string; text: string }[];
}

const PRESETS: Record<string, Partial<Scenario>> = {
  sup012: { name: "SUP-012 fails for 4 weeks", failed_suppliers: ["SUP-012"], failure_days: 28 },
  spike: { name: "EU demand spike +40%", demand_multiplier: 1.4, demand_spike_region: "EU" },
  port: { name: "Rotterdam closed 2 weeks + 7d delays", closed_warehouses: ["WH-ROT"], closure_days: 14, transport_delay_days: 7 },
  freight: { name: "Freight cost +80%", transport_cost_multiplier: 1.8 },
};

export default function SimulatorPage() {
  return <Suspense fallback={<Loading />}><Simulator /></Suspense>;
}

function Simulator() {
  const params = useSearchParams();
  const initial = useMemo<Scenario>(() => {
    const sup = params.get("supplier"), wh = params.get("warehouse"), preset = params.get("preset");
    if (sup) return { ...BASELINE, name: `${sup} unavailable 3 weeks`, failed_suppliers: [sup], failure_days: 21 };
    if (wh) return { ...BASELINE, name: `${wh} closed 1 week`, closed_warehouses: [wh], closure_days: 7 };
    if (preset && PRESETS[preset]) return { ...BASELINE, ...PRESETS[preset] };
    return { ...BASELINE, ...PRESETS.sup012 };
  }, [params]);
  const [sc, setSc] = useState<Scenario>(initial);
  const [runs, setRuns] = useState(400);
  // The public instance caps runs to fit its memory; the API reports the limit.
  const maxRuns = useApi<{ max_simulation_runs?: number }>("/system").data?.max_simulation_runs ?? 1000;
  const [horizon, setHorizon] = useState(28);
  const [seed, setSeed] = useState(2026);
  const [dual, setDual] = useState(true);
  const [mitigate, setMitigate] = useState(true);
  const [pinned, setPinned] = useState<SimResult | null>(null);
  const sim = useMutation<SimResult>();
  const history = useApi<{ id: number; created_at: string; scenario: Scenario; seed: number; n_runs: number }[]>(`/simulate/runs?r=${sim.data?.run_id ?? 0}`);
  // Reset the form when the URL scenario changes (state adjusted during render, not in an effect).
  const [prevInitial, setPrevInitial] = useState(initial);
  if (prevInitial !== initial) { setPrevInitial(initial); setSc(initial); }
  const runParam = params.get("run");
  useEffect(() => {
    if (!runParam) return;
    import("@/lib/api").then(({ api }) => api<SimResult>(`/simulate/runs/${Number(runParam)}`).then(sim.setData).catch(() => undefined));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runParam]);

  const run = () => sim.run("/simulate", { scenario: sc, n_runs: runs, horizon_days: horizon, seed, dual_sourcing: dual, mitigate });
  const load = async (id: number) => {
    const { api } = await import("@/lib/api");
    try { sim.setData(await api<SimResult>(`/simulate/runs/${id}`)); } catch { /* shown by history panel */ }
  };

  return (
    <>
      <PageHeader title="Scenario simulator"
        subtitle="Monte Carlo what-if analysis: daily inventory dynamics over the horizon with stochastic demand (Gamma-Poisson around the forecast) and stochastic lead times. Baseline, scenario and mitigated arms share random numbers (common random numbers), so differences are paired and far less noisy." />
      <div className="grid gap-3 xl:grid-cols-[340px_1fr]">
        <div className="space-y-3">
          <Panel title="Presets">
            <div className="flex flex-wrap gap-1">{Object.entries(PRESETS).map(([k, p]) => <button key={k} className="btn btn-sm" onClick={() => setSc({ ...BASELINE, ...p })}>{p.name}</button>)}</div>
          </Panel>
          <Panel title="Scenario"><ScenarioForm value={sc} onChange={setSc} /></Panel>
          <Panel title="Simulation settings">
            <div className="grid grid-cols-3 gap-2">
              <Field label="Runs"><select className="input" value={runs} onChange={(e) => setRuns(Number(e.target.value))}>{[100, 200, 400, 1000].filter((n) => n <= maxRuns).map((n) => <option key={n}>{n}</option>)}</select></Field>
              <Field label="Horizon (d)"><select className="input" value={horizon} onChange={(e) => setHorizon(Number(e.target.value))}>{[14, 28, 42, 56].map((n) => <option key={n}>{n}</option>)}</select></Field>
              <Field label="Seed"><input className="input num" type="number" min={0} value={seed} onChange={(e) => setSeed(Math.max(0, Number(e.target.value) || 0))} /></Field>
            </div>
            <div className="mt-2 space-y-1 text-[12px] text-muted">
              <label className="flex items-center gap-2"><input type="checkbox" checked={dual} onChange={(e) => setDual(e.target.checked)} /> reorders fall back to an alternate supplier when the primary is down</label>
              <label className="flex items-center gap-2"><input type="checkbox" checked={mitigate} onChange={(e) => setMitigate(e.target.checked)} /> also simulate the optimiser&apos;s mitigation plan</label>
            </div>
            <button className="btn btn-primary mt-3 w-full justify-center" disabled={sim.loading} onClick={run}>{sim.loading ? <><span className="spinner" /> Simulating {runs} × 3 arms...</> : "Run simulation"}</button>
          </Panel>
          <Panel title="Previous runs" pad={false}>
            <Async state={history}>{(h) => (
              <DataTable rows={h} dense maxHeight={240} onRowClick={(r) => load(r.id)} columns={[
                { key: "id", label: "#", align: "right" },
                { key: "name", label: "Scenario", render: (r) => r.scenario.name },
                { key: "n_runs", label: "Runs", align: "right" },
                { key: "created_at", label: "At", render: (r) => <span className="num text-muted">{dt(r.created_at).slice(5, 16)}</span> },
              ]} />
            )}</Async>
          </Panel>
        </div>
        <div className="min-w-0 space-y-3">
          {sim.error && <ErrorBox error={sim.error} />}
          {!sim.data && !sim.loading && <Note>Configure a scenario and run the simulation. Results include distributions (P5-P95), the 95% confidence interval of the mean impact, the most affected positions and an optimised mitigation plan.</Note>}
          {sim.loading && !sim.data && <Loading label="Running Monte Carlo" />}
          {sim.data && <Results r={sim.data} pinned={pinned} onPin={() => setPinned(sim.data)} onUnpin={() => setPinned(null)} />}
        </div>
      </div>
    </>
  );
}

function Results({ r, pinned, onPin, onUnpin }: { r: SimResult; pinned: SimResult | null; onPin: () => void; onUnpin: () => void }) {
  const token = useToken();
  const propose = useMutation<{ id: number }>();
  const arms: [string, Arm | undefined, string][] = [["Baseline", r.baseline, "#5b6472"], ["Scenario", r.scenario, C.bad], ["Scenario + mitigation", r.mitigated, C.good]];
  const hist = useMemo(() => {
    const series = arms.filter(([, a]) => a).map(([n, a, col]) => ({
      type: "line" as const, name: n, step: "middle" as const, showSymbol: false, lineStyle: { color: col, width: 1.5 }, itemStyle: { color: col },
      areaStyle: { color: col, opacity: 0.08 },
      data: a!.histogram.counts.map((cnt, i) => [(a!.histogram.edges[i] + a!.histogram.edges[i + 1]) / 2, cnt]),
    }));
    return {
      tooltip: { trigger: "axis" as const }, legend: {},
      xAxis: { type: "value" as const, scale: true, ...axis, axisLabel: { ...axis.axisLabel, formatter: (v: number) => money(v, true) } },
      yAxis: { type: "value" as const, name: "runs", ...axis }, series,
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [r]);
  const m = (a: Arm | undefined, k: string) => a?.metrics[k];
  const imp = r.impact;
  const proposeDecision = () => propose.run("/decisions", {
    title: `Mitigate "${r.scenario.scenario.name}": ${r.mitigation?.n_transfers} inventory transfers`.slice(0, 200),
    kind: "inventory_transfer",
    payload: { transfers: r.mitigation?.transfers ?? [], scenario: r.scenario.scenario },
    evidence: [`simulation_run:${r.run_id}`],
    expected_impact: { transfer_cost: r.mitigation?.transfer_cost, delta_total_cost_mean: r.mitigation?.delta_vs_unmitigated.mean, probability_helps: r.mitigation?.probability_mitigation_helps },
  });
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 text-[12px] text-muted">
        <Badge tone="blue">run #{r.run_id}</Badge>{r.cached && <Badge title="Identical parameters were already simulated; result served from the run store">cached</Badge>}
        <span>{r.scenario.n_runs} runs × {r.scenario.horizon_days} days · seed {r.scenario.seed} · {num(r.elapsed_ms / 1000, 1)} s</span>
        {r.scenario.scenario_notes.map((n) => <Badge key={n} tone="amber">{n}</Badge>)}
        <span className="flex-1" />
        {pinned && pinned.run_id !== r.run_id ? <button className="btn btn-sm" onClick={onUnpin}>Unpin #{pinned.run_id}</button> : <button className="btn btn-sm" onClick={onPin}>Pin for comparison</button>}
      </div>
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <Stat label="Δ total cost (mean, paired)" value={money(imp.delta_total_cost.mean)} tone={imp.delta_total_cost.mean > 0 ? "red" : "green"} sub={`95% CI of mean ${money(imp.delta_total_cost.mean_ci95[0])} to ${money(imp.delta_total_cost.mean_ci95[1])}`} />
        <Stat label="Δ lost revenue (mean)" value={money(imp.delta_lost_revenue.mean)} tone="red" sub={`P5-P95 of runs ${money(imp.delta_lost_revenue.p5)} to ${money(imp.delta_lost_revenue.p95)}`} />
        <Stat label="Fill rate: base → scenario" value={`${pct(m(r.baseline, "fill_rate")?.mean)} → ${pct(m(r.scenario, "fill_rate")?.mean)}`} />
        {r.mitigation ? <Stat label="Mitigation helps in" value={pct(r.mitigation.probability_mitigation_helps, 0)} tone="green" sub={`of runs · ${r.mitigation.n_transfers} transfers, cost ${money(r.mitigation.transfer_cost)}`} /> : <Stat label="Mitigation" value="not simulated" />}
      </div>
      <Note tone="blue"><b>How to read this.</b> {imp.interpretation} The P5-P95 band describes the spread of individual outcomes (what a single month could look like); the 95% CI describes uncertainty about the <i>average</i> impact, which shrinks with more runs. A CI that crosses zero means the average effect is not distinguishable from noise at this run count.</Note>
      <div className="grid gap-3 xl:grid-cols-2">
        <Panel title="Distribution of total cost over runs"><Chart option={hist} height={260} ariaLabel="cost distribution" /></Panel>
        <Panel title="Outcome summary per arm" pad={false}>
          <DataTable dense rows={["total_cost", "lost_revenue", "fill_rate", "freight_cost", "holding_cost"].map((k) => ({ k, b: m(r.baseline, k), s: m(r.scenario, k), mi: m(r.mitigated, k) }))} columns={[
            { key: "k", label: "Metric", render: (x) => x.k.replace("_", " ") },
            ...(["b", "s", "mi"] as const).map((arm, i) => ({
              key: arm, label: arms[i][0], align: "right" as const,
              render: (x: { k: string; b?: Dist; s?: Dist; mi?: Dist }) => {
                const d = x[arm]; if (!d) return "-";
                const f = x.k === "fill_rate" ? (v: number) => pct(v) : (v: number) => money(v, true);
                return <span title={`P5 ${f(d.p5)} · P95 ${f(d.p95)}`}>{f(d.mean)} <span className="text-muted">[{f(d.p5)}-{f(d.p95)}]</span></span>;
              },
            })),
          ]} />
          {pinned && pinned.run_id !== r.run_id && (
            <div className="border-t border-line p-3">
              <div className="mb-1 text-[11px] uppercase text-muted">Side-by-side: pinned #{pinned.run_id} vs current #{r.run_id}</div>
              <DataTable dense rows={[
                { k: "Scenario", a: pinned.scenario.scenario.name, b: r.scenario.scenario.name },
                { k: "Δ total cost (mean)", a: money(pinned.impact.delta_total_cost.mean), b: money(r.impact.delta_total_cost.mean) },
                { k: "Δ lost revenue (mean)", a: money(pinned.impact.delta_lost_revenue.mean), b: money(r.impact.delta_lost_revenue.mean) },
                { k: "Scenario fill rate", a: pct(pinned.scenario.metrics.fill_rate.mean), b: pct(r.scenario.metrics.fill_rate.mean) },
                { k: "Mitigation transfers", a: num(pinned.mitigation?.n_transfers), b: num(r.mitigation?.n_transfers) },
                { k: "P(mitigation helps)", a: pct(pinned.mitigation?.probability_mitigation_helps, 0), b: pct(r.mitigation?.probability_mitigation_helps, 0) },
              ]} columns={[{ key: "k", label: "" }, { key: "a", label: `#${pinned.run_id}` }, { key: "b", label: `#${r.run_id}` }]} />
            </div>
          )}
        </Panel>
      </div>
      <div className="grid gap-3 xl:grid-cols-3">
        <Panel title="Most affected positions (scenario)" className="xl:col-span-2" pad={false}><RecordTable rows={r.scenario.affected} maxHeight={300} /></Panel>
        <Panel title="Lost revenue by warehouse">
          <Chart height={280} option={{
            tooltip: { trigger: "axis", valueFormatter: (v: unknown) => money(v) }, legend: {},
            grid: { left: 60, right: 10, top: 28, bottom: 24 },
            xAxis: { type: "category", data: r.scenario.by_warehouse.map((w) => w.warehouse_id), ...axis },
            yAxis: { type: "value", ...axis, axisLabel: { ...axis.axisLabel, formatter: (v: number) => money(v, true) } },
            series: [
              { type: "bar", name: "baseline", data: r.baseline.by_warehouse.map((w) => w.expected_lost_revenue), itemStyle: { color: "#5b6472" } },
              { type: "bar", name: "scenario", data: r.scenario.by_warehouse.map((w) => w.expected_lost_revenue), itemStyle: { color: C.bad } },
            ],
          }} />
        </Panel>
      </div>
      <Panel title="Recommendations">
        <ul className="space-y-1.5 text-[12.5px]">{r.recommendations.map((x, i) => <li key={i} className="flex gap-2"><Badge tone={x.priority === "high" ? "red" : x.priority === "medium" ? "amber" : "gray"}>{x.priority}</Badge><span>{x.text}</span></li>)}</ul>
      </Panel>
      {r.mitigation && (
        <Panel title={`Mitigation plan (redistribution LP, ${r.mitigation.plan_status}) · showing ${r.mitigation.transfers.length} of ${r.mitigation.n_transfers} transfers`} pad={false} right={
          <>
            <Link className="btn btn-sm" href="/optimization/">Open optimiser</Link>
            <button className="btn btn-sm btn-primary" disabled={!token || propose.loading || !!propose.data} onClick={proposeDecision}
              title={token ? "Create a pending decision for human approval" : "Requires operator token; the public demo is read-only"}>
              {propose.data ? `Decision #${propose.data.id} created` : "Propose for approval"}
            </button>
          </>}>
          {propose.error && <div className="p-2"><ErrorBox error={propose.error} /></div>}
          <RecordTable rows={r.mitigation.transfers} maxHeight={300} />
        </Panel>
      )}
    </>
  );
}
