import { describe, expect, it } from "vitest";
import { mergeEvents } from "./live";
import type { SystemEvent } from "./types";

const ev = (id: number): SystemEvent => ({
  id, ts: new Date(id * 1000).toISOString(), severity: "INFO", component: "broker", event_type: "task.assigned",
  message: `event ${id}`, task_id: null, worker_id: null, namespace: null, details: {},
});

describe("mergeEvents", () => {
  it("deduplicates by id and keeps newest first", () => {
    const merged = mergeEvents([ev(3), ev(2)], [ev(2), ev(5), ev(4)]);
    expect(merged.map((e) => e.id)).toEqual([5, 4, 3, 2]);
  });

  it("returns the same array when nothing is new (no re-render)", () => {
    const existing = [ev(1)];
    expect(mergeEvents(existing, [ev(1)])).toBe(existing);
  });

  it("bounds memory to the configured maximum", () => {
    const many = Array.from({ length: 50 }, (_, i) => ev(i + 1));
    expect(mergeEvents([], many, 10)).toHaveLength(10);
    expect(mergeEvents([], many, 10)[0].id).toBe(50);
  });
});
