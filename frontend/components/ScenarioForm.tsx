"use client";
import { useRefs } from "@/lib/refs";
import { Field } from "./ui";

export interface Scenario {
  name: string; failed_suppliers: string[]; failure_days: number; closed_warehouses: string[]; closure_days: number;
  demand_multiplier: number; demand_spike_region: string | null; demand_spike_category: string | null;
  transport_delay_days: number; transport_cost_multiplier: number; inventory_loss_pct: number; inventory_loss_warehouses: string[];
}
export const BASELINE: Scenario = {
  name: "baseline", failed_suppliers: [], failure_days: 21, closed_warehouses: [], closure_days: 7, demand_multiplier: 1,
  demand_spike_region: null, demand_spike_category: null, transport_delay_days: 0, transport_cost_multiplier: 1,
  inventory_loss_pct: 0, inventory_loss_warehouses: [],
};

function Multi({ options, value, onChange, label }: { options: { id: string; name: string }[]; value: string[]; onChange: (v: string[]) => void; label: string }) {
  return (
    <div className="flex max-h-28 flex-wrap gap-1 overflow-auto rounded border border-line p-1" role="group" aria-label={label}>
      {options.map((o) => {
        const on = value.includes(o.id);
        return (
          <button type="button" key={o.id} title={o.name} aria-pressed={on}
            onClick={() => onChange(on ? value.filter((x) => x !== o.id) : [...value, o.id])}
            className={`mono rounded px-1.5 py-0.5 text-[11px] ${on ? "bg-accent text-white" : "bg-white/5 text-muted hover:text-fg"}`}>{o.id}</button>
        );
      })}
    </div>
  );
}

export function ScenarioForm({ value, onChange }: { value: Scenario; onChange: (s: Scenario) => void }) {
  const sups = useRefs("Supplier");
  const whs = useRefs("Warehouse");
  const prds = useRefs("Product");
  const regions = [...new Set(whs.map((w) => w.region).filter(Boolean))] as string[];
  const cats = [...new Set(prds.map((p) => p.category).filter(Boolean))] as string[];
  const set = <K extends keyof Scenario>(k: K, v: Scenario[K]) => onChange({ ...value, [k]: v });
  return (
    <div className="space-y-3">
      <Field label="Scenario name"><input className="input" value={value.name} maxLength={60} onChange={(e) => set("name", e.target.value)} /></Field>
      <Field label="Supplier failure: unavailable suppliers"><Multi label="failed suppliers" options={sups} value={value.failed_suppliers} onChange={(v) => set("failed_suppliers", v)} /></Field>
      <Field label={`Failure duration: ${value.failure_days} days`}><input type="range" min={1} max={120} value={value.failure_days} onChange={(e) => set("failure_days", Number(e.target.value))} /></Field>
      <Field label="Warehouse closure"><Multi label="closed warehouses" options={whs} value={value.closed_warehouses} onChange={(v) => set("closed_warehouses", v.slice(0, 5))} /></Field>
      <Field label={`Closure duration: ${value.closure_days} days`}><input type="range" min={1} max={60} value={value.closure_days} onChange={(e) => set("closure_days", Number(e.target.value))} /></Field>
      <div className="grid grid-cols-3 gap-2">
        <Field label={`Demand × ${value.demand_multiplier.toFixed(2)}`}><input type="range" min={0.5} max={3} step={0.05} value={value.demand_multiplier} onChange={(e) => set("demand_multiplier", Number(e.target.value))} /></Field>
        <Field label="in region">
          <select className="input" value={value.demand_spike_region ?? ""} onChange={(e) => set("demand_spike_region", e.target.value || null)}><option value="">all</option>{regions.map((r) => <option key={r}>{r}</option>)}</select>
        </Field>
        <Field label="category">
          <select className="input" value={value.demand_spike_category ?? ""} onChange={(e) => set("demand_spike_category", e.target.value || null)}><option value="">all</option>{cats.map((r) => <option key={r}>{r}</option>)}</select>
        </Field>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <Field label={`Extra transport delay: ${value.transport_delay_days} d`}><input type="range" min={0} max={30} value={value.transport_delay_days} onChange={(e) => set("transport_delay_days", Number(e.target.value))} /></Field>
        <Field label={`Freight cost × ${value.transport_cost_multiplier.toFixed(2)}`}><input type="range" min={0.5} max={3} step={0.05} value={value.transport_cost_multiplier} onChange={(e) => set("transport_cost_multiplier", Number(e.target.value))} /></Field>
      </div>
      <Field label={`Inventory loss (shortage/spoilage): ${(value.inventory_loss_pct * 100).toFixed(0)}% at`}>
        <input type="range" min={0} max={0.8} step={0.05} value={value.inventory_loss_pct} onChange={(e) => set("inventory_loss_pct", Number(e.target.value))} />
        <Multi label="inventory loss warehouses" options={whs} value={value.inventory_loss_warehouses} onChange={(v) => set("inventory_loss_warehouses", v)} />
      </Field>
    </div>
  );
}
