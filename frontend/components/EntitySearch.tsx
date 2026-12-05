"use client";
import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { TYPE_COLORS } from "./GraphView";

interface Hit { id: string; type: string; title: string }
export function EntitySearch({ onPick, placeholder = "Search suppliers, warehouses, products, shipments...", autoFocus, initial = "" }: {
  onPick: (id: string) => void; placeholder?: string; autoFocus?: boolean; initial?: string;
}) {
  const [q, setQ] = useState(initial);
  const [hits, setHits] = useState<Hit[]>([]);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [active, setActive] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const shown = q.trim() ? hits : [];
  useEffect(() => {
    const term = q.trim();
    if (term.length < 1) return;
    const ctl = new AbortController();
    const t = setTimeout(() => {
      api<Hit[]>(`/ontology/search?q=${encodeURIComponent(term.slice(0, 64))}`, { signal: ctl.signal })
        .then((h) => { setHits(h); setErr(null); setActive(0); })
        .catch((e: Error) => { if (e.name !== "AbortError") setErr(e.message); });
    }, 160);
    return () => { clearTimeout(t); ctl.abort(); };
  }, [q]);
  useEffect(() => {
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);
  const pick = (id: string) => { onPick(id); setOpen(false); setQ(id); };
  return (
    <div ref={box} className="relative w-full max-w-md">
      <input className="input w-full" value={q} placeholder={placeholder} autoFocus={autoFocus} aria-label="Search entities"
        onChange={(e) => { setQ(e.target.value); setOpen(true); }} onFocus={() => setOpen(true)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { setActive((a) => Math.min(a + 1, shown.length - 1)); e.preventDefault(); }
          if (e.key === "ArrowUp") { setActive((a) => Math.max(a - 1, 0)); e.preventDefault(); }
          if (e.key === "Enter") { if (shown[active]) pick(shown[active].id); else if (q.trim()) pick(q.trim().toUpperCase()); }
          if (e.key === "Escape") setOpen(false);
        }} />
      {open && (shown.length > 0 || err) && (
        <ul role="listbox" className="absolute z-30 mt-1 max-h-80 w-full overflow-auto rounded border border-line bg-panel2 shadow-lg">
          {err && <li className="px-2 py-1.5 text-xs text-bad">{err}</li>}
          {shown.map((h, i) => (
            <li key={h.id} role="option" aria-selected={i === active} onMouseDown={() => pick(h.id)}
              className={`flex cursor-pointer items-center gap-2 px-2 py-1.5 text-[12px] ${i === active ? "bg-accent/15" : "hover:bg-white/5"}`}>
              <span className="inline-block h-2 w-2 rounded-full" style={{ background: TYPE_COLORS[h.type] ?? "#888" }} />
              <span className="mono w-24 shrink-0">{h.id}</span>
              <span className="truncate text-muted">{h.title}</span>
              <span className="ml-auto text-[10.5px] text-muted">{h.type}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
