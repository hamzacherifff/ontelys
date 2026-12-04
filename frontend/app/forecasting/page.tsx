"use client";
import { useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
import { axis, C, Chart } from "@/components/Chart";
import { Async, DataTable, EntityLink, Loading, Note, PageHeader, Panel, Stat } from "@/components/ui";
import { useApi } from "@/lib/api";
import { num, pct } from "@/lib/format";
import { useRefs } from "@/lib/refs";

interface Fc { warehouse_id: string; product_id: string; history: { weeks: string[]; units: number[] }; forecast: { weeks: string[]; value: number[]; lower: number[]; upper: number[] }; interval: string }
interface Summary { total: { weeks: string[]; value: number[]; lower_sum: number[]; upper_sum: number[]; note: string }; series: { warehouse_id: string; product_id: string; value: number; lower: number; upper: number; last4_avg: number; change_pct: number }[] }
type Metrics = Record<string, number>;
interface Card { metrics: { overall: Metrics; by_horizon: Record<string, Metrics>; interval_coverage_80: Record<string, number> }; baselines: { overall: Record<string, Metrics>; by_horizon: Record<string, Record<string, Metrics>> }; diagnostics: { feature_importance: Record<string, number>; backtest: { series: string; weeks: string[]; actual: number[]; pred: number[]; lo: number[]; hi: number[] }[] }; data_window: Record<string, string | number>; algorithm: string }

export default function ForecastPage() {
  return <Suspense fallback={<Loading />}><Forecast /></Suspense>;
}

function Forecast() {
  const params = useSearchParams();
  const whs = useRefs("Warehouse");
  const prds = useRefs("Product");
  const [wh, setWh] = useState(params.get("warehouse") ?? "WH-SIN");
  const [prd, setPrd] = useState(params.get("product") ?? "PRD-0029");
  const fc = useApi<Fc>(`/ml/forecast?warehouse_id=${wh}&product_id=${prd}`);
  const sum = useApi<Summary>("/ml/forecast/summary");
  const card = useApi<Card>("/ml/models/demand_forecast");
  const [bt, setBt] = useState(0);

  const chart = useMemo(() => {
    if (!fc.data) return null;
    const h = fc.data.history, f = fc.data.forecast;
    const x = [...h.weeks, ...f.weeks];
    const pad = (arr: number[]) => [...new Array(h.weeks.length).fill(null), ...arr];
    return {
      tooltip: { trigger: "axis" as const },
      legend: {},
      xAxis: { type: "category" as const, data: x, ...axis },
      yAxis: { type: "value" as const, ...axis },
      series: [
        { type: "line" as const, name: "Actual", data: [...h.units, ...new Array(f.weeks.length).fill(null)], showSymbol: false, lineStyle: { width: 1.4, color: C.fg }, itemStyle: { color: C.fg } },
        { type: "line" as const, name: "lower", data: pad(f.lower), stack: "band", lineStyle: { opacity: 0 }, showSymbol: false, tooltip: { show: false } },
        { type: "line" as const, name: "80% interval", data: pad(f.upper.map((u, i) => u - f.lower[i])), stack: "band", lineStyle: { opacity: 0 }, areaStyle: { color: C.accent, opacity: 0.18 }, showSymbol: false },
        { type: "line" as const, name: "Forecast", data: pad(f.value), lineStyle: { width: 2, color: C.accent }, itemStyle: { color: C.accent } },
      ],
    };
  }, [fc.data]);

  return (
    <>
      <PageHeader title="Forecasting lab"
        subtitle="Weekly demand per warehouse × product, 1-4 weeks ahead. Direct multi-horizon LightGBM (Poisson) on lag / rolling / seasonal features, with conformalized quantile regression for 80% intervals. Evaluated on a held-out final period against naive baselines." />
      <div className="mb-3 flex flex-wrap items-end gap-2">
        <label className="text-[11.5px] text-muted">Warehouse<br />
          <select className="input" value={wh} onChange={(e) => setWh(e.target.value)} aria-label="Warehouse">{(whs.length ? whs : [{ id: wh, name: "" }]).map((w) => <option key={w.id} value={w.id}>{w.id} {w.name}</option>)}</select>
        </label>
        <label className="text-[11.5px] text-muted">Product<br />
          <select className="input" value={prd} onChange={(e) => setPrd(e.target.value)} aria-label="Product">{(prds.length ? prds : [{ id: prd, name: "" }]).map((p) => <option key={p.id} value={p.id}>{p.id} {p.name}</option>)}</select>
        </label>
      </div>
      <div className="grid gap-3 xl:grid-cols-3">
        <Panel title={`Forecast · ${wh} × ${prd}`} className="xl:col-span-2">
          <Async state={fc}>{(d) => <>{chart && <Chart option={chart} height={300} ariaLabel="demand forecast" />}
            <table className="mt-2 w-full text-[12px]"><thead><tr className="text-muted"><th className="text-left font-normal">Week</th>{d.forecast.weeks.map((w) => <th key={w} className="num text-right font-normal">{w}</th>)}</tr></thead>
              <tbody>
                <tr><td>Forecast</td>{d.forecast.value.map((v, i) => <td key={i} className="num text-right">{num(v, 0)}</td>)}</tr>
                <tr className="text-muted"><td>80% interval</td>{d.forecast.value.map((_, i) => <td key={i} className="num text-right">{num(d.forecast.lower[i])}-{num(d.forecast.upper[i])}</td>)}</tr>
              </tbody></table>
            <p className="mt-2 text-[11px] text-muted">{d.interval}</p></>}</Async>
        </Panel>
        <Panel title="Largest expected changes (next week vs last 4)" pad={false}>
          <Async state={sum}>{(s) => (
            <DataTable rows={s.series} dense maxHeight={380} initialSort={{ key: "change_pct", dir: "desc" }} onRowClick={(r) => { setWh(r.warehouse_id); setPrd(r.product_id); }} columns={[
              { key: "warehouse_id", label: "WH", render: (r) => <span className="mono">{r.warehouse_id}</span> },
              { key: "product_id", label: "Product", render: (r) => <span className="mono">{r.product_id}</span> },
              { key: "value", label: "Next wk", align: "right", render: (r) => num(r.value) },
              { key: "last4_avg", label: "Last 4", align: "right", render: (r) => num(r.last4_avg) },
              { key: "change_pct", label: "Δ", align: "right", render: (r) => <span className={r.change_pct > 0.15 ? "text-warn" : r.change_pct < -0.15 ? "text-accent" : ""}>{pct(r.change_pct, 0)}</span> },
            ]} />
          )}</Async>
        </Panel>
      </div>
      <Async state={card}>{(c) => {
        const o = c.metrics.overall, b = c.baselines.overall;
        const hs = Object.keys(c.metrics.by_horizon);
        const btc = c.diagnostics.backtest[bt];
        return (
          <div className="mt-3 space-y-3">
            <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
              <Stat label="WAPE (test)" value={pct(o.wape)} tone="green" sub={`naive ${pct(b.naive.wape)} · MA4 ${pct(b.moving_avg_4.wape)}`} />
              <Stat label="MASE" value={num(o.mase, 3)} sub="< 1 beats in-sample naive" />
              <Stat label="MAE (units/week)" value={num(o.mae, 1)} sub={`naive ${num(b.naive.mae, 1)}`} />
              <Stat label="80% interval coverage" value={pct(o.interval_coverage_80)} tone={Math.abs(o.interval_coverage_80 - 0.8) < 0.03 ? "green" : "amber"} sub="target 80%" />
              <Stat label="Test window" value={<span className="text-[14px]">{String(c.data_window.test_start)} → {String(c.data_window.test_end)}</span>} sub={`${c.data_window.n_series} series`} />
            </div>
            <div className="grid gap-3 xl:grid-cols-3">
              <Panel title="Accuracy by horizon vs baselines (WAPE, lower is better)">
                <Chart height={240} option={{
                  tooltip: { trigger: "axis", valueFormatter: (v: unknown) => pct(v) }, legend: {},
                  xAxis: { type: "category", data: hs, ...axis }, yAxis: { type: "value", ...axis, axisLabel: { ...axis.axisLabel, formatter: (v: number) => `${(v * 100).toFixed(0)}%` } },
                  series: [
                    { type: "bar", name: "LightGBM", data: hs.map((h) => c.metrics.by_horizon[h].wape), itemStyle: { color: C.accent } },
                    { type: "bar", name: "naive", data: hs.map((h) => c.baselines.by_horizon[h].naive.wape), itemStyle: { color: "#5b6472" } },
                    { type: "bar", name: "seasonal naive", data: hs.map((h) => c.baselines.by_horizon[h].seasonal_naive.wape), itemStyle: { color: "#3c4450" } },
                    { type: "bar", name: "moving avg 4", data: hs.map((h) => c.baselines.by_horizon[h].moving_avg_4.wape), itemStyle: { color: C.warn } },
                  ],
                }} />
              </Panel>
              <Panel title="Backtest on test window (actual vs forecast, h=1)" right={
                <select className="input" value={bt} onChange={(e) => setBt(Number(e.target.value))} aria-label="Backtest series">{c.diagnostics.backtest.map((x, i) => <option key={x.series} value={i}>{x.series}</option>)}</select>}>
                {btc && <Chart height={240} option={{
                  tooltip: { trigger: "axis" }, legend: {},
                  xAxis: { type: "category", data: btc.weeks, ...axis }, yAxis: { type: "value", ...axis },
                  series: [
                    { type: "line", name: "lo", data: btc.lo, stack: "b", lineStyle: { opacity: 0 }, showSymbol: false, tooltip: { show: false } },
                    { type: "line", name: "80% PI", data: btc.hi.map((h, i) => h - btc.lo[i]), stack: "b", lineStyle: { opacity: 0 }, areaStyle: { color: C.accent, opacity: 0.18 }, showSymbol: false },
                    { type: "line", name: "actual", data: btc.actual, lineStyle: { color: C.fg }, itemStyle: { color: C.fg } },
                    { type: "line", name: "forecast", data: btc.pred, lineStyle: { color: C.accent }, itemStyle: { color: C.accent } },
                  ],
                }} />}
              </Panel>
              <Panel title="Feature importance (gain share)">
                <Chart height={240} option={{
                  grid: { left: 96, right: 12, top: 6, bottom: 20 }, tooltip: { trigger: "axis", valueFormatter: (v: unknown) => pct(v) },
                  xAxis: { type: "value", ...axis }, yAxis: { type: "category", data: Object.keys(c.diagnostics.feature_importance).slice(0, 10).reverse(), ...axis },
                  series: [{ type: "bar", data: Object.values(c.diagnostics.feature_importance).slice(0, 10).reverse(), itemStyle: { color: C.teal } }],
                }} />
              </Panel>
            </div>
            <Note>Interpretation: intervals are per-series and per-week; summing bounds across series does <b>not</b> give an 80% interval for the total. Temporal split (train → validation for early stopping and conformal calibration → untouched test); features at week t only use data up to t, so there is no look-ahead leakage.</Note>
          </div>
        );
      }}</Async>
    </>
  );
}
