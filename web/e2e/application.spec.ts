import { test, expect } from "@playwright/test";

test("mixed models, policy variants, real simulation, results and reanalysis", async ({
  page,
  request,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const catalog = await (await request.get("/api/catalog")).json();
  const c = catalog.defaults;
  c.population.cohort_n = 10;
  c.population.replications = 2;
  c.population.calibration_n = 200;
  c.population.validation_n = 200;
  c.clinical_calibration.reference_tumors = 400;
  c.detection_calibration.reference_histories = 1000;
  c.detection_calibration.validation_histories = 1000;
  c.prediction.bootstrap_samples = 5;
  c.psa.draws = 5;
  c.execution.workers = 1;
  c.execution.chunk_size = 7;
  await request.put("/api/draft", { data: { configuration: c } });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Start with a prediction model." }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Compare models", exact: true })
    .click();
  await page.getByRole("button", { name: "Add prediction model" }).click();
  await page.getByLabel("Model name", { exact: true }).fill("Uploaded ROC");
  await page.getByRole("button", { name: "ROC", exact: true }).click();
  await page.locator("input[type=file]").setInputFiles({
    name: "curve.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("fpr,tpr\n0,0\n0.2,0.7\n0.5,0.9\n1,1\n"),
  });
  await expect(page.getByRole("button", { name: "Save model" })).toBeEnabled();
  await page.getByRole("button", { name: "Save model" }).click();
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page.getByRole("button", { name: "Add policy" }).first().click();
  await page.getByLabel("Policy name").fill("Alternative ages");
  await page.getByLabel("Start age (years)").fill("55");
  await page.getByRole("button", { name: "Save policy" }).click();
  await expect(
    page.getByText("Alternative ages", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await expect(
    page.getByRole("switch", { name: "Enable price PSA" }),
  ).toHaveAttribute("aria-checked", "true");
  await expect(
    page.getByRole("switch", { name: "Save detailed research artifacts" }),
  ).toHaveAttribute("aria-checked", "false");
  await page.getByRole("button", { name: "Simulate", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Cancel simulation" }),
  ).toBeVisible();
  await page.reload(); // The worker survives the browser's lifecycle.
  await page.getByRole("button", { name: "Runs", exact: true }).click();
  await page.getByRole("button", { name: "Open run" }).first().click();
  await expect(page.getByRole("heading", { name: "At a glance" })).toBeVisible({
    timeout: 90_000,
  });
  await expect(page.locator(".chart svg.marks")).toBeVisible();
  await expect(
    page.getByText("Alternative ages", { exact: false }).first(),
  ).toBeVisible();
  const report = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download report" }).click();
  expect((await report).suggestedFilename()).toMatch(/\.html$/);
  await page
    .getByRole("button", { name: "Cost effectiveness", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Cost effectiveness", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Change comparisons" }).click();
  await page
    .getByLabel("Willingness to pay per QALY (2018 USD)")
    .fill("0, 75000");
  await page.getByRole("button", { name: "Recalculate comparisons" }).click();
  await expect(page.getByRole("heading", { name: "At a glance" })).toBeVisible({
    timeout: 45_000,
  });
  await expect(page.getByLabel("Willingness to pay / QALY")).toHaveValue(
    "75000",
  );
  expect(errors).toEqual([]);
});

test("mobile advanced controls and storage remain usable", async ({
  page,
  request,
}) => {
  const c = (await (await request.get("/api/catalog")).json()).defaults;
  await request.put("/api/draft", { data: { configuration: c } });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.getByText("10,000", { exact: false })).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await page.getByRole("button", { name: "Advanced settings" }).click();
  await page.getByRole("button", { name: "Economics", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Economics", exact: true }),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await page
    .getByRole("button", { name: "Storage and application information" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Your storage" }),
  ).toBeVisible();
  await expect(page.getByText("Host folder", { exact: true })).toBeVisible();
});
