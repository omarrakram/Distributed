// Live system feed over WebSocket with automatic reconnection (exponential backoff + jitter)
// and REST back-fill of events missed while disconnected.
import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "./client";
import { backoffDelay } from "../lib/format";
import type { Metrics, Scaling, SystemEvent, Worker } from "./types";

export type ConnState = "connecting" | "open" | "closed";

interface LiveState {
  conn: ConnState;
  metrics: Metrics | null;
  workers: Worker[] | null;
  scaling: Scaling | null;
  events: SystemEvent[];
  lastMessageAt: number | null;
  reconnects: number;
}

const MAX_EVENTS = 400;
const LiveContext = createContext<LiveState | null>(null);

export function mergeEvents(existing: SystemEvent[], incoming: SystemEvent[], max = MAX_EVENTS): SystemEvent[] {
  const seen = new Set(existing.map((e) => e.id));
  const fresh = incoming.filter((e) => !seen.has(e.id));
  if (!fresh.length) return existing;
  return [...existing, ...fresh].sort((a, b) => b.id - a.id).slice(0, max);
}

function wsUrl(): string {
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${window.location.host}/ws`;
}

export function LiveProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<LiveState>({
    conn: "connecting", metrics: null, workers: null, scaling: null, events: [], lastMessageAt: null, reconnects: 0,
  });
  const lastEventId = useRef(0);
  const attempt = useRef(0);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let ping: ReturnType<typeof setInterval> | undefined;
    let disposed = false;

    const backfill = async () => {
      try {
        const query = lastEventId.current ? { after_id: lastEventId.current, limit: 500 } : { limit: 150 };
        const rows = await api<SystemEvent[]>("/events", { query });
        if (rows.length) {
          lastEventId.current = Math.max(lastEventId.current, ...rows.map((r) => r.id));
          setState((s) => ({ ...s, events: mergeEvents(s.events, rows) }));
        }
      } catch {
        /* API unreachable: the socket reconnect loop will retry */
      }
    };

    const connect = () => {
      if (disposed) return;
      setState((s) => ({ ...s, conn: "connecting" }));
      ws = new WebSocket(wsUrl());
      ws.onopen = () => {
        attempt.current = 0;
        setState((s) => ({ ...s, conn: "open" }));
        void backfill();
        ping = setInterval(() => ws?.readyState === WebSocket.OPEN && ws.send(JSON.stringify({ type: "ping" })), 20_000);
      };
      ws.onmessage = (msg) => {
        const data = JSON.parse(msg.data);
        setState((s) => {
          const next = { ...s, lastMessageAt: Date.now() };
          if (data.type === "metrics") next.metrics = data.data;
          else if (data.type === "workers") next.workers = data.data;
          else if (data.type === "scaling") next.scaling = data.data;
          else if (data.type === "events") {
            const items: SystemEvent[] = data.items;
            if (items.length) lastEventId.current = Math.max(lastEventId.current, ...items.map((e) => e.id));
            next.events = mergeEvents(s.events, items);
          }
          return next;
        });
      };
      ws.onclose = () => {
        if (ping) clearInterval(ping);
        if (disposed) return;
        attempt.current += 1;
        setState((s) => ({ ...s, conn: "closed", reconnects: s.reconnects + 1 }));
        timer = setTimeout(connect, backoffDelay(attempt.current));
      };
      ws.onerror = () => ws?.close();
    };

    void backfill();
    connect();
    return () => {
      disposed = true;
      if (timer) clearTimeout(timer);
      if (ping) clearInterval(ping);
      ws?.close();
    };
  }, []);

  const value = useMemo(() => state, [state]);
  return <LiveContext.Provider value={value}>{children}</LiveContext.Provider>;
}

export function useLive(): LiveState {
  const ctx = useContext(LiveContext);
  if (!ctx) throw new Error("useLive must be used inside <LiveProvider>");
  return ctx;
}
