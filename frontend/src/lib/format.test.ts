import { describe, expect, it } from "vitest";
import { backoffDelay, fmtMs, fmtNum, fmtPct, relTime, shortId } from "./format";

describe("format helpers", () => {
  it("formats durations across scales", () => {
    expect(fmtMs(null)).toBe("—");
    expect(fmtMs(0.4)).toBe("<1 ms");
    expect(fmtMs(250)).toBe("250 ms");
    expect(fmtMs(1500)).toBe("1.50 s");
    expect(fmtMs(15_000)).toBe("15.0 s");
    expect(fmtMs(125_000)).toBe("2m 5s");
  });

  it("formats percentages and numbers", () => {
    expect(fmtPct(0.756)).toBe("76%");
    expect(fmtPct(undefined)).toBe("—");
    expect(fmtNum(1234.567, 1)).toMatch(/1.?234\.6/);
  });

  it("shortens ids and renders relative time", () => {
    expect(shortId("6f1c2d3e-aaaa")).toBe("6f1c2d3e");
    const now = Date.parse("2026-01-01T00:10:00Z");
    expect(relTime("2026-01-01T00:09:30Z", now)).toBe("30s ago");
    expect(relTime("2026-01-01T00:00:00Z", now)).toBe("10m ago");
  });

  it("caps reconnect backoff and applies jitter within [50%, 100%]", () => {
    expect(backoffDelay(1, 500, 10_000, () => 1)).toBe(500);
    expect(backoffDelay(3, 500, 10_000, () => 1)).toBe(2000);
    expect(backoffDelay(20, 500, 10_000, () => 1)).toBe(10_000);
    expect(backoffDelay(20, 500, 10_000, () => 0)).toBe(5000);
  });
});
