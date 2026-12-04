"use client";
import Link from "next/link";
import { useState } from "react";
import { RecordTable } from "@/components/RecordTable";
import { Async, Badge, DataTable, ErrorBox, KV, Note, PageHeader, Panel, Stat, statusTone } from "@/components/ui";
import { useApi, useMutation, useToken } from "@/lib/api";
import { dt, money, num, pct } from "@/lib/format";

interface Decision { id: number; created_at: string; title: string; kind: string; proposed_by: string; payload: Record<string, unknown>; evidence: string[]; expected_impact: Record<string, unknown>; status: string; reviewed_by: string | null; reviewed_at: string | null; review_note: string | null }

function evidenceHref(e: string): string | null {
  const [k, v] = e.split(":");
  if (k === "simulation_run") return `/simulator/?run=${v}`;
  if (k === "optimization_run") return "/optimization/";
  if (/^(SUP|WH|PRD|CUS|PO|SH|DIS)-/.test(e)) return `/ontology/?id=${e}`;
  return null;
}

export default function DecisionsPage() {
  const [status, setStatus] = useState("");
  const s = useApi<Decision[]>(`/decisions${status ? `?status=${status}` : ""}`);
  const [sel, setSel] = useState<number | null>(null);
  const token = useToken();
  return (
    <>
      <PageHeader title="Decision approvals"
        subtitle="Human-in-the-loop queue. The assistant, simulator and optimiser can only propose; an operator approves or rejects with a note. Every proposal carries its evidence and expected impact, and every review is written to the audit log." />
      {!token && <div className="mb-3"><Note tone="blue">You are a read-only viewer. Approving and rejecting require the operator token (set it on the System health page). The public deployment does not expose one.</Note></div>}
      <Async state={s}>{(rows) => {
        const cur = rows.find((r) => r.id === sel) ?? rows[0];
        return (
          <>
            <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-4">
              <Stat label="Pending" value={rows.filter((r) => r.status === "pending").length} tone="amber" />
              <Stat label="Approved" value={rows.filter((r) => r.status === "approved").length} tone="green" />
              <Stat label="Rejected" value={rows.filter((r) => r.status === "rejected").length} tone="red" />
              <Stat label="Proposed by assistant" value={rows.filter((r) => r.proposed_by === "assistant").length} />
            </div>
            <div className="grid gap-3 xl:grid-cols-5">
              <Panel title="Decisions" className="xl:col-span-2" pad={false} right={
                <select className="input" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status filter">
                  <option value="">all</option>{["pending", "approved", "rejected"].map((x) => <option key={x}>{x}</option>)}
                </select>}>
                <DataTable rows={rows} dense maxHeight={600} onRowClick={(r) => setSel(r.id)} empty="No decisions yet. Propose one from the simulator, the optimiser or the assistant (operator mode)." columns={[
                  { key: "id", label: "#", align: "right", render: (r) => <span className={r.id === cur?.id ? "text-accent" : ""}>{r.id}</span> },
                  { key: "title", label: "Title" },
                  { key: "proposed_by", label: "By" },
                  { key: "status", label: "Status", render: (r) => <Badge tone={statusTone(r.status)}>{r.status}</Badge> },
                ]} />
              </Panel>
              <div className="xl:col-span-3">{cur ? <Detail d={cur} onChange={s.reload} canReview={!!token} /> : <Note>No decision selected.</Note>}</div>
            </div>
          </>
        );
      }}</Async>
    </>
  );
}

function Detail({ d, onChange, canReview }: { d: Decision; onChange: () => void; canReview: boolean }) {
  const [note, setNote] = useState("");
  const m = useMutation();
  const review = async (action: "approve" | "reject") => { if (await m.run(`/decisions/${d.id}/${action}`, { note: note || null })) { setNote(""); onChange(); } };
  const list = Object.entries(d.payload).find(([, v]) => Array.isArray(v) && v.length && typeof v[0] === "object") as [string, Record<string, unknown>[]] | undefined;
  return (
    <div className="space-y-3">
      <Panel title={`Decision #${d.id}`} right={<Badge tone={statusTone(d.status)}>{d.status}</Badge>}>
        <h3 className="mb-2 text-[14px] text-fg">{d.title}</h3>
        <KV items={[
          ["Kind", d.kind], ["Proposed by", d.proposed_by], ["Created", dt(d.created_at)],
          ["Reviewed", d.reviewed_at ? `${dt(d.reviewed_at)} by ${d.reviewed_by}` : "-"], ["Review note", d.review_note ?? "-"],
        ]} />
        <div className="mt-3 text-[12px]"><span className="text-muted">Evidence: </span>
          {d.evidence.length ? d.evidence.map((e) => { const h = evidenceHref(e); return h ? <Link key={e} href={h} className="mono mr-2 text-accent hover:underline">{e}</Link> : <span key={e} className="mono mr-2">{e}</span>; }) : "none"}
        </div>
        <div className="mt-2 text-[12px]"><span className="text-muted">Expected impact: </span>
          {Object.entries(d.expected_impact).map(([k, v]) => <span key={k} className="mr-3"><span className="text-muted">{k.replace(/_/g, " ")}</span> <span className="num">{typeof v === "number" ? (Math.abs(v) <= 1 && k.includes("rate") || k.includes("probab") ? pct(v) : Math.abs(v) > 100 ? money(v) : num(v, 2)) : String(v)}</span></span>)}
        </div>
        {d.status === "pending" && (
          <div className="mt-3 border-t border-line pt-3">
            <textarea className="input h-16 w-full" maxLength={1000} placeholder="Review note (optional)" value={note} onChange={(e) => setNote(e.target.value)} disabled={!canReview} aria-label="Review note" />
            <div className="mt-2 flex gap-2">
              <button className="btn btn-primary" disabled={!canReview || m.loading} onClick={() => review("approve")}>Approve</button>
              <button className="btn btn-danger" disabled={!canReview || m.loading} onClick={() => review("reject")}>Reject</button>
              {!canReview && <span className="self-center text-[11.5px] text-muted">operator token required</span>}
            </div>
            {m.error && <div className="mt-2"><ErrorBox error={m.error} /></div>}
            <p className="mt-2 text-[11px] text-muted">Approval records the decision; it does not push anything to an external ERP (out of scope for this demo).</p>
          </div>
        )}
      </Panel>
      {list && <Panel title={`Payload: ${list[0]} (${list[1].length})`} pad={false}><RecordTable rows={list[1]} maxHeight={360} /></Panel>}
      <Panel title="Raw payload"><pre className="mono max-h-64 overflow-auto text-[11px] text-muted">{JSON.stringify(d.payload, null, 1).slice(0, 6000)}</pre></Panel>
    </div>
  );
}
