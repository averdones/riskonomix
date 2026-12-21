import { expect, test } from "@playwright/test";

test.use({ baseURL: "http://127.0.0.1:8011" });

const example = "Risk-based screening vs. standard of care";

test("anonymous workspaces, busy state, CEAC and session termination", async ({
  page,
  browser,
  baseURL,
}) => {
  const other = await browser.newPage({ baseURL });
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const title = page.getByRole("textbox", { name: "Experiment name" });
  await page.goto("/");
  await expect(
    page.getByRole("button", { name: "Demo", exact: true }),
  ).toBeVisible();
  await expect(title).toHaveValue(example);
  const table = page.getByRole("table", { name: "Strategies" });
  await expect(table).not.toContainText(/illustrative|conventional screening/i);
  const rows = table.getByRole("row");
  await expect(rows).toHaveCount(4);
  const reference = rows.filter({ hasText: "Standard of care" });
  await expect(reference).toContainText("Baseline");
  await expect(reference).toContainText("Ages 50–74 · every 2 years");
  for (const [model, auc, price, cutoffs] of [
    ["Model A", "0.65", "$25", "20 / 50 / 85"],
    ["Model B", "0.75", "$150", "25 / 50 / 75"],
  ]) {
    const row = rows.filter({ hasText: model });
    await expect(row).toContainText(`AUC ${auc}`);
    await expect(row).toContainText(`${price} per assessment`);
    await expect(row).toContainText("Intervals 4 / 3 / 2 / 1 yr");
    await expect(row).toContainText(`Percentiles ${cutoffs}`);
  }
  await expect(
    page.getByRole("switch", { name: "Sensitivity analyses" }),
  ).toHaveCount(0);
  await expect(page.getByRole("radio", { name: "Detailed" })).toHaveCount(0);
  await page.getByRole("button", { name: /^Population/ }).click();
  const population = page.getByRole("dialog", { name: "Population" });
  await expect(population.getByText(/demo allows up to 2,000/)).toBeVisible();
  await expect(population.getByText("Research", { exact: true })).toHaveCount(
    0,
  );
  await population.getByRole("button", { name: "Done" }).click();
  const saved = page.waitForResponse(
    (r) => r.url().endsWith("/api/draft") && r.request().method() === "PUT",
  );
  await title.fill("Visitor A");
  expect((await saved).ok()).toBeTruthy();
  await page.reload();
  await expect(title).toHaveValue("Visitor A");
  await page.getByRole("button", { name: "Run simulation" }).click();
  await expect(
    page.getByRole("button", { name: "Cancel simulation" }),
  ).toBeVisible();
  await other.goto("/");
  await expect(other.getByText(/Another visitor/)).toBeVisible();
  await expect(
    other.getByRole("textbox", { name: "Experiment name" }),
  ).not.toHaveValue("Visitor A");
  await other.getByRole("button", { name: "Run simulation" }).click();
  await expect(other.getByText(/demo is busy/)).toBeVisible();
  await other.getByRole("link", { name: "Results", exact: true }).click();
  await expect(other.getByText("No results yet")).toBeVisible();
  await page
    .getByRole("tab", { name: "Uncertainty" })
    .click({ timeout: 90000 });
  await expect(
    page.getByRole("heading", {
      name: "Cost-effectiveness acceptability curves",
    }),
  ).toBeVisible();
  const chart = page.getByRole("figure", {
    name: "Cost-effectiveness acceptability curves",
  });
  for (const label of ["Standard of care", "Model A", "Model B"]) {
    await expect(chart).toContainText(label);
  }
  await other.getByRole("button", { name: "Check availability" }).click();
  await expect(other.getByText(/Another visitor/)).toHaveCount(0);
  await page.getByRole("button", { name: "Export", exact: true }).click();
  const download = page.waitForEvent("download");
  await page.getByRole("menuitem", { name: "Reproducibility bundle" }).click();
  expect((await download).suggestedFilename()).toMatch(/bundle.zip$/);
  const requests: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/api/")) requests.push(r.url());
  });
  await page.waitForTimeout(3200);
  expect(requests).toEqual([]);
  const sibling = await page.context().newPage();
  await sibling.goto("/");
  await expect(
    sibling.getByRole("textbox", { name: "Experiment name" }),
  ).toHaveValue("Visitor A");
  await page.getByRole("button", { name: "Demo", exact: true }).click();
  await expect(
    page.getByRole("link", { name: /unrestricted/ }),
  ).toHaveAttribute("href", "https://github.com/averdones/riskonomix#quick-start");
  await page.getByRole("button", { name: "End session" }).click();
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: "End session" })
    .click();
  await expect(
    sibling.getByRole("button", { name: "Start a new session" }),
  ).toBeVisible();
  await sibling.close();
  await page.getByRole("button", { name: "Start a new session" }).click();
  await expect(title).toHaveValue(example);
  await page.setViewportSize({ width: 375, height: 800 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await other.close();
  expect(errors).toEqual([]);
});

test("lost session stops autosave until the visitor starts over", async ({
  page,
  context,
}) => {
  await page.goto("/");
  const title = page.getByRole("textbox", { name: "Experiment name" });
  await expect(title).toBeVisible();
  await context.clearCookies();
  await title.fill("Stale settings");
  await page.getByRole("button", { name: "Start a new session" }).click();
  await expect(title).toHaveValue(example);
});
