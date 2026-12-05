"use client";
import { useCallback, useEffect, useRef, useState } from "react";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");
const TOKEN_KEY = "ontelys.operatorToken";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}
export function setToken(t: string | null) {
  if (t) window.localStorage.setItem(TOKEN_KEY, t);
  else window.localStorage.removeItem(TOKEN_KEY);
  window.dispatchEvent(new Event("ontelys-token"));
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T = unknown>(path: string, init?: { method?: string; body?: unknown; signal?: AbortSignal }): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (init?.body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api${path}`, {
      method: init?.method ?? (init?.body !== undefined ? "POST" : "GET"),
      headers,
      body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
      signal: init?.signal,
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, `API unreachable at ${API_URL}. It may be waking up (free hosting tiers sleep when idle) - retry in ~30 s.`);
  }
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, msg);
  }
  return (await res.json()) as T;
}

export interface ApiState<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
}

/** GET a resource; re-fetches when `path` changes. Pass null to skip.
 *  Data is tagged with the path it came from, so a component never sees the previous path's payload
 *  while the new one is loading (avoids rendering a stale shape after a tab or filter change). */
export function useApi<T = unknown>(path: string | null): ApiState<T> {
  const [res, setRes] = useState<{ path: string; data: T } | null>(null);
  const [err, setErr] = useState<{ path: string; error: string } | null>(null);
  const [tick, setTick] = useState(0);
  // Loading is derived (no synchronous setState in the effect): a request key is "done" once settled.
  const key = path === null ? null : `${tick}|${path}`;
  const [doneKey, setDoneKey] = useState<string | null>(null);
  useEffect(() => {
    if (path === null) return;
    const ctl = new AbortController();
    const k = `${tick}|${path}`;
    api<T>(path, { signal: ctl.signal })
      .then((d) => { setRes({ path, data: d }); setErr(null); })
      .catch((e: Error) => {
        if (e.name !== "AbortError") setErr({ path, error: e.message });
      })
      .finally(() => {
        if (!ctl.signal.aborted) setDoneKey(k);
      });
    return () => ctl.abort();
  }, [path, tick]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return {
    data: res && res.path === path ? res.data : null,
    error: err && err.path === path ? err.error : null,
    loading: key !== null && doneKey !== key,
    reload,
  };
}

/** Imperative POST with loading/error state (used for solvers, simulations, approvals). */
export function useMutation<T = unknown>() {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const seq = useRef(0);
  const run = useCallback(async (path: string, body: unknown = {}): Promise<T | null> => {
    const id = ++seq.current;
    setLoading(true);
    setError(null);
    try {
      const d = await api<T>(path, { body });
      if (id === seq.current) setData(d);
      return d;
    } catch (e) {
      if (id === seq.current) setError((e as Error).message);
      return null;
    } finally {
      if (id === seq.current) setLoading(false);
    }
  }, []);
  return { data, error, loading, run, setData };
}

export function useToken(): string | null {
  const [t, setT] = useState<string | null>(null);
  useEffect(() => {
    const sync = () => setT(getToken());
    sync();
    window.addEventListener("ontelys-token", sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener("ontelys-token", sync);
      window.removeEventListener("storage", sync);
    };
  }, []);
  return t;
}
