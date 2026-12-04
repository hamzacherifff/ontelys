"use client";
import { useMemo } from "react";
import { C, Chart } from "./Chart";

export const TYPE_COLORS: Record<string, string> = {
  Supplier: C.warn, Warehouse: C.accent, Product: C.teal, Customer: C.violet,
  PurchaseOrder: "#7d8590", Shipment: "#5b6472", Disruption: C.bad,
};
export interface GNode { id: string; type: string; label: string; degree?: number; hop?: number }
export interface GEdge { source: string; target: string; rel: string; weight?: number }

export function GraphView({ nodes, edges, focus, highlight, onSelect, height = 520, showLabels = true }: {
  nodes: GNode[]; edges: GEdge[]; focus?: string | null; highlight?: Set<string>; onSelect?: (id: string) => void;
  height?: number; showLabels?: boolean;
}) {
  const option = useMemo(() => {
    const types = [...new Set(nodes.map((n) => n.type))];
    const maxDeg = Math.max(1, ...nodes.map((n) => n.degree ?? 1));
    const hl = highlight && highlight.size > 0;
    return {
      tooltip: {
        formatter: (p: { dataType: string; data: { id?: string; name?: string; type?: string; rel?: string; source?: string; target?: string } }) =>
          p.dataType === "node" ? `<b>${p.data.id}</b> · ${p.data.type}<br/>${p.data.name}` : `${p.data.source} —${p.data.rel}→ ${p.data.target}`,
      },
      legend: { data: types, selectedMode: true },
      series: [{
        type: "graph" as const, layout: "force" as const, roam: true, draggable: true,
        categories: types.map((t) => ({ name: t, itemStyle: { color: TYPE_COLORS[t] ?? C.muted } })),
        force: { repulsion: nodes.length > 100 ? 90 : 160, edgeLength: [30, 110], gravity: 0.08, friction: 0.25 },
        animation: false,
        data: nodes.map((n) => {
          const isFocus = n.id === focus;
          const dim = hl && !highlight!.has(n.id);
          return {
            id: n.id, name: n.label, type: n.type, category: types.indexOf(n.type),
            symbolSize: isFocus ? 22 : 6 + 14 * Math.sqrt((n.degree ?? 1) / maxDeg),
            itemStyle: { opacity: dim ? 0.18 : 1, borderColor: isFocus || (hl && !dim) ? "#fff" : "transparent", borderWidth: isFocus || (hl && !dim) ? 1.5 : 0 },
            label: { show: showLabels && (isFocus || (hl && !dim) || (n.hop ?? 2) <= 1 && nodes.length < 70), color: C.fg, fontSize: 10, formatter: n.id },
          };
        }),
        edges: edges.map((e) => {
          const on = hl && highlight!.has(e.source) && highlight!.has(e.target);
          return { source: e.source, target: e.target, rel: e.rel, lineStyle: { opacity: hl ? (on ? 0.9 : 0.05) : 0.22, width: on ? 2 : 0.7, color: on ? C.accent : "#56606e" } };
        }),
        emphasis: { focus: "adjacency" as const, lineStyle: { width: 1.5, opacity: 0.9 } },
      }],
    };
  }, [nodes, edges, focus, highlight, showLabels]);
  return <Chart option={option} height={height} ariaLabel="knowledge graph"
    onClick={(p) => { if (p.dataType === "node" && onSelect) onSelect((p.data as { id: string }).id); }} />;
}
