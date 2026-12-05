"use client";
import * as echarts from "echarts";
import { useEffect, useRef } from "react";

export const C = {
  fg: "#d7dce3", muted: "#8b94a3", line: "#1f242c", grid: "#181c22", panel: "#111418",
  accent: "#4c8dff", good: "#3fb97f", warn: "#e0a43a", bad: "#e5534b", violet: "#a78bfa", teal: "#2bb3a6",
};
export const PALETTE = [C.accent, C.warn, C.teal, C.violet, C.bad, C.good, "#7d8590", "#d97ab6"];

const base: echarts.EChartsOption = {
  backgroundColor: "transparent",
  color: PALETTE,
  textStyle: { color: C.muted, fontFamily: "inherit", fontSize: 11 },
  grid: { left: 48, right: 16, top: 28, bottom: 28, containLabel: false },
  tooltip: {
    backgroundColor: "#161a20", borderColor: C.line, textStyle: { color: C.fg, fontSize: 11 },
    confine: true,
  },
  legend: { textStyle: { color: C.muted, fontSize: 11 }, top: 0, right: 0, itemWidth: 12, itemHeight: 8 },
};
export const axis = {
  axisLine: { lineStyle: { color: C.line } },
  axisTick: { show: false },
  axisLabel: { color: C.muted, fontSize: 10.5 },
  splitLine: { lineStyle: { color: C.grid } },
};

export function Chart({ option, height = 240, onClick, ariaLabel }: {
  // Options are built from API data in many shapes; ECharts validates them at runtime.
  option: object; height?: number;
  onClick?: (p: echarts.ECElementEvent) => void; ariaLabel?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const inst = useRef<echarts.ECharts | null>(null);
  const clickRef = useRef(onClick);
  useEffect(() => { clickRef.current = onClick; });
  useEffect(() => {
    if (!ref.current) return;
    const c = echarts.init(ref.current, undefined, { renderer: "canvas" });
    inst.current = c;
    c.on("click", (p) => clickRef.current?.(p));
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(ref.current);
    return () => {
      ro.disconnect();
      c.dispose();
      inst.current = null;
    };
  }, []);
  useEffect(() => {
    const o = option as Record<string, unknown>;
    const legend = o.legend && !Array.isArray(o.legend) ? { ...(base.legend as object), ...(o.legend as object) } : o.legend;
    const tooltip = o.tooltip && !Array.isArray(o.tooltip) ? { ...(base.tooltip as object), ...(o.tooltip as object) } : o.tooltip;
    inst.current?.setOption({ ...base, ...o, ...(legend ? { legend } : {}), ...(tooltip ? { tooltip } : {}), aria: { enabled: true } } as echarts.EChartsOption, { notMerge: true });
  }, [option]);
  return <div ref={ref} role="img" aria-label={ariaLabel ?? "chart"} style={{ height, width: "100%" }} />;
}
