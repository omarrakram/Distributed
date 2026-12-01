import { expect, test, type Page } from "@playwright/test";

const ADMIN = process.env.DTQ_E2E_ADMIN_TOKEN ?? "dev-admin-token";
test.describe.configure({ mode: "serial" });

async function unlock(page: Page) {
  await page.getByRole("button", { name: /Unlock/ }).first().click();
  await page.getByLabel("Admin token").fill(ADMIN);
  await page.getByRole("dialog").getByRole("button", { name: "Unlock" }).click();
  await expect(page.getByRole("button", { name: /Admin/ })).toBeVisible();
}

test("overview shows a healthy system with live data", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "System overview" })).toBeVisible();
  await expect(page.getByTestId("ws-status")).toContainText("Live");
  await expect(page.getByText(/System (healthy|degraded)/)).toBeVisible();
  const active = page.locator("text=Active workers").locator("..").locator("..");
  await expect(active).toContainText(/[3-9]/);
});

test("architecture renders every component and at least three workers", async ({ page }) => {
  await page.goto("/architecture");
  for (const kind of ["api", "broker", "database", "autoscaler", "agent"]) {
    await expect(page.getByTestId(`node-${kind}`).first()).toBeVisible();
  }
  await expect.poll(async () => page.getByTestId("node-worker").count()).toBeGreaterThanOrEqual(3);
});

test("a task submitted from the UI is executed and inspectable", async ({ page }) => {
  await page.goto("/tasks");
  await page.getByLabel("Task type").selectOption("sha256");
  await page.getByLabel("Payload").fill('{"data": "e2e-test", "iterations": 5000}');
  await page.getByRole("button", { name: "Submit task" }).click();
  await expect(page.getByText(/accepted \(PENDING\)/)).toBeVisible();
  await page.getByLabel("Filter by type").selectOption("sha256");
  await page.getByTestId("tasks-table").locator("tbody tr").first().click();
  const drawer = page.getByRole("dialog");
  await expect(drawer.getByText("COMPLETED").first()).toBeVisible({ timeout: 45_000 });
  await expect(drawer.getByText("Committed result")).toBeVisible();
  await expect(drawer.getByText("Lifecycle transitions")).toBeVisible();
  await expect(drawer.getByText("result committed")).toBeVisible();
});

test("workers page lists live workers with controls", async ({ page }) => {
  await page.goto("/workers");
  await expect.poll(async () => page.getByTestId("worker-card").count()).toBeGreaterThanOrEqual(3);
  await expect(page.getByTestId("worker-card").first().getByRole("button", { name: /Kill/ })).toBeVisible();
});

test("logs can be filtered by severity", async ({ page }) => {
  await page.goto("/logs");
  await expect(page.getByTestId("event-list").locator("li").first()).toBeVisible();
  await page.getByRole("button", { name: "INFO", exact: true }).click();
  await expect(page.getByTestId("event-list").locator("li").first()).toContainText("INFO");
});

test("analytics shows per-type execution statistics", async ({ page }) => {
  await page.goto("/analytics");
  await expect(page.getByText("Execution time by task type")).toBeVisible();
  await expect(page.getByRole("cell", { name: "sha256" })).toBeVisible();
});

test("admin can run demo scenario C (retry exhaustion) from the dashboard", async ({ page }) => {
  await page.goto("/demo");
  await unlock(page);
  await page.getByTestId("scenario-C").getByRole("button", { name: "Run" }).click();
  const run = page.getByTestId("demo-run");
  await expect(run).toBeVisible();
  await expect(run.getByText("PASSED", { exact: false }).first()).toBeVisible({ timeout: 90_000 });
  await expect(run).toContainText("FAILED after 3 attempts");
});
