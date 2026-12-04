"use client";
import { useMemo, useState } from "react";
import { axis, C, Chart } from "@/components/Chart";
import { Async, Badge, DataTable, EntityLink, Note, PageHeader, Panel, Stat, Tabs, statusTone } from "@/components/ui";
import { useApi } from "@/lib/api";
import { num, pct } from "@/lib/format";
import { useRefs } from "@/lib/refs";

interface Ship { id: string; origin_id: string; destination_id: string; product_id: string; quantity: number; mode: string; carrier: string; status: string; planned_departure: string; planned_arrival: string; p_late: number; extra: { drivers: { feature: string; value: number | string; contribution: number }[]; late_flag: boolean } }
interface Pos { warehouse_id: string; product_id: string; on_hand: number; safety_stock: number; daily: number; fc_daily: number; inbound_14d: number; days_of_cover: number; projected_14d: number; below_safety: boolean }
interface Anom { id: number; detector: string; entity_id: string; date: string; score: number; detail: Record<string, unknown> }

export default function OperationsPage() {
  const [tab, setTab] = useState<"shipments" | "inventory" | "anomalies">("shipments");
  return (
    <>
      <PageHeader title="Operations dashboard"
        subtitle="Live operational picture: open shipments scored by the delay classifier, inventory positions projected 14 days ahead using the demand forecast, and anomalies flagged by the detectors." />
      <Tabs value={tab} onChange={setTab} tabs={[{ key: "shipments", label: "Shipments at risk" }, { key: "inventory", label: "Inventory positions" }, { key: "anomalies", label: "Anomalies" }]} />
      {tab === "shipments" && <Shipments />}
      {tab === "inventory" && <Inventory />}
      {tab === "anomalies" && <Anomalies />}
    </>
  );
}

function Shipments() {
  const s = useApi<Ship[]>("/ml/shipments?limit=500");
  const [sel, setSel] = useState<Ship | null>(null);
  const [mode, setMode] = useState("");
  return <Async state={s}>{(rows) => {
    const view = rows.filter((r) => !mode || r.mode === mode);
    const flagged = rows.filter((r) => r.extra?.late_flag);
    const hist = new Array(10).fill(0);
    rows.forEach((r) => { hist[Math.min(9, Math.floor(r.p_late * 10))]++; });
    const cur = sel ?? view[0];
    return (
      <div className="space-y-3">
        <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
          <Stat label="Open shipments scored" value={num(rows.length)} />
          <Stat label="Flagged late (p ≥ threshold)" value={num(flagged.length)} tone="amber" sub={`threshold chosen on calibration set`} />
          <Stat label="Expected late (Σp)" value={num(rows.reduce((a, r) => a + r.p_late, 0), 1)} sub="sum of calibrated probabilities" />
          <Stat label="Units on flagged shipments" value={num(flagged.reduce((a, r) => a + r.quantity, 0))} />
        </div>
        <div className="grid gap-3 xl:grid-cols-3">
          <Panel title="Open shipments by delay probability" className="xl:col-span-2" pad={false} right={
            <select className="input" value={mode} onChange={(e) => setMode(e.target.value)} aria-label="Transport mode">
              <option value="">all modes</option>{["sea", "air", "road", "rail"].map((m) => <option key={m}>{m}</option>)}
            </select>}>
            <DataTable rows={view} dense maxHeight={520} initialSort={{ key: "p_late", dir: "desc" }} onRowClick={setSel} rowKey={(r) => r.id} columns={[
              { key: "id", label: "Shipment", render: (r) => <EntityLink id={r.id} /> },
              { key: "origin_id", label: "From", render: (r) => <EntityLink id={r.origin_id} /> },
              { key: "destination_id", label: "To", render: (r) => <EntityLink id={r.destination_id} /> },
              { key: "product_id", label: "Product", render: (r) => <EntityLink id={r.product_id} /> },
              { key: "quantity", label: "Qty", align: "right", render: (r) => num(r.quantity) },
              { key: "mode", label: "Mode" },
              { key: "status", label: "Status", render: (r) => <Badge tone={statusTone(r.status)}>{r.status}</Badge> },
              { key: "planned_arrival", label: "ETA (plan)", render: (r) => <span className="num">{r.planned_arrival}</span> },
              { key: "p_late", label: "P(late)", align: "right", render: (r) => <span className={r.p_late >= 0.6 ? "text-bad" : r.p_late >= 0.35 ? "text-warn" : ""}>{pct(r.p_late, 0)}</span> },
            ]} />
          </Panel>
          <div className="space-y-3">
            <Panel title="Distribution of P(late)">
              <Chart height={150} option={{
                grid: { left: 36, right: 8, top: 10, bottom: 24 },
                tooltip: { trigger: "axis" },
                xAxis: { type: "category", data: hist.map((_, i) => `${i * 10}%`), ...axis },
                yAxis: { type: "value", ...axis },
                series: [{ type: "bar", data: hist, itemStyle: { color: C.warn } }],
              }} />
            </Panel>
            {cur && (
              <Panel title={`Why ${cur.id}? (TreeSHAP contributions, log-odds)`}>
                <div className="mb-2 text-[12px] text-muted">P(late) = <span className="num text-fg">{pct(cur.p_late, 1)}</span> · {cur.carrier} · {cur.mode}</div>
                <Chart height={170} option={{
                  grid: { left: 130, right: 16, top: 6, bottom: 20 },
                  xAxis: { type: "value", ...axis },
                  yAxis: { type: "category", data: cur.extra.drivers.map((d) => `${d.feature}=${typeof d.value === "number" ? num(d.value, 2) : d.value}`).reverse(), ...axis },
                  series: [{ type: "bar", data: cur.extra.drivers.map((d) => ({ value: d.contribution, itemStyle: { color: d.contribution > 0 ? C.bad : C.good } })).reverse() }],
                }} />
                <p className="mt-1 text-[11px] text-muted">Positive values push towards &quot;late&quot;. Contributions are on the uncalibrated model&apos;s log-odds scale; the displayed probability is after isotonic calibration.</p>
              </Panel>
            )}
          </div>
        </div>
      </div>
    );
  }}</Async>;
}

function Inventory() {
  const whs = useRefs("Warehouse");
  const [wh, setWh] = useState("");
  const s = useApi<{ definition: string; ranking: string; positions: Pos[] }>(`/risk/inventory?limit=150${wh ? `&warehouse_id=${wh}` : ""}`);
  return (
    <Panel title="Positions ranked by projected 14-day balance" pad={false} right={
      <select className="input" value={wh} onChange={(e) => setWh(e.target.value)} aria-label="Warehouse">
        <option value="">all warehouses</option>{whs.map((w) => <option key={w.id} value={w.id}>{w.id} · {w.name}</option>)}
      </select>}>
      <Async state={s}>{(d) => (
        <>
          <div className="px-3 py-2"><Note>{d.definition}. {d.ranking}.</Note></div>
          <DataTable rows={d.positions} dense maxHeight={560} initialSort={{ key: "projected_14d", dir: "asc" }} columns={[
            { key: "warehouse_id", label: "Warehouse", render: (r) => <EntityLink id={r.warehouse_id} /> },
            { key: "product_id", label: "Product", render: (r) => <EntityLink id={r.product_id} /> },
            { key: "on_hand", label: "On hand", align: "right", render: (r) => num(r.on_hand) },
            { key: "safety_stock", label: "Safety", align: "right", render: (r) => num(r.safety_stock) },
            { key: "daily", label: "Hist. daily", align: "right", render: (r) => num(r.daily, 1) },
            { key: "fc_daily", label: "Fcst daily", align: "right", render: (r) => num(r.fc_daily, 1) },
            { key: "inbound_14d", label: "Inbound 14d", align: "right", render: (r) => num(r.inbound_14d) },
            { key: "days_of_cover", label: "Days cover", align: "right", render: (r) => <span className={r.days_of_cover < 7 ? "text-bad" : r.days_of_cover < 14 ? "text-warn" : ""}>{num(r.days_of_cover, 1)}</span> },
            { key: "projected_14d", label: "Proj. 14d", align: "right", render: (r) => <span className={r.projected_14d < 0 ? "text-bad" : ""}>{num(r.projected_14d)}</span> },
            { key: "below_safety", label: "", render: (r) => r.below_safety ? <Badge tone="amber">below safety</Badge> : null },
          ]} />
        </>
      )}</Async>
    </Panel>
  );
}

function Anomalies() {
  const [det, setDet] = useState<"cost" | "inventory" | "supplier">("cost");
  const s = useApi<Anom[]>(`/ml/anomalies?detector=${det}&limit=300`);
  const byMonth = useMemo(() => {
    const m = new Map<string, number>();
    (s.data ?? []).forEach((a) => m.set(a.date.slice(0, 7), (m.get(a.date.slice(0, 7)) ?? 0) + 1));
    return [...m.entries()].sort();
  }, [s.data]);
  return (
    <div className="space-y-3">
      <div className="flex gap-2">{(["cost", "inventory", "supplier"] as const).map((d) => <button key={d} className={`btn ${det === d ? "btn-primary" : ""}`} onClick={() => setDet(d)}>{d}</button>)}</div>
      <Async state={s}>{(rows) => (
        <div className="grid gap-3 xl:grid-cols-3">
          <Panel title={`${rows.length} ${det} anomalies (Isolation Forest)`} className="xl:col-span-2" pad={false}>
            <DataTable rows={rows} dense maxHeight={520} initialSort={{ key: "score", dir: "desc" }} columns={[
              { key: "entity_id", label: "Entity", render: (r) => <span className="flex gap-1">{r.entity_id.split("|").map((x) => <EntityLink key={x} id={x} />)}</span> },
              { key: "date", label: "Date", render: (r) => <span className="num">{r.date}</span> },
              { key: "score", label: "Score", align: "right", render: (r) => num(r.score, 3) },
              { key: "detail", label: "Evidence", render: (r) => <span className="mono text-[11px] text-muted">{Object.entries(r.detail).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`).join("  ").slice(0, 160)}</span> },
            ]} />
          </Panel>
          <Panel title="Flags per month">
            <Chart height={240} option={{
              grid: { left: 32, right: 8, top: 10, bottom: 40 },
              tooltip: { trigger: "axis" },
              xAxis: { type: "category", data: byMonth.map((x) => x[0]), ...axis, axisLabel: { ...axis.axisLabel, rotate: 45 } },
              yAxis: { type: "value", ...axis },
              series: [{ type: "bar", data: byMonth.map((x) => x[1]), itemStyle: { color: C.violet } }],
            }} />
            <p className="mt-2 text-[11px] text-muted">Evaluation against the generator&apos;s injected anomalies (and against a robust z-score baseline) is on the Model monitoring page.</p>
          </Panel>
        </div>
      )}</Async>
    </div>
  );
}
