"use client";
import { useMemo } from "react";
import { C, Chart } from "./Chart";

export interface DagNode { id: string; layer: number; label?: string; color?: string; tooltip?: string }
/** Layered left-to-right DAG drawn with ECharts' graph series (fixed coordinates, no force layout). */
export function Dag({ nodes, edges, height = 340, selected, onSelect }: {
  nodes: DagNode[]; edges: { source: string; target: string }[]; height?: number;
  selected?: string | null; onSelect?: (id: string) => void;
}) {
  const option = useMemo(() => {
    const byLayer = new Map<number, DagNode[]>();
    nodes.forEach((n) => byLayer.set(n.layer, [...(byLayer.get(n.layer) ?? []), n]));
    const maxRows = Math.max(...[...byLayer.values()].map((v) => v.length), 1);
    const data = nodes.map((n) => {
      const col = byLayer.get(n.layer)!;
      const i = col.indexOf(n);
      const y = ((i + 0.5) / col.length) * maxRows;
      return {
        id: n.id, name: n.label ?? n.id, x: n.layer * 10, y: y * 3.2, tooltip: n.tooltip,
        symbolSize: [Math.max(70, (n.label ?? n.id).length * 6.4), 20], symbol: "roundRect",
        itemStyle: { color: "#161a21", borderColor: n.id === selected ? C.accent : n.color ?? C.line, borderWidth: n.id === selected ? 2 : 1.2 },
        label: { show: true, color: C.fg, fontSize: 10.5 },
      };
    });
    return {
      tooltip: { formatter: (p: { dataType: string; data: { tooltip?: string; name: string } }) => p.dataType === "node" ? (p.data.tooltip ?? p.data.name) : "" },
      series: [{
        type: "graph" as const, layout: "none" as const, roam: true, data,
        edges: edges.map((e) => ({ source: e.source, target: e.target })),
        edgeSymbol: ["none", "arrow"], edgeSymbolSize: 6,
        lineStyle: { color: "#3a4250", width: 1, curveness: 0.12 },
        emphasis: { focus: "adjacency" as const, lineStyle: { color: C.accent } },
      }],
    };
  }, [nodes, edges, selected]);
  return <Chart option={option} height={height} ariaLabel="dependency graph"
    onClick={(p) => { if (p.dataType === "node" && onSelect) onSelect((p.data as { id: string }).id); }} />;
}
