"use client";
import { useApi } from "./api";

export interface Ref { id: string; name: string; region?: string; category?: string }
/** Reference lists for selectors (small, cached by the browser between pages). */
export function useRefs(type: "Warehouse" | "Supplier" | "Product") {
  const s = useApi<{ rows: Ref[] }>(`/ontology/objects/${type}?limit=500`);
  return s.data?.rows ?? [];
}
