"use client";
import Link from "next/link";
import { useMemo, useState } from "react";
import { axis, Chart, PALETTE } from "@/components/Chart";
import { RecordTable } from "@/components/RecordTable";
import { Async, Badge, DataTable, EntityLink, KV, Note, PageHeader, Panel, Stat, statusTone } from "@/components/ui";
import { useApi } from "@/lib/api";
import { money, num, pct } from "@/lib/format";

interface Comp { value: number; weight: number; points: number }
interface Risk { supplier_id: string; name: string; country: string; region: string; score: number; band: string; components: { components: Record<string, Comp>; raw: Record<string, number> }; computed_at: string; weights: Record<string, number> }

const LABELS: Record<string, string> = {
  reliability: "Reliability (late rate 180d)", delay_severity: "Delay severity", trend: "Deteriorating trend",
  concentration: "Sourcing concentration", exposure: "Open PO exposure", active_disruption: "Active disruption", predicted_delay: "Predicted delay (model)",
};

export default function RiskPage() {
  const s = useApi<Risk[]>("/risk/suppliers");
  const dis = useApi<{ rows: Record<string, unknown>[] }>("/ontology/objects/Disruption?limit=100");
  const [sel, setSel] = useState<string | null>(null);
  return (
    <>
      <PageHeader title="Risk center"
        subtitle="Explainable supplier risk: a transparent weighted scorecard (0-100) combining observed reliability, its trend, the delay model's forward-looking probability, sourcing concentration, financial exposure and active disruptions. Every point is attributable to a component." />
      <Async state={s}>{(rows) => <Body rows={rows} sel={sel ?? rows[0]?.supplier_id} setSel={setSel} />}</Async>
      <div className="mt-3">
        <Panel title="Disruption log (external feed, untrusted free text flagged)" pad={false}>
          <Async state={dis}>{(d) => <RecordTable rows={[...d.rows].sort((a, b) => String(b.start_date).localeCompare(String(a.start_date)))} hide={["lat", "lon"]} maxHeight={320} />}</Async>
        </Panel>
      </div>
    </>
  );
}

function Body({ rows, sel, setSel }: { rows: Risk[]; sel: string; setSel: (s: string) => void }) {
  const keys = Object.keys(rows[0]?.components.components ?? {});
  const cur = rows.find((r) => r.supplier_id === sel) ?? rows[0];
  const stack = useMemo(() => ({
    tooltip: { trigger: "axis" as const, axisPointer: { type: "shadow" as const } },
    legend: { type: "scroll" as const, left: 0, right: 0 },
    grid: { left: 64, right: 12, top: 30, bottom: 24 },
    xAxis: { type: "value" as const, max: 100, ...axis },
    yAxis: { type: "category" as const, data: rows.slice(0, 15).map((r) => r.supplier_id).reverse(), ...axis },
    series: keys.map((k, i) => ({
      type: "bar" as const, stack: "s", name: LABELS[k] ?? k, itemStyle: { color: PALETTE[i % PALETTE.length] },
      data: rows.slice(0, 15).map((r) => r.components.components[k].points).reverse(),
    })),
  }), [rows, keys]);
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <Stat label="High risk (≥ 50)" value={rows.filter((r) => r.band === "high").length} tone="red" />
        <Stat label="Medium (30-50)" value={rows.filter((r) => r.band === "medium").length} tone="amber" />
        <Stat label="Low (< 30)" value={rows.filter((r) => r.band === "low").length} tone="green" />
        <Stat label="Open PO value at high-risk suppliers" value={money(rows.filter((r) => r.band === "high").reduce((a, r) => a + (r.components.raw.open_po_value ?? 0), 0), true)} />
      </div>
      <div className="grid gap-3 xl:grid-cols-5">
        <Panel title="Score decomposition (top 15, click a bar)" className="xl:col-span-3">
          <Chart option={stack} height={420} ariaLabel="risk decomposition" onClick={(p) => setSel(String(p.name))} />
        </Panel>
        <Panel title={`${cur.supplier_id} · ${cur.name}`} className="xl:col-span-2" right={<Badge tone={statusTone(cur.band)}>{cur.band} · {num(cur.score, 1)}</Badge>}>
          <DataTable rows={Object.entries(cur.components.components).map(([k, v]) => ({ k, ...v }))} dense columns={[
            { key: "k", label: "Component", render: (r) => LABELS[r.k] ?? r.k },
            { key: "value", label: "Normalised", align: "right", render: (r) => num(r.value, 3) },
            { key: "weight", label: "Weight", align: "right", render: (r) => pct(r.weight, 0) },
            { key: "points", label: "Points", align: "right", render: (r) => <span className="text-fg">{num(r.points, 1)}</span> },
          ]} />
          <div className="mt-3"><KV items={[
            ["Late rate 180d", pct(cur.components.raw.late_rate_180d)], ["Shipments 180d", num(cur.components.raw.shipments_180d)],
            ["Mean delay when late", `${num(cur.components.raw.mean_delay_when_late, 1)} d`], ["Late-rate change", `${num(cur.components.raw.late_rate_change_pp, 1)} pp`],
            ["Dominant share of its products", pct(cur.components.raw.dominant_share_of_products)], ["Sole-source products", num(cur.components.raw.sole_source_products)],
            ["Open PO value", money(cur.components.raw.open_po_value)], ["Active disruption severity", num(cur.components.raw.active_disruption_severity, 2)],
            ["Mean predicted P(late)", pct(cur.components.raw.mean_predicted_delay_prob)],
          ]} /></div>
          <div className="mt-3 flex flex-wrap gap-2">
            <Link className="btn btn-sm" href={`/ontology/?id=${cur.supplier_id}`}>Investigate</Link>
            <Link className="btn btn-sm btn-primary" href={`/simulator/?supplier=${cur.supplier_id}`}>Simulate failure</Link>
            <Link className="btn btn-sm" href={`/optimization/?tab=allocation&supplier=${cur.supplier_id}`}>Re-allocate</Link>
          </div>
        </Panel>
      </div>
      <Panel title="All suppliers" pad={false}>
        <DataTable rows={rows} dense maxHeight={420} onRowClick={(r) => setSel(r.supplier_id)} initialSort={{ key: "score", dir: "desc" }} columns={[
          { key: "supplier_id", label: "Supplier", render: (r) => <EntityLink id={r.supplier_id} /> },
          { key: "name", label: "Name" }, { key: "country", label: "Country" }, { key: "region", label: "Region" },
          { key: "late", label: "Late 180d", align: "right", sort: (r) => r.components.raw.late_rate_180d, render: (r) => pct(r.components.raw.late_rate_180d) },
          { key: "pd", label: "Pred. P(late)", align: "right", sort: (r) => r.components.raw.mean_predicted_delay_prob, render: (r) => pct(r.components.raw.mean_predicted_delay_prob) },
          { key: "po", label: "Open PO", align: "right", sort: (r) => r.components.raw.open_po_value, render: (r) => money(r.components.raw.open_po_value, true) },
          { key: "score", label: "Score", align: "right", render: (r) => num(r.score, 1) },
          { key: "band", label: "Band", render: (r) => <Badge tone={statusTone(r.band)}>{r.band}</Badge> },
        ]} />
      </Panel>
      <Note>Validation (synthetic data only) is on the Model monitoring page: the score is compared with the generator&apos;s hidden supplier reliability. The composite ranks <em>risk</em> (likelihood × impact), so its likelihood sub-score is the fair comparison against an unreliability ground truth.</Note>
    </div>
  );
}
