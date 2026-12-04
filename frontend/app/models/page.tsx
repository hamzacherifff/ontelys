"use client";
import { useState } from "react";
import { axis, C, Chart } from "@/components/Chart";
import { Async, Badge, DataTable, ErrorBox, KV, Note, PageHeader, Panel, Stat, Tabs } from "@/components/ui";
import { useApi, useMutation, useToken } from "@/lib/api";
import { dt, num, pct } from "@/lib/format";

interface MV { id: number; model_name: string; version: number; algorithm: string; created_at: string; metrics: Record<string, unknown>; baselines: Record<string, unknown>; data_window: Record<string, unknown>; data_fingerprint: string; is_active: number; training_seconds: number }
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any;

export default function ModelsPage() {
  const list = useApi<MV[]>("/ml/models");
  const [tab, setTab] = useState("shipment_delay");
  const token = useToken();
  const retrain = useMutation<Record<string, unknown>>();
  return (
    <>
      <PageHeader title="Model monitoring"
        subtitle="Model registry: every training run is versioned with its configuration, data window, data fingerprint, metrics on a held-out temporal test set and the baselines it must beat. Nothing here is hand-entered; values are read from the registry."
        actions={<button className="btn" disabled={!token || retrain.loading} title={token ? "Retrain all models (~1 min)" : "Requires operator token"}
          onClick={async () => { if (await retrain.run("/ml/train", {})) list.reload(); }}>{retrain.loading && <span className="spinner" />}Retrain all</button>} />
      {retrain.error && <div className="mb-3"><ErrorBox error={retrain.error} /></div>}
      <Async state={list}>{(ms) => (
        <>
          <Panel title="Registry" pad={false} className="mb-3">
            <DataTable rows={ms} dense columns={[
              { key: "model_name", label: "Model", render: (m) => <button className="mono text-accent" onClick={() => setTab(m.model_name)}>{m.model_name}</button> },
              { key: "version", label: "Ver.", align: "right" },
              { key: "is_active", label: "State", render: (m) => m.is_active ? <Badge tone="green">active</Badge> : <Badge>archived</Badge> },
              { key: "algorithm", label: "Algorithm", render: (m) => <span className="text-muted">{m.algorithm}</span> },
              { key: "created_at", label: "Trained", render: (m) => <span className="num">{dt(m.created_at)}</span> },
              { key: "training_seconds", label: "Train time", align: "right", render: (m) => `${num(m.training_seconds, 1)} s` },
              { key: "data_fingerprint", label: "Data fingerprint", render: (m) => <span className="mono text-muted">{m.data_fingerprint.slice(0, 12)}</span> },
            ]} />
          </Panel>
          <Tabs value={tab} onChange={setTab} tabs={[...new Set(ms.map((m) => m.model_name))].map((n) => ({ key: n, label: n }))} />
          <ModelCard name={tab} />
        </>
      )}</Async>
    </>
  );
}

function ModelCard({ name }: { name: string }) {
  const s = useApi<Any>(`/ml/models/${name}`);
  return <Async state={s}>{(c) => (
    <div className="space-y-3">
      <Panel title={`${c.model_name} v${c.version}`} right={<span className="text-muted">{c.prediction_count} stored predictions</span>}>
        <div className="grid gap-4 md:grid-cols-3">
          <KV items={[["Algorithm", c.algorithm], ["Trained", dt(c.created_at)], ["Training time", `${num(c.training_seconds, 1)} s`], ["Fingerprint", <span key="f" className="mono">{String(c.data_fingerprint).slice(0, 16)}</span>]]} />
          <KV items={Object.entries(c.data_window ?? {}).map(([k, v]) => [k, Array.isArray(v) ? v.join(" → ") : String(v)])} />
          <div className="text-[11.5px] text-muted"><div className="mb-1 uppercase">Features ({c.features?.length ?? 0})</div><div className="flex flex-wrap gap-1">{(c.features ?? []).map((f: string) => <Badge key={f}>{f}</Badge>)}</div></div>
        </div>
      </Panel>
      {name === "shipment_delay" && <DelayCard c={c} />}
      {name === "demand_forecast" && <ForecastCard c={c} />}
      {name === "anomaly" && <AnomalyCard c={c} />}
      {name === "supplier_risk" && <RiskCard c={c} />}
      {c.history?.length > 1 && (
        <Panel title="Version history" pad={false}>
          <DataTable rows={c.history} dense columns={[
            { key: "version", label: "Ver.", align: "right" },
            { key: "created_at", label: "Trained", render: (h: Any) => dt(h.created_at) },
            { key: "metrics", label: "Headline metrics", render: (h: Any) => <span className="mono text-[11px] text-muted">{JSON.stringify(h.metrics).slice(0, 200)}</span> },
          ]} />
        </Panel>
      )}
      <Panel title="Raw parameters"><pre className="mono max-h-60 overflow-auto text-[11px] text-muted">{JSON.stringify(c.params, null, 1)}</pre></Panel>
    </div>
  )}</Async>;
}

function DelayCard({ c }: { c: Any }) {
  const m = c.metrics, b = c.baselines, d = c.diagnostics;
  const perm = Object.entries(d.permutation_importance_auc_drop as Record<string, number>).slice(0, 10);
  const cm = d.confusion;
  return (
    <>
      <div className="grid grid-cols-2 gap-2 md:grid-cols-6">
        <Stat label="ROC-AUC (test)" value={num(m.roc_auc, 3)} sub={`LR ${num(b.logistic_regression.roc_auc, 3)} · history ${num(b.supplier_history_rate.roc_auc, 3)}`} />
        <Stat label="PR-AUC" value={num(m.pr_auc, 3)} sub={`prevalence ${num(b.prevalence.pr_auc, 3)}`} />
        <Stat label="F1 @ threshold" value={num(m.f1, 3)} sub={`threshold ${m.threshold} (from calibration set)`} />
        <Stat label="Precision / recall" value={`${num(m.precision, 2)} / ${num(m.recall, 2)}`} />
        <Stat label="Brier score" value={num(m.brier, 4)} sub={`uncalibrated ${num(m.brier_uncalibrated, 4)}`} />
        <Stat label="Oracle AUC (synthetic)" value={num(d.oracle_auc_synthetic, 3)} sub="ceiling with the true generator logit" tone="violet" />
      </div>
      <Note tone="amber">Honest reading: the calibrated LightGBM ({num(m.roc_auc, 3)}) does <b>not</b> beat the logistic-regression baseline ({num(b.logistic_regression.roc_auc, 3)}) on this test window. The generator&apos;s delay process is close to linear in its drivers and the best achievable AUC given the observable features is about {num(d.oracle_auc_synthetic, 3)}, so there is little non-linear signal to exploit. LightGBM is kept for its native categorical handling and per-prediction TreeSHAP explanations; switching to the LR baseline is a valid choice.</Note>
      <div className="grid gap-3 xl:grid-cols-3">
        <Panel title="Reliability diagram (test set)">
          <Chart height={260} option={{
            tooltip: { trigger: "item" }, legend: {},
            xAxis: { type: "value", min: 0, max: 1, name: "predicted", nameLocation: "middle", nameGap: 22, ...axis },
            yAxis: { type: "value", min: 0, max: 1, name: "observed", ...axis },
            series: [
              { type: "line", name: "perfect", data: [[0, 0], [1, 1]], lineStyle: { type: "dashed", color: "#555" }, showSymbol: false },
              { type: "line", name: "calibrated", data: d.calibration_curve.map((p: Any) => [p.mean_pred, p.observed]), itemStyle: { color: C.accent } },
              { type: "line", name: "uncalibrated", data: d.calibration_curve_uncalibrated.map((p: Any) => [p.mean_pred, p.observed]), itemStyle: { color: C.warn } },
            ],
          }} />
        </Panel>
        <Panel title="Permutation importance (ROC-AUC drop on test)">
          <Chart height={260} option={{
            grid: { left: 128, right: 12, top: 6, bottom: 20 }, tooltip: { trigger: "axis" },
            xAxis: { type: "value", ...axis }, yAxis: { type: "category", data: perm.map((x) => x[0]).reverse(), ...axis },
            series: [{ type: "bar", data: perm.map((x) => x[1]).reverse(), itemStyle: { color: C.teal } }],
          }} />
        </Panel>
        <Panel title="Confusion matrix (test, at threshold)">
          <table className="num mx-auto mt-4 text-center text-[13px]">
            <thead><tr><th /><th className="px-4 font-normal text-muted">pred late</th><th className="px-4 font-normal text-muted">pred on time</th></tr></thead>
            <tbody>
              <tr><td className="pr-3 text-right text-muted">actual late</td><td className="border border-line px-6 py-4 text-good">{cm.tp}</td><td className="border border-line px-6 py-4 text-warn">{cm.fn}</td></tr>
              <tr><td className="pr-3 text-right text-muted">actual on time</td><td className="border border-line px-6 py-4 text-warn">{cm.fp}</td><td className="border border-line px-6 py-4">{cm.tn}</td></tr>
            </tbody>
          </table>
          <p className="mt-4 text-[11.5px] text-muted">n = {m.n}, base rate {pct(m.base_rate)}. The threshold maximises F1 on the calibration window, never on test.</p>
        </Panel>
      </div>
      <Panel title="Hyper-parameter search (inner validation AUC; test set untouched)" pad={false}>
        <DataTable rows={c.params.hyperparameter_search} dense initialSort={{ key: "val_auc", dir: "desc" }} columns={[
          { key: "num_leaves", label: "num_leaves", align: "right" }, { key: "min_data_in_leaf", label: "min_data_in_leaf", align: "right" },
          { key: "learning_rate", label: "learning_rate", align: "right", render: (r: Any) => r.learning_rate },
          { key: "rounds", label: "best rounds", align: "right" }, { key: "val_auc", label: "val AUC", align: "right", render: (r: Any) => num(r.val_auc, 4) },
        ]} />
      </Panel>
    </>
  );
}

function ForecastCard({ c }: { c: Any }) {
  const hs = Object.keys(c.metrics.by_horizon);
  const rows = hs.map((h) => ({ h, ...c.metrics.by_horizon[h], cov: c.metrics.interval_coverage_80[h], naive: c.baselines.by_horizon[h].naive.wape, snaive: c.baselines.by_horizon[h].seasonal_naive.wape, ma4: c.baselines.by_horizon[h].moving_avg_4.wape }));
  return (
    <Panel title="Test-set metrics by horizon" pad={false}>
      <DataTable rows={rows} dense columns={[
        { key: "h", label: "Horizon" },
        { key: "mae", label: "MAE", align: "right", render: (r: Any) => num(r.mae, 2) }, { key: "rmse", label: "RMSE", align: "right", render: (r: Any) => num(r.rmse, 2) },
        { key: "wape", label: "WAPE", align: "right", render: (r: Any) => pct(r.wape, 2) }, { key: "mase", label: "MASE", align: "right", render: (r: Any) => num(r.mase, 3) },
        { key: "bias", label: "Bias", align: "right", render: (r: Any) => num(r.bias, 2) }, { key: "cov", label: "80% PI cov.", align: "right", render: (r: Any) => pct(r.cov, 1) },
        { key: "naive", label: "naive WAPE", align: "right", render: (r: Any) => pct(r.naive, 2) }, { key: "snaive", label: "seas. naive", align: "right", render: (r: Any) => pct(r.snaive, 2) },
        { key: "ma4", label: "MA4", align: "right", render: (r: Any) => pct(r.ma4, 2) },
      ]} />
      <p className="p-3 text-[11.5px] text-muted">Full charts and per-series forecasts are in the Forecasting lab.</p>
    </Panel>
  );
}

function AnomalyCard({ c }: { c: Any }) {
  const rows = ["cost", "inventory"].map((k) => ({ k, ...c.metrics[k], base: c.baselines[`${k}_robust_z`] }));
  return (
    <>
      <Panel title="Detection quality vs generator-injected anomalies (synthetic ground truth)" pad={false}>
        <DataTable rows={rows} dense columns={[
          { key: "k", label: "Detector" }, { key: "flagged", label: "Flagged", align: "right" }, { key: "true_anomalies", label: "Injected", align: "right" },
          { key: "precision", label: "Precision", align: "right", render: (r: Any) => pct(r.precision) }, { key: "recall", label: "Recall", align: "right", render: (r: Any) => pct(r.recall) },
          { key: "precision_at_k", label: "Precision@k", align: "right", render: (r: Any) => pct(r.precision_at_k) },
          { key: "bp", label: "Robust-z precision@k", align: "right", render: (r: Any) => pct(r.base?.precision_at_k) },
          { key: "br", label: "Robust-z recall", align: "right", render: (r: Any) => pct(r.base?.recall) },
        ]} />
      </Panel>
      <Note tone="amber">Honest reading: on cost series the Isolation Forest matches the simple robust z-score baseline; on inventory balances the baseline is clearly better (precision@k {pct(c.baselines.inventory_robust_z.precision_at_k)} vs {pct(c.metrics.inventory.precision_at_k)}). Injected anomalies here are mostly univariate spikes, where a per-series robust statistic is the right tool. {c.diagnostics?.evaluation_note}</Note>
    </>
  );
}

function RiskCard({ c }: { c: Any }) {
  const m = c.metrics;
  return (
    <>
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <Stat label="Composite vs true unreliability (ρ)" value={num(m.spearman_rho_vs_true_unreliability, 3)} sub={`p = ${num(m.p_value, 3)}`} />
        <Stat label="Likelihood sub-score (ρ)" value={num(m.likelihood_subscore_rho, 3)} tone="green" />
        <Stat label="Baseline: late rate only (ρ)" value={num(c.baselines?.late_rate_180d_only?.spearman_rho_vs_true_unreliability, 3)} />
        <Stat label="Suppliers scored" value={m.scored} sub={`${m.high} high · ${m.medium} medium`} />
      </div>
      <Note>{c.diagnostics?.validation_note} The composite deliberately mixes likelihood with impact (concentration, exposure, disruptions), so it should not be expected to rank pure unreliability best. The likelihood sub-score performs on par with the raw late rate; its added value is the forward-looking model term and trend, which matter when a supplier is drifting. With only 24 suppliers these correlations are noisy.</Note>
      <Panel title="Weights"><KV items={Object.entries(c.params.weights as Record<string, number>).map(([k, v]) => [k, pct(v, 0)])} /></Panel>
    </>
  );
}
