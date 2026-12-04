"use client";
import { useState } from "react";
import { Async, Badge, DataTable, KV, Note, PageHeader, Panel, Stat } from "@/components/ui";
import { API_URL, setToken, useApi, useToken } from "@/lib/api";
import { dt, num } from "@/lib/format";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any;

export default function SystemPage() {
  const token = useToken();
  const sys = useApi<Any>(`/system?t=${token ? 1 : 0}`);
  const ready = useApi<Any>("/health/ready");
  const audit = useApi<{ id: number; at: string; actor: string; action: string; target: string | null; detail: string }[]>(`/audit?limit=200&t=${token ? 1 : 0}`);
  const [input, setInput] = useState("");
  return (
    <>
      <PageHeader title="System health" subtitle="Runtime status, data volumes, active models, assistant configuration, access mode and the audit trail." actions={<button className="btn" onClick={() => { sys.reload(); ready.reload(); audit.reload(); }}>Refresh</button>} />
      <Async state={sys}>{(s) => (
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
            <Stat label="API" value={ready.data ? "ready" : ready.error ? "not ready" : "..."} tone={ready.data ? "green" : "red"} sub={`v${s.version} · ${s.environment}`} />
            <Stat label="Database" value={s.database} sub={`data version ${s.data_version}`} />
            <Stat label="Data as of" value={s.as_of} sub={`synthetic · seed ${s.dataset?.seed} · ${s.dataset?.scale}`} />
            <Stat label="Access" value={s.role} tone={s.role === "operator" ? "green" : "blue"} sub={s.write_actions_enabled ? "writes enabled for operators" : "writes disabled (read-only demo)"} />
            <Stat label="Scheduler" value={s.scheduler.enabled ? "on" : "off"} sub={`every ${s.scheduler.interval_minutes} min when enabled`} />
          </div>
          <div className="grid gap-3 xl:grid-cols-3">
            <Panel title="Row counts" pad={false}>
              <DataTable dense rows={Object.entries(s.row_counts as Record<string, number>).map(([k, v]) => ({ k, v }))} columns={[{ key: "k", label: "Table", render: (r) => <span className="mono">{r.k}</span> }, { key: "v", label: "Rows", align: "right", render: (r) => num(r.v) }]} />
            </Panel>
            <Panel title="Active models" pad={false}>
              <DataTable dense rows={s.active_models} columns={[
                { key: "model_name", label: "Model", render: (r: Any) => <span className="mono">{r.model_name}</span> },
                { key: "version", label: "Ver.", align: "right" },
                { key: "created_at", label: "Trained", render: (r: Any) => dt(r.created_at) },
                { key: "training_seconds", label: "Train s", align: "right", render: (r: Any) => num(r.training_seconds, 1) },
              ]} />
              <div className="border-t border-line p-3"><KV items={[["Assistant mode", s.assistant.label], ["Provider configured", s.assistant.configured_provider], ["Model", s.assistant.model ?? "-"], ["Tools", num(s.assistant.tools.length)], ["Server time (UTC)", dt(s.server_time)]]} /></div>
            </Panel>
            <Panel title="Operator access">
              <p className="mb-2 text-[12px] text-muted">Operators can trigger pipelines, retrain models, create and review decisions. The token is kept only in this browser&apos;s local storage and sent as a bearer header to <span className="mono">{API_URL}</span>.</p>
              {token ? (
                <div className="flex items-center gap-2"><Badge tone="green">token set</Badge><button className="btn btn-sm" onClick={() => setToken(null)}>Forget token</button></div>
              ) : (
                <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (input.trim()) { setToken(input.trim()); setInput(""); } }}>
                  <input className="input flex-1" type="password" autoComplete="off" value={input} onChange={(e) => setInput(e.target.value)} placeholder="ONTELYS_OPERATOR_TOKEN" aria-label="Operator token" />
                  <button className="btn btn-primary">Use</button>
                </form>
              )}
              {token && s.role !== "operator" && <div className="mt-2"><Note tone="red">The API did not accept this token (still viewer). {s.write_actions_enabled ? "Check the value." : "Write actions are disabled on this deployment."}</Note></div>}
            </Panel>
          </div>
          <Panel title="Audit log (most recent first)" pad={false}>
            <Async state={audit}>{(a) => (
              <DataTable rows={a} dense maxHeight={420} empty="No audited actions yet" columns={[
                { key: "id", label: "#", align: "right" }, { key: "at", label: "At", render: (r) => <span className="num">{dt(r.at)}</span> },
                { key: "actor", label: "Actor" }, { key: "action", label: "Action", render: (r) => <span className="mono">{r.action}</span> },
                { key: "target", label: "Target", render: (r) => <span className="mono">{r.target ?? "-"}</span> },
                { key: "detail", label: "Detail", render: (r) => <span className="mono text-[11px] text-muted">{String(r.detail ?? "").slice(0, 200)}</span> },
              ]} />
            )}</Async>
          </Panel>
        </div>
      )}</Async>
    </>
  );
}
