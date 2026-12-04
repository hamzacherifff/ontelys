"use client";
import Link from "next/link";
import { useState } from "react";
import { Async, Badge, Note, PageHeader, Panel, Stat } from "@/components/ui";
import { useApi, useMutation } from "@/lib/api";
import { money, num, pct } from "@/lib/format";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any;

/** A narrated end-to-end walkthrough. Every number below is fetched live from the API. */
export default function DemoPage() {
  const risk = useApi<Any[]>("/risk/suppliers");
  const top = risk.data?.[0];
  return (
    <>
      <PageHeader title="Guided demo: detect → investigate → simulate → mitigate → resolve"
        subtitle="A five-step walkthrough of how the platform supports one decision. Each step queries the live API; follow the links to continue in the full workspace." />
      <div className="space-y-3">
        <Step n={1} title="Detect: which supplier is the biggest risk?">
          <Async state={risk}>{(r) => (
            <div className="grid gap-3 md:grid-cols-[1fr_2fr]">
              <div className="grid grid-cols-2 gap-2">
                <Stat label="Top supplier" value={r[0].supplier_id} sub={r[0].name} tone="red" />
                <Stat label="Risk score" value={num(r[0].score, 1)} sub={`band ${r[0].band}`} />
                <Stat label="Late rate 180d" value={pct(r[0].components.raw.late_rate_180d)} />
                <Stat label="Mean predicted P(late)" value={pct(r[0].components.raw.mean_predicted_delay_prob)} />
              </div>
              <div className="text-[12.5px] leading-relaxed text-muted">
                The risk center ranks {r.length} suppliers with a transparent scorecard. <b className="text-fg">{r[0].supplier_id}</b> scores highest: its observed late rate, the delay model&apos;s forward-looking probability and an active disruption (severity {num(r[0].components.raw.active_disruption_severity, 2)}) all contribute, and it holds {r[0].components.raw.sole_source_products} sole-source product(s).
                <div className="mt-2"><Link className="btn btn-sm" href="/risk/">Open risk center</Link></div>
              </div>
            </div>
          )}</Async>
        </Step>
        {top && <Investigate id={top.supplier_id} />}
        {top && <Simulate id={top.supplier_id} />}
        <Mitigate />
        <Step n={5} title="Resolve: a human approves">
          <p className="text-[12.5px] text-muted">The mitigation plan and the re-allocation are submitted as <b className="text-fg">pending decisions</b> with their evidence (simulation and optimisation run ids). Only an operator can approve or reject, and both outcomes are audit-logged. On the public read-only demo you can inspect the queue but not act on it.</p>
          <div className="mt-2 flex gap-2"><Link className="btn btn-sm" href="/decisions/">Decision queue</Link><Link className="btn btn-sm" href={`/assistant/?q=${encodeURIComponent("What intervention minimises cost while keeping service level?")}`}>Ask the assistant to summarise</Link></div>
        </Step>
        <Note>All data is synthetic and generated reproducibly (seed 42). Results are illustrations of the methods, not claims about any real supply chain.</Note>
      </div>
    </>
  );
}

function Step({ n, title, children }: { n: number; title: string; children: React.ReactNode }) {
  return (
    <Panel title={<span className="flex items-center gap-2 normal-case"><Badge tone="blue">step {n}</Badge><span className="text-[13px] font-medium tracking-normal text-fg">{title}</span></span>}>
      {children}
    </Panel>
  );
}

function Investigate({ id }: { id: string }) {
  const imp = useApi<Any>(`/ontology/impact/${id}?days=21`);
  return (
    <Step n={2} title={`Investigate: what depends on ${id}?`}>
      <Async state={imp}>{(d) => (
        <div className="grid gap-3 md:grid-cols-[1fr_2fr]">
          <div className="grid grid-cols-2 gap-2">
            <Stat label="Revenue at risk (21 d)" value={money(d.revenue_at_risk, true)} tone="red" />
            <Stat label="Units at risk" value={num(d.units_at_risk)} />
            <Stat label="Positions affected" value={num(d.items.length)} />
            <Stat label="Customers exposed" value={num(d.customers.length)} />
          </div>
          <div className="text-[12.5px] leading-relaxed text-muted">
            Traversing the ontology from the supplier to the products it supplies, the warehouses that stock them and the customers who order them gives a first-order, deterministic estimate of exposure. It ignores alternative suppliers&apos; spare capacity and demand uncertainty, which is why the next step simulates.
            <div className="mt-2 flex gap-2"><Link className="btn btn-sm" href={`/ontology/?id=${id}`}>Open {id}</Link><Link className="btn btn-sm" href={`/graph/?focus=${id}`}>View in graph</Link></div>
          </div>
        </div>
      )}</Async>
    </Step>
  );
}

function Simulate({ id }: { id: string }) {
  const sim = useMutation<Any>();
  const [started, setStarted] = useState(false);
  const run = () => { setStarted(true); sim.run("/simulate", { scenario: { name: `${id} unavailable 4 weeks`, failed_suppliers: [id], failure_days: 28 }, n_runs: 200, mitigate: true }); };
  const r = sim.data;
  return (
    <Step n={3} title={`Simulate: ${id} unavailable for 4 weeks (Monte Carlo, 200 runs)`}>
      {!started && <button className="btn btn-primary btn-sm" onClick={run}>Run simulation (~5-20 s)</button>}
      {sim.loading && <span className="flex items-center gap-2 text-[12px] text-muted"><span className="spinner" /> simulating baseline, scenario and mitigation with common random numbers...</span>}
      {sim.error && <div className="text-[12px] text-bad">{sim.error}</div>}
      {r && (
        <div className="grid gap-3 md:grid-cols-[1fr_2fr]">
          <div className="grid grid-cols-2 gap-2">
            <Stat label="Δ lost revenue (mean)" value={money(r.impact.delta_lost_revenue.mean, true)} tone="red" sub={`95% CI ${money(r.impact.delta_lost_revenue.mean_ci95[0], true)}-${money(r.impact.delta_lost_revenue.mean_ci95[1], true)}`} />
            <Stat label="Δ total cost (mean)" value={money(r.impact.delta_total_cost.mean, true)} sub={`95% CI ${money(r.impact.delta_total_cost.mean_ci95[0], true)}-${money(r.impact.delta_total_cost.mean_ci95[1], true)}`} />
            <Stat label="Fill rate" value={pct(r.scenario.metrics.fill_rate.mean)} sub={`baseline ${pct(r.baseline.metrics.fill_rate.mean)}`} />
            <Stat label="P(mitigation helps)" value={pct(r.mitigation?.probability_mitigation_helps, 0)} tone="green" />
          </div>
          <div className="text-[12.5px] leading-relaxed text-muted">
            The simulation replays 28 days of stochastic demand and lead times. Lost revenue rises because reorders for this supplier&apos;s products fall back to slower alternates. The mitigation arm applies an optimised transfer plan ({r.mitigation?.n_transfers} transfers costing {money(r.mitigation?.transfer_cost)}). Note the honest uncertainty: the cost delta of individual runs ranges from {money(r.impact.delta_total_cost.p5, true)} to {money(r.impact.delta_total_cost.p95, true)}.
            <div className="mt-2"><Link className="btn btn-sm" href={`/simulator/?run=${r.run_id}`}>Open run #{r.run_id} in the simulator</Link></div>
          </div>
        </div>
      )}
    </Step>
  );
}

function Mitigate() {
  const opt = useMutation<Any>();
  const [started, setStarted] = useState(false);
  const r = opt.data;
  return (
    <Step n={4} title="Mitigate: optimise inventory redistribution (LP)">
      {!started && <button className="btn btn-primary btn-sm" onClick={() => { setStarted(true); opt.run("/optimize/redistribution", {}); }}>Solve with OR-Tools</button>}
      {opt.loading && <span className="flex items-center gap-2 text-[12px] text-muted"><span className="spinner" /> solving...</span>}
      {opt.error && <div className="text-[12px] text-bad">{opt.error}</div>}
      {r && r.optimized && (
        <div className="grid gap-3 md:grid-cols-[1fr_2fr]">
          <div className="grid grid-cols-2 gap-2">
            <Stat label="Status" value={r.status} tone="green" sub={`${r.model.solver}, ${num(r.solve_ms)} ms`} />
            <Stat label="Total cost" value={money(r.optimized.total_cost, true)} sub={`no action ${money(r.baseline.total_cost, true)}`} />
            <Stat label="vs greedy heuristic" value={money(r.savings_vs_greedy, true)} sub="cheaper" tone="green" />
            <Stat label="Fill rate" value={pct(r.optimized.service_level, 2)} />
          </div>
          <div className="text-[12.5px] leading-relaxed text-muted">
            The linear programme moves {num(r.optimized.n_transfers)} lots between warehouses, trading {money(r.optimized.transfer_cost)} of transfer cost against avoided lost sales. It beats a greedy nearest-surplus heuristic, which shows why optimisation is worth it. Asking for a 99.5% fill rate makes the problem infeasible and the solver explains why.
            <div className="mt-2 flex gap-2"><Link className="btn btn-sm" href="/optimization/">Open optimiser</Link><Link className="btn btn-sm" href="/optimization/?tab=allocation">Supplier allocation (MIP)</Link></div>
          </div>
        </div>
      )}
    </Step>
  );
}
