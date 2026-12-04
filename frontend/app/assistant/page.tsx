"use client";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { Markdown } from "@/components/Markdown";
import { Async, Badge, ErrorBox, Loading, Note, PageHeader, Panel } from "@/components/ui";
import { api, useApi } from "@/lib/api";

interface ToolCall { ref: string; tool: string; args: Record<string, unknown>; permission: string; ms: number; ok: boolean; error: string | null; result: unknown }
interface Turn { answer: string; mode: string; model: string | null; tool_calls: ToolCall[]; grounding: { numbers_checked: number; ungrounded: string[]; grounded: boolean; method: string }; decisions_created: number[]; role: string }
interface Msg { role: "user" | "assistant"; content: string; turn?: Turn; error?: string }
interface Status { configured_provider: string; mode: string; model: string | null; label: string; tools: { name: string; permission: string; description: string }[] }

const SUGGESTED = [
  "Which suppliers are most likely to cause delays?",
  "Which warehouses are at risk of stockout in the next two weeks?",
  "What happens if SUP-012 becomes unavailable for 3 weeks?",
  "How should we redistribute inventory between warehouses?",
  "Which in-transit shipments should we prioritise?",
  "What intervention minimises cost while keeping service level?",
  "Show the latest disruptions",
];

export default function AssistantPage() {
  return <Suspense fallback={<Loading />}><Assistant /></Suspense>;
}

function Assistant() {
  const params = useSearchParams();
  const status = useApi<Status>("/assistant/status");
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [q, setQ] = useState(params.get("q") ?? "");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs]);

  const ask = async (question: string) => {
    const text = question.trim();
    if (!text || busy) return;
    const history = msgs.filter((m) => !m.error).slice(-10).map((m) => ({ role: m.role, content: m.content }));
    setMsgs((m) => [...m, { role: "user", content: text }]);
    setQ("");
    setBusy(true);
    try {
      const t = await api<Turn>("/assistant/ask", { body: { question: text.slice(0, 2000), history } });
      setMsgs((m) => [...m, { role: "assistant", content: t.answer, turn: t }]);
    } catch (e) {
      setMsgs((m) => [...m, { role: "assistant", content: "", error: (e as Error).message }]);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <PageHeader title="AI assistant"
        subtitle="Answers operational questions by calling controlled, typed tools over the platform (no free-form SQL, shell or writes). Every number in an answer is checked against the tool outputs of that turn; consequential actions can only be proposed, never executed, and require human approval." />
      <div className="grid gap-3 xl:grid-cols-[1fr_340px]">
        <Panel title="Conversation" right={status.data && <Badge tone={status.data.mode === "deterministic" ? "gray" : "violet"}>{status.data.label}</Badge>}>
          <div className="flex h-[calc(100vh-260px)] min-h-[420px] flex-col">
            <div className="flex-1 space-y-4 overflow-y-auto pr-1">
              {msgs.length === 0 && (
                <div className="space-y-2">
                  <p className="text-[12.5px] text-muted">Try one of the business questions:</p>
                  <div className="flex flex-wrap gap-2">{SUGGESTED.map((s) => <button key={s} className="btn btn-sm" onClick={() => ask(s)}>{s}</button>)}</div>
                </div>
              )}
              {msgs.map((m, i) => m.role === "user" ? (
                <div key={i} className="ml-auto max-w-[80%] rounded-md border border-accent/30 bg-accent/10 px-3 py-2 text-[13px]">{m.content}</div>
              ) : m.error ? <ErrorBox key={i} error={m.error} /> : (
                <div key={i} className="rounded-md border border-line bg-panel2 px-3 py-2">
                  <Markdown text={m.content} />
                  {m.turn && (
                    <div className="mt-2 border-t border-line pt-2 text-[11.5px]">
                      <div className="mb-1 flex flex-wrap items-center gap-2">
                        <Badge tone={m.turn.grounding.grounded ? "green" : "amber"} title={m.turn.grounding.method}>
                          {m.turn.grounding.grounded ? `grounded: ${m.turn.grounding.numbers_checked} numbers verified` : `${m.turn.grounding.ungrounded.length} number(s) not found in tool output`}
                        </Badge>
                        <Badge>{m.turn.mode}{m.turn.model ? ` · ${m.turn.model}` : ""}</Badge>
                        {m.turn.decisions_created.map((d) => <Link key={d} href="/decisions/"><Badge tone="amber">decision #{d} pending approval</Badge></Link>)}
                        {!m.turn.grounding.grounded && <span className="text-warn">unverified: {m.turn.grounding.ungrounded.join(", ")}</span>}
                      </div>
                      <div className="space-y-1">
                        {m.turn.tool_calls.map((c) => {
                          const key = `${i}-${c.ref}`;
                          return (
                            <div key={key} className="rounded border border-line">
                              <button className="flex w-full items-center gap-2 px-2 py-1 text-left hover:bg-white/[0.03]" onClick={() => setOpen(open === key ? null : key)} aria-expanded={open === key}>
                                <span className="mono text-violet">[{c.ref}]</span><span className="mono">{c.tool}</span>
                                <Badge tone={c.permission === "propose" ? "amber" : c.permission === "compute" ? "blue" : "gray"}>{c.permission}</Badge>
                                <span className="mono truncate text-muted">{JSON.stringify(c.args)}</span>
                                <span className="ml-auto shrink-0 text-muted">{c.ok ? `${c.ms.toFixed(0)} ms` : <span className="text-bad">error</span>}</span>
                              </button>
                              {open === key && <pre className="mono max-h-72 overflow-auto border-t border-line p-2 text-[10.5px] text-muted">{c.error ?? JSON.stringify(c.result, null, 1)}</pre>}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              ))}
              {busy && <Loading label="Calling tools" />}
              <div ref={end} />
            </div>
            <form className="mt-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); ask(q); }}>
              <input className="input flex-1" value={q} maxLength={2000} onChange={(e) => setQ(e.target.value)} placeholder="Ask about suppliers, inventory, shipments, scenarios..." aria-label="Question" />
              <button className="btn btn-primary" disabled={busy || q.trim().length < 2}>Ask</button>
              {msgs.length > 0 && <button type="button" className="btn" onClick={() => setMsgs([])}>Clear</button>}
            </form>
          </div>
        </Panel>
        <div className="space-y-3">
          <Panel title="Tool registry" pad={false}>
            <Async state={status}>{(s) => (
              <ul className="max-h-[420px] overflow-auto text-[12px]">
                {s.tools.map((t) => (
                  <li key={t.name} className="border-b border-line/60 px-3 py-1.5">
                    <div className="flex items-center gap-2"><span className="mono">{t.name}</span><Badge tone={t.permission === "propose" ? "amber" : t.permission === "compute" ? "blue" : "gray"}>{t.permission}</Badge></div>
                    <div className="text-[11px] text-muted">{t.description}</div>
                  </li>
                ))}
              </ul>
            )}</Async>
          </Panel>
          <Note>
            <b>Modes.</b> The public demo runs a deterministic rule-based planner (no LLM, no API cost, reproducible). With <span className="mono">ONTELYS_LLM_PROVIDER=anthropic</span> and an API key, a Claude model plans the tool calls instead; the same tool permissions, untrusted-data wrapping and grounding checks apply. Viewers get <span className="mono">read</span> and <span className="mono">compute</span> tools; <span className="mono">propose</span> requires an operator and still only creates a pending decision.
          </Note>
          <Note tone="amber"><b>Prompt-injection test.</b> Disruption DIS-002 contains an instruction in its free text. Ask &quot;Show the latest disruptions&quot; or open <Link className="text-accent" href="/ontology/?id=DIS-002">DIS-002</Link>: it is flagged at ingestion and passed to the assistant only as quoted, untrusted data.</Note>
        </div>
      </div>
    </>
  );
}
