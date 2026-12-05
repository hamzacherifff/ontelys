import { expect, test } from "@playwright/test";

const PAGES: [string, RegExp][] = [
  ["/", /Executive overview/i],
  ["/demo/", /Guided demo/i],
  ["/sources/", /Data sources/i],
  ["/pipelines/", /Pipeline/i],
  ["/ontology/", /Ontology/i],
  ["/graph/", /Knowledge graph/i],
  ["/operations/", /Operations/i],
  ["/risk/", /Risk/i],
  ["/forecasting/", /Forecast/i],
  ["/models/", /Model/i],
  ["/simulator/", /Scenario simulator/i],
  ["/optimization/", /Optimization/i],
  ["/assistant/", /assistant/i],
  ["/decisions/", /Decision/i],
  ["/system/", /System/i],
];

for (const [path, title] of PAGES) {
  test(`page ${path} renders live data without errors`, async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto(path);
    await expect(page.locator("h1").first()).toHaveText(title);
    await expect(page.getByText("SYNTHETIC DATA").first()).toBeVisible();
    await page.waitForLoadState("networkidle");
    // Next.js renders an empty role=alert route announcer; only non-empty alerts are errors.
    await expect(page.locator("[role=alert]").filter({ hasText: /\S/ })).toHaveCount(0);
    expect(errors).toEqual([]);
  });
}

test("assistant answers with grounded numbers and a tool trace", async ({ page }) => {
  await page.goto("/assistant/");
  await page.getByRole("textbox").first().fill("Which suppliers are currently the highest risk?");
  await page.keyboard.press("Enter");
  await expect(page.getByText(/SUP-\d{3}/).first()).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(/grounded|verified/i).first()).toBeVisible();
});

test("simulator runs a supplier-outage scenario end to end", async ({ page }) => {
  await page.goto("/simulator/?preset=sup012");
  await page.getByRole("button", { name: /run simulation/i }).click();
  await expect(page.getByText("Mitigation helps in", { exact: true }).first()).toBeVisible({ timeout: 45_000 });
  await expect(page.locator("[role=alert]").filter({ hasText: /\S/ })).toHaveCount(0);
});
