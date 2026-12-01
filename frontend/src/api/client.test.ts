import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, buildQuery, setAdminToken } from "./client";

afterEach(() => {
  vi.restoreAllMocks();
  setAdminToken(null);
});

describe("buildQuery", () => {
  it("skips empty values and repeats array parameters", () => {
    expect(buildQuery({ status: ["PENDING", "FAILED"], type: "", limit: 25, q: undefined })).toBe(
      "?status=PENDING&status=FAILED&limit=25",
    );
    expect(buildQuery({})).toBe("");
  });
});

describe("api()", () => {
  it("maps the error envelope onto ApiError", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ error: { code: "idempotency_conflict", message: "key reused" } }), { status: 409 }),
    );
    await expect(api("/tasks", { body: { type: "delay" } })).rejects.toMatchObject({
      status: 409, code: "idempotency_conflict", message: "key reused",
    });
    await expect(api("/tasks", { body: {} })).rejects.toBeInstanceOf(ApiError);
  });

  it("sends the admin token only for admin calls", async () => {
    const spy = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response("{}", { status: 200 }));
    setAdminToken("secret");
    await api("/scaling/mode", { body: { mode: "auto" }, admin: true });
    await api("/metrics");
    const first = spy.mock.calls[0][1] as RequestInit;
    const second = spy.mock.calls[1][1] as RequestInit;
    expect((first.headers as Record<string, string>)["X-Admin-Token"]).toBe("secret");
    expect((second.headers as Record<string, string>)["X-Admin-Token"]).toBeUndefined();
    expect(spy.mock.calls[0][0]).toBe("/api/v1/scaling/mode");
  });
});
