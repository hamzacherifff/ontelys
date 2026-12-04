"use client";
import Link from "next/link";
import { useMemo } from "react";
import { axis, C, Chart } from "@/components/Chart";
import { Async, Badge, DataTable, EntityLink, PageHeader, Panel, Stat, statusTone } from "@/components/ui";
import { useApi } from "@/lib/api";
import { money, num, pct } from "@/lib/format";

interface Overview {
  kpis: Record<string, number | string>;
  series: {
    demand_weekly: { x: string[]; y: number[] };
    on_time_weekly: { x: string[]; y: number[] };
    cost_weekly: { x: string[]; [k: string]: string[] | number[] };
  };
  top_risk_suppliers: { supplier_id: string; name: string; score: number; band: string }[];
  disruptions: { id: string; kind: string; region: string; affected_entity_id: string | null; severity: number; start_date: string; end_date: string; flagged_untrusted: number }[];
  map: {
    warehouses: { id: string; name: string; region: string; lat: number; lon: number; capacity_units: number; on_hand: number; below_safety: number }[];
    suppliers: { id: string; name: string; lat: number; lon: number; region: string; score: number; band: string }[];
  };
}

export default function OverviewPage() {
  const s = useApi<Overview>("/overview");
  return (
    <>
      <PageHeader title="Executive overview"
        subtitle="Health of the (synthetic) global supply network: service, exposure, risk and open work. Every figure is computed live by the API from the ingested data." />
      <Async state={s}>{(d) => <Body d={d} />}</Async>
    </>
  );
}

function Body({ d }: { d: Overview }) {
  const k = d.kpis;
  const demand = useMemo(() => ({
    tooltip: { trigger: "axis" as const },
    xAxis: { type: "category" as const, data: d.series.demand_weekly.x, ...axis },
    yAxis: { type: "value" as const, ...axis },
    series: [{ type: "line" as const, name: "Units", data: d.series.demand_weekly.y, showSymbol: false, lineStyle: { width: 1.5 }, areaStyle: { opacity: 0.08 } }],
  }), [d]);
  const onTime = useMemo(() => ({
    tooltip: { trigger: "axis" as const, valueFormatter: (v: unknown) => pct(v) },
    xAxis: { type: "category" as const, data: d.series.on_time_weekly.x, ...axis },
    yAxis: { type: "value" as const, min: 0.4, max: 1, ...axis, axisLabel: { ...axis.axisLabel, formatter: (v: number) => `${Math.round(v * 100)}%` } },
    series: [{ type: "line" as const, name: "On-time", data: d.series.on_time_weekly.y, showSymbol: false, lineStyle: { width: 1.5, color: C.good }, itemStyle: { color: C.good } }],
  }), [d]);
  const costKeys = Object.keys(d.series.cost_weekly).filter((x) => x !== "x");
  const cost = useMemo(() => ({
    tooltip: { trigger: "axis" as const, valueFormatter: (v: unknown) => money(v) },
    legend: {},
    xAxis: { type: "category" as const, data: d.series.cost_weekly.x as string[], ...axis },
    yAxis: { type: "value" as const, ...axis, axisLabel: { ...axis.axisLabel, formatter: (v: number) => money(v, true) } },
    series: costKeys.map((c) => ({ type: "bar" as const, stack: "c", name: c, data: d.series.cost_weekly[c] as number[], barWidth: "70%" })),
  }), [d, costKeys]);
  const map = useMemo(() => ({
    tooltip: { formatter: (p: { data: { name: string; value: number[]; extra: string } }) => `${p.data.name}<br/>${p.data.extra}` },
    legend: {},
    grid: { left: 8, right: 8, top: 24, bottom: 8 },
    xAxis: { type: "value" as const, min: -130, max: 150, show: false },
    yAxis: { type: "value" as const, min: -45, max: 65, show: false },
    series: [
      { type: "scatter" as const, name: "Suppliers (size = risk)", data: d.map.suppliers.map((x) => ({ name: `${x.id} ${x.name}`, value: [x.lon, x.lat], extra: `risk ${num(x.score, 1)} (${x.band})`, symbolSize: 5 + x.score / 8, itemStyle: { color: x.band === "high" ? C.bad : x.band === "medium" ? C.warn : C.muted } })) },
      { type: "scatter" as const, name: "Warehouses", symbol: "rect", data: d.map.warehouses.map((w) => ({ name: `${w.id} ${w.name}`, value: [w.lon, w.lat], extra: `on hand ${num(w.on_hand)} / cap ${num(w.capacity_units)} · ${w.below_safety} SKUs below safety`, symbolSize: 11, itemStyle: { color: C.accent } })) },
    ],
  }), [d]);
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-6">
        <Stat label="Revenue (28d)" value={money(k.revenue_28d, true)} sub="fulfilled customer orders" />
        <Stat label="On-time (90d)" value={pct(k.on_time_rate_90d)} tone={Number(k.on_time_rate_90d) < 0.8 ? "amber" : "green"} sub="delivered shipments" />
        <Stat label="Open PO value" value={money(k.open_po_value, true)} sub={`${num(k.shipments_in_transit)} in transit · ${num(k.shipments_planned)} planned`} />
        <Stat label="Below safety stock" value={num(k.skus_below_safety)} tone="amber" sub={`${num(k.stocked_out_positions)} positions at zero`} />
        <Stat label="High-risk suppliers" value={num(k.high_risk_suppliers)} tone="red" sub={`${num(k.active_disruptions)} active disruptions`} />
        <Stat label="Pending decisions" value={num(k.pending_decisions)} sub={`${num(k.anomalies_30d)} anomalies (30d)`} />
      </div>

      <Panel title="Recommended workflow">
        <div className="flex flex-wrap items-center gap-2 text-[12px]">
          {[
            ["1 Detect", "/risk/", "Risk center"],
            ["2 Investigate", "/ontology/?id=SUP-012", "Supplier SUP-012 in the ontology"],
            ["3 Simulate", "/simulator/?preset=sup012", "Monte Carlo failure scenario"],
            ["4 Mitigate", "/optimization/", "Optimise transfers / allocation"],
            ["5 Resolve", "/decisions/", "Human approval queue"],
          ].map(([a, href, b], i) => (
            <span key={a} className="flex items-center gap-2">
              {i > 0 && <span className="text-muted">→</span>}
              <Link href={href} className="rounded border border-line px-2 py-1 hover:border-accent"><span className="font-medium text-fg">{a}</span> <span className="text-muted">{b}</span></Link>
            </span>
          ))}
          <Link href="/demo/" className="btn btn-sm btn-primary ml-auto">Open guided demo</Link>
        </div>
      </Panel>

      <div className="grid gap-3 xl:grid-cols-3">
        <Panel title="Weekly demand (units)" className="xl:col-span-2"><Chart option={demand} height={220} ariaLabel="weekly demand" /></Panel>
        <Panel title="Supplier on-time rate (weekly)"><Chart option={onTime} height={220} ariaLabel="weekly on-time rate" /></Panel>
      </div>
      <div className="grid gap-3 xl:grid-cols-3">
        <Panel title="Network (longitude / latitude)" className="xl:col-span-2"><Chart option={map} height={300} ariaLabel="network map" /></Panel>
        <Panel title="Highest supplier risk" right={<Link className="text-accent" href="/risk/">all →</Link>} pad={false}>
          <DataTable rows={d.top_risk_suppliers} dense columns={[
            { key: "supplier_id", label: "Supplier", render: (r) => <EntityLink id={r.supplier_id} /> },
            { key: "name", label: "Name" },
            { key: "score", label: "Score", align: "right", render: (r) => num(r.score, 1) },
            { key: "band", label: "Band", render: (r) => <Badge tone={statusTone(r.band)}>{r.band}</Badge> },
          ]} />
        </Panel>
      </div>
      <div className="grid gap-3 xl:grid-cols-3">
        <Panel title="Operational cost by category (weekly)" className="xl:col-span-2"><Chart option={cost} height={220} ariaLabel="weekly cost" /></Panel>
        <Panel title="Active disruptions" pad={false}>
          <DataTable rows={d.disruptions} dense empty="No active disruptions" columns={[
            { key: "id", label: "ID", render: (r) => <EntityLink id={r.id} /> },
            { key: "kind", label: "Kind", render: (r) => <span>{r.kind.replace(/_/g, " ")} {r.flagged_untrusted ? <Badge tone="red" title="Free text contains instruction-like content; treated as untrusted data">untrusted text</Badge> : null}</span> },
            { key: "region", label: "Region" },
            { key: "severity", label: "Sev.", align: "right", render: (r) => num(r.severity, 2) },
            { key: "end_date", label: "Until", render: (r) => <span className="num">{r.end_date}</span> },
          ]} />
        </Panel>
      </div>
    </div>
  );
}
