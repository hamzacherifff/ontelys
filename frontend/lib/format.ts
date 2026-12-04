const nf0 = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 });
const nf2 = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });

export const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

export function num(v: unknown, digits = 0): string {
  if (!isNum(v)) return "-";
  return (digits === 0 ? nf0 : digits === 1 ? nf1 : nf2).format(v);
}
export function money(v: unknown, compact = false): string {
  if (!isNum(v)) return "-";
  if (compact) {
    const a = Math.abs(v);
    if (a >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
    if (a >= 1e3) return `${(v / 1e3).toFixed(1)}k`;
  }
  return nf0.format(v);
}
export function pct(v: unknown, digits = 1): string {
  if (!isNum(v)) return "-";
  return `${(v * 100).toFixed(digits)}%`;
}
export function dt(v: unknown): string {
  if (typeof v !== "string") return "-";
  return v.replace("T", " ").slice(0, 19);
}
export function seconds(v: unknown): string {
  if (!isNum(v)) return "-";
  return v < 1 ? `${(v * 1000).toFixed(0)} ms` : `${v.toFixed(1)} s`;
}
