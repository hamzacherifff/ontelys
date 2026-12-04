"use client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
import { EntitySearch } from "@/components/EntitySearch";
import { GEdge, GNode, GraphView } from "@/components/GraphView";
import { Async, Badge, DataTable, EntityLink, ErrorBox, Loading, Note, PageHeader, Panel } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { num } from "@/lib/format";

interface PathRes { path: { id: string; type: string; label: string; via?: string }[] }
interface Critical { betweenness: { id: string; type: string; label: string; betweenness: number; degree: number }[]; dependencies: { single_sourced_products: string[]; suppliers_with_sole_source_products: Record<string, number> } }

export default function GraphPage() {
  return <Suspense fallback={<Loading />}><GraphInner /></Suspense>;
}

function GraphInner() {
  const params = useSearchParams();
  const router = useRouter();
  const focus = params.get("focus");
  const [depth, setDepth] = useState(1);
  const [sel, setSel] = useState<string | null>(null);
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const [path, setPath] = useState<PathRes | null>(null);
  const [pathErr, setPathErr] = useState<string | null>(null);
  const g = useApi<{ nodes: GNode[]; edges: GEdge[] }>(focus ? `/ontology/entities/${encodeURIComponent(focus)}/graph?depth=${depth}` : "/ontology/graph");
  const crit = useApi<Critical>("/ontology/critical");
  const highlight = useMemo(() => new Set(path?.path.map((p) => p.id) ?? []), [path]);

  const findPath = async () => {
    setPathErr(null);
    setPath(null);
    try { setPath(await api<PathRes>(`/ontology/path?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`)); }
    catch (e) { setPathErr((e as Error).message); }
  };
  const selNode = g.data?.nodes.find((n) => n.id === sel);
  const pathInView = path && path.path.every((p) => g.data?.nodes.some((n) => n.id === p.id));

  return (
    <>
      <PageHeader title="Knowledge graph"
        subtitle="The ontology as a NetworkX multigraph (suppliers, warehouses, products, customers, orders, shipments, disruptions). Explore neighbourhoods, find connecting paths and identify structurally critical nodes."
        actions={<EntitySearch placeholder="Focus on an entity..." onPick={(x) => { setSel(null); router.push(`/graph/?focus=${encodeURIComponent(x)}`); }} />} />
      <div className="grid gap-3 xl:grid-cols-[1fr_330px]">
        <Panel title={focus ? `Neighbourhood of ${focus}` : "Core network (suppliers, warehouses, products, disruptions + customers)"} right={<>
          {focus && <>
            <label className="flex items-center gap-1 text-muted">depth
              <select className="input" value={depth} onChange={(e) => setDepth(Number(e.target.value))}>{[1, 2, 3].map((d) => <option key={d}>{d}</option>)}</select>
            </label>
            <button className="btn btn-sm" onClick={() => router.push("/graph/")}>Show full network</button>
          </>}
          {g.data && <span className="num text-muted">{g.data.nodes.length} nodes · {g.data.edges.length} edges</span>}
        </>}>
          <Async state={g}>{(d) => <GraphView nodes={d.nodes} edges={d.edges} focus={focus} highlight={pathInView ? highlight : undefined} onSelect={setSel} height={600} showLabels={d.nodes.length < 120} />}</Async>
          <p className="mt-1 text-[11px] text-muted">Drag to pan, scroll to zoom, click a node for details, click legend entries to hide types. Node size ∝ degree.</p>
        </Panel>
        <div className="space-y-3">
          <Panel title="Selected node">
            {selNode ? (
              <div className="space-y-2 text-[12px]">
                <div className="flex items-center gap-2"><span className="mono font-semibold">{selNode.id}</span><Badge>{selNode.type}</Badge></div>
                <div className="text-muted">{selNode.label}</div>
                <div className="num text-muted">degree {selNode.degree ?? "-"}{selNode.hop !== undefined ? ` · hop ${selNode.hop}` : ""}</div>
                <div className="flex gap-2">
                  <Link className="btn btn-sm" href={`/ontology/?id=${selNode.id}`}>Open object</Link>
                  <button className="btn btn-sm" onClick={() => router.push(`/graph/?focus=${selNode.id}`)}>Focus here</button>
                  <button className="btn btn-sm" onClick={() => (a ? setB(selNode.id) : setA(selNode.id))}>Use in path</button>
                </div>
              </div>
            ) : <span className="text-xs text-muted">Click a node.</span>}
          </Panel>
          <Panel title="Path finder (shortest, undirected)">
            <div className="space-y-2">
              <input className="input w-full mono" value={a} placeholder="from, e.g. SUP-012" aria-label="Path source" onChange={(e) => setA(e.target.value.toUpperCase())} />
              <input className="input w-full mono" value={b} placeholder="to, e.g. CUS-0001" aria-label="Path target" onChange={(e) => setB(e.target.value.toUpperCase())} />
              <div className="flex gap-2">
                <button className="btn btn-primary btn-sm" disabled={!a || !b} onClick={findPath}>Find path</button>
                <button className="btn btn-sm" onClick={() => { setA(""); setB(""); setPath(null); setPathErr(null); }}>Reset</button>
              </div>
              {pathErr && <ErrorBox error={pathErr} />}
              {path && (
                <ol className="space-y-1 text-[12px]">
                  {path.path.map((p, i) => (
                    <li key={p.id}>{i > 0 && <span className="mr-1 text-muted">↳ {p.via}</span>}<EntityLink id={p.id} /> <span className="text-muted">{p.label}</span></li>
                  ))}
                </ol>
              )}
              {path && !pathInView && <Note>Path nodes are outside the current view. <button className="text-accent" onClick={() => router.push(`/graph/?focus=${path.path[0].id}`)}>Focus on {path.path[0].id}</button> with depth {Math.min(3, path.path.length - 1)} to see it highlighted.</Note>}
            </div>
          </Panel>
          <Panel title="Critical nodes (betweenness centrality)" pad={false}>
            <Async state={crit}>{(c) => (
              <>
                <DataTable rows={c.betweenness} dense maxHeight={260} columns={[
                  { key: "id", label: "Node", render: (r) => <EntityLink id={r.id} /> },
                  { key: "type", label: "Type" },
                  { key: "betweenness", label: "Betw.", align: "right", render: (r) => num(r.betweenness, 4) },
                  { key: "degree", label: "Deg.", align: "right" },
                ]} />
                <div className="border-t border-line p-3 text-[12px]">
                  <div className="mb-1 text-muted">Sole-sourced products ({c.dependencies.single_sourced_products.length})</div>
                  <div className="flex flex-wrap gap-1">{c.dependencies.single_sourced_products.map((p) => <EntityLink key={p} id={p} />)}</div>
                  <div className="mb-1 mt-2 text-muted">Suppliers holding sole-source products</div>
                  <div className="flex flex-wrap gap-2">{Object.entries(c.dependencies.suppliers_with_sole_source_products).map(([s, n]) => <span key={s}><EntityLink id={s} /> <span className="num text-muted">×{n}</span></span>)}</div>
                </div>
              </>
            )}</Async>
          </Panel>
        </div>
      </div>
    </>
  );
}
