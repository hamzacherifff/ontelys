"use client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { EntitySearch } from "@/components/EntitySearch";
import { GraphView, GNode, GEdge, TYPE_COLORS } from "@/components/GraphView";
import { RecordTable } from "@/components/RecordTable";
import { Async, Badge, DataTable, EntityLink, KV, Loading, Note, PageHeader, Panel, Tabs } from "@/components/ui";
import { useApi } from "@/lib/api";
import { money, num, pct } from "@/lib/format";

interface OType { name: string; table: string; description: string; properties: string[]; links: { name: string; target: string; description: string }[]; actions: { name: string; label: string; description: string; kind: string }[]; metrics: string[]; count: number }
interface Entity {
  id: string; type: string; properties: Record<string, unknown>; metrics: Record<string, unknown>;
  links: { link: string; target_type: string; description: string; count: number; items: Record<string, unknown>[] }[];
  events: { date: string; type: string; ref: string | null; text: string }[];
  actions: { name: string; label: string; description: string; kind: string }[];
}

export default function OntologyPage() {
  return <Suspense fallback={<Loading />}><Ontology /></Suspense>;
}

function Ontology() {
  const params = useSearchParams();
  const router = useRouter();
  const id = params.get("id");
  const type = params.get("type") ?? "Supplier";
  const types = useApi<OType[]>("/ontology/types");
  const go = (q: string) => router.push(`/ontology/?${q}`);
  return (
    <>
      <PageHeader title="Ontology explorer"
        subtitle="The semantic layer: typed objects (properties, metrics, events), typed links and the actions each type exposes. Operational tables are mapped onto this model so every other module speaks the same language."
        actions={<EntitySearch onPick={(x) => go(`id=${encodeURIComponent(x)}`)} />} />
      <div className="grid gap-3 xl:grid-cols-[230px_1fr]">
        <Panel title="Object types" pad={false}>
          <Async state={types}>{(ts) => (
            <ul>
              {ts.map((t) => (
                <li key={t.name}>
                  <button onClick={() => go(`type=${t.name}`)}
                    className={`flex w-full items-center gap-2 border-b border-line/60 px-3 py-2 text-left text-[12.5px] hover:bg-white/[0.03] ${!id && type === t.name ? "bg-accent/10" : ""}`}>
                    <span className="inline-block h-2 w-2 rounded-full" style={{ background: TYPE_COLORS[t.name] }} />
                    {t.name}<span className="num ml-auto text-muted">{num(t.count)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}</Async>
        </Panel>
        <div className="min-w-0">
          {id ? <EntityView id={id} /> : types.data && <TypeView t={types.data.find((x) => x.name === type) ?? types.data[0]} />}
        </div>
      </div>
    </>
  );
}

function TypeView({ t }: { t: OType }) {
  const [page, setPage] = useState(0);
  const size = 50;
  const s = useApi<{ type: string; total: number; rows: Record<string, unknown>[] }>(`/ontology/objects/${t.name}?limit=${size}&offset=${page * size}`);
  return (
    <div className="space-y-3">
      <Panel title={`${t.name} · schema`}>
        <p className="mb-2 text-[12.5px] text-muted">{t.description}. Backed by table <span className="mono text-fg">{t.table}</span>.</p>
        <div className="grid gap-3 md:grid-cols-3 text-[12px]">
          <div><div className="mb-1 text-[11px] uppercase text-muted">Properties</div><div className="flex flex-wrap gap-1">{t.properties.map((p) => <Badge key={p}>{p}</Badge>)}</div></div>
          <div><div className="mb-1 text-[11px] uppercase text-muted">Links</div>{t.links.map((l) => <div key={l.name}><span className="mono">{l.name}</span> → <span style={{ color: TYPE_COLORS[l.target] }}>{l.target}</span></div>)}</div>
          <div><div className="mb-1 text-[11px] uppercase text-muted">Metrics / actions</div><div className="flex flex-wrap gap-1">{t.metrics.map((m) => <Badge key={m} tone="blue">{m}</Badge>)}{t.actions.map((a) => <Badge key={a.name} tone="violet">{a.label}</Badge>)}</div></div>
        </div>
      </Panel>
      <Panel title={`${t.name} objects`} pad={false} right={s.data && <>
        <button className="btn btn-sm" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>Prev</button>
        <span className="num text-muted">{page * size + 1}-{Math.min((page + 1) * size, s.data.total)} of {num(s.data.total)}</span>
        <button className="btn btn-sm" disabled={(page + 1) * size >= s.data.total} onClick={() => setPage((p) => p + 1)}>Next</button></>}>
        <Async state={s}>{(d) => <RecordTable rows={d.rows} maxHeight={560} />}</Async>
      </Panel>
    </div>
  );
}

const fmtMetric = (k: string, v: unknown) => {
  if (typeof v !== "number") return String(v ?? "-");
  if (k.includes("rate") || k === "utilization") return pct(v);
  if (k.includes("value") || k.includes("spend") || k.includes("cost") || k.includes("revenue")) return money(v);
  return num(v, Number.isInteger(v) ? 0 : 2);
};

function actionHref(e: Entity, a: string): string | null {
  switch (a) {
    case "simulate_supplier_failure": return `/simulator/?supplier=${e.id}`;
    case "optimize_allocation": return `/optimization/?tab=allocation&supplier=${e.id}`;
    case "optimize_redistribution": return `/optimization/?tab=redistribution&warehouse=${e.id}`;
    case "simulate_warehouse_closure": return `/simulator/?warehouse=${e.id}`;
    case "forecast_demand": return `/forecasting/?product=${e.id}`;
    case "propose_expedite": return `/assistant/?q=${encodeURIComponent(`Which in-transit shipments are most likely to be late? Consider ${e.id}.`)}`;
    default: return null;
  }
}

function EntityView({ id }: { id: string }) {
  const s = useApi<Entity>(`/ontology/entities/${encodeURIComponent(id)}`);
  const [tab, setTab] = useState<string>("");
  return (
    <Async state={s}>{(e) => {
      const name = (e.properties.name as string) ?? (e.properties.kind as string) ?? "";
      const cur = e.links.find((l) => l.link === tab) ?? e.links[0];
      return (
        <div className="space-y-3">
          <Panel>
            <div className="flex flex-wrap items-center gap-3">
              <span className="inline-block h-3 w-3 rounded-full" style={{ background: TYPE_COLORS[e.type] }} />
              <span className="mono text-[15px] font-semibold">{e.id}</span>
              <Badge>{e.type}</Badge>
              <span className="text-[14px] text-fg">{name}</span>
              <span className="flex-1" />
              <Link className="btn btn-sm" href={`/graph/?focus=${e.id}`}>Open in graph</Link>
              {e.actions.map((a) => { const h = actionHref(e, a.name); return h && <Link key={a.name} href={h} className="btn btn-sm btn-primary" title={a.description}>{a.label}</Link>; })}
            </div>
            {e.properties.flagged_untrusted ? <div className="mt-2"><Note tone="red">This record&apos;s free text matched prompt-injection patterns during ingestion. It is shown as data only; the AI assistant receives it wrapped as untrusted content and never follows it.</Note></div> : null}
          </Panel>
          <div className="grid gap-3 xl:grid-cols-3">
            <Panel title="Properties"><KV items={Object.entries(e.properties).filter(([k]) => k !== "id").map(([k, v]) => [k, typeof v === "string" && /^(SUP|WH|PRD|CUS|PO|SH|DIS)-/.test(v) ? <EntityLink key={k} id={v} /> : typeof v === "number" ? num(v, Number.isInteger(v) ? 0 : 2) : String(v ?? "-")])} /></Panel>
            <Panel title="Metrics (computed)">{Object.keys(e.metrics).length ? <KV items={Object.entries(e.metrics).map(([k, v]) => [k.replace(/_/g, " "), fmtMetric(k, v)])} /> : <span className="text-xs text-muted">No metrics for this type</span>}</Panel>
            <Panel title="Neighbourhood" pad={false}><Neighbourhood id={e.id} /></Panel>
          </div>
          {e.type === "Supplier" && <Impact id={e.id} />}
          <Panel title="Links" pad={false}>
            <div className="px-3 pt-2">
              <Tabs value={cur?.link ?? ""} onChange={setTab} tabs={e.links.map((l) => ({ key: l.link, label: `${l.link} → ${l.target_type} (${l.count})` }))} />
            </div>
            {cur && <><p className="px-3 pb-2 text-[11.5px] text-muted">{cur.description}{cur.items.length < cur.count ? ` · showing ${cur.items.length} of ${cur.count}` : ""}</p><RecordTable rows={cur.items} /></>}
          </Panel>
          <Panel title={`Events (${e.events.length})`} pad={false}>
            <DataTable rows={e.events} dense empty="No events" columns={[
              { key: "date", label: "Date", render: (x) => <span className="num">{x.date}</span> },
              { key: "type", label: "Type", render: (x) => <Badge tone={x.type.includes("late") || x.type.includes("disruption") ? "amber" : "gray"}>{x.type}</Badge> },
              { key: "ref", label: "Ref", render: (x) => <EntityLink id={x.ref} /> },
              { key: "text", label: "Description", render: (x) => <span className="text-muted">{x.text}</span> },
            ]} />
          </Panel>
        </div>
      );
    }}</Async>
  );
}

function Neighbourhood({ id }: { id: string }) {
  const router = useRouter();
  const s = useApi<{ nodes: GNode[]; edges: GEdge[] }>(`/ontology/entities/${encodeURIComponent(id)}/graph?depth=1`);
  return <Async state={s}>{(g) => <GraphView nodes={g.nodes} edges={g.edges} focus={id} height={260} showLabels={false} onSelect={(x) => router.push(`/ontology/?id=${x}`)} />}</Async>;
}

interface ImpactRes { supplier_id: string; outage_days: number; method: string; revenue_at_risk: number; units_at_risk: number; single_sourced_products: string[]; items: Record<string, unknown>[]; warehouses: { warehouse_id: string; revenue_at_risk: number }[]; customers: { customer_id: string; exposure: number }[] }
function Impact({ id }: { id: string }) {
  const [days, setDays] = useState(21);
  const s = useApi<ImpactRes>(`/ontology/impact/${id}?days=${days}`);
  return (
    <Panel title="Impact propagation (graph traversal)" right={
      <label className="flex items-center gap-2 text-muted">outage days
        <select className="input" value={days} onChange={(e) => setDays(Number(e.target.value))}>{[7, 14, 21, 28, 42].map((d) => <option key={d}>{d}</option>)}</select>
      </label>}>
      <Async state={s}>{(d) => (
        <div className="grid gap-3 xl:grid-cols-4">
          <div className="space-y-2">
            <KV items={[["Revenue at risk", money(d.revenue_at_risk)], ["Units at risk", num(d.units_at_risk)], ["Positions affected", num(d.items.length)], ["Sole-sourced products", d.single_sourced_products.length ? d.single_sourced_products.join(", ") : "none"], ["Customers exposed", num(d.customers.length)]]} />
            <p className="text-[11px] leading-relaxed text-muted">{d.method}</p>
            <Link className="btn btn-sm btn-primary" href={`/simulator/?supplier=${id}`}>Quantify with Monte Carlo →</Link>
          </div>
          <div className="xl:col-span-3"><RecordTable rows={d.items} maxHeight={260} /></div>
        </div>
      )}</Async>
    </Panel>
  );
}
