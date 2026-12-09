import {
  test,
  expect,
  type APIRequestContext,
  type Page,
} from "@playwright/test";

async function smallDraft(request: APIRequestContext) {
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
  return c;
}

/** Elements that widen the page past the viewport; empty when nothing overflows. */
const horizontalOverflow = (page: Page) =>
  page.evaluate(() => {
    if (document.documentElement.scrollWidth <= window.innerWidth) return [];
    return [...document.querySelectorAll("body *")]
      .filter(
        (el) => el.getBoundingClientRect().right > window.innerWidth + 0.5,
      )
      .slice(0, 8)
      .map(
        (el) => `${el.tagName.toLowerCase()}.${[...el.classList].join(".")}`,
      );
  });

test("mixed models, policy variants, real simulation, results and reanalysis", async ({
  page,
  request,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await request.put("/api/draft", {
    data: { configuration: await smallDraft(request) },
  });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Prediction models" }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Add prediction model" }).click();
  const modelSheet = page.getByRole("dialog", { name: "Prediction model" });
  await modelSheet
    .getByRole("textbox", { name: "Model name" })
    .fill("Uploaded ROC");
  await modelSheet.getByRole("radio", { name: "ROC curve" }).click();
  await modelSheet.locator("input[type=file]").setInputFiles({
    name: "curve.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("fpr,tpr\n0,0\n0.2,0.7\n0.5,0.9\n1,1\n"),
  });
  await expect(
    modelSheet.getByRole("button", { name: "Save model" }),
  ).toBeEnabled();
  await modelSheet.getByRole("button", { name: "Save model" }).click();
  await expect(modelSheet).toBeHidden();

  const strategies = page.getByRole("region", { name: "Strategies" });
  await expect(
    strategies.getByText("Uploaded ROC", { exact: true }),
  ).toBeVisible();
  await strategies
    .getByRole("button", { name: "Actions for Uploaded ROC" })
    .click();
  await page.getByRole("menuitem", { name: "Add policy variant" }).click();
  const policySheet = page.getByRole("dialog", { name: "Screening policy" });
  await policySheet
    .getByRole("textbox", { name: "Policy name" })
    .fill("Alternative ages");
  await policySheet.getByRole("textbox", { name: "Start age" }).fill("55");
  await policySheet.getByRole("textbox", { name: "Start age" }).blur();
  await policySheet.getByRole("button", { name: "Save policy" }).click();
  await expect(
    strategies.getByText("Uploaded ROC · Alternative ages"),
  ).toBeVisible();
  await expect(strategies.getByText(/Ages 55–74/)).toBeVisible();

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
  await page
    .getByRole("navigation", { name: "Main navigation" })
    .getByRole("link", { name: "Runs" })
    .click();
  await page
    .getByRole("link", { name: /^Open run / })
    .first()
    .click();
  await expect(page.getByRole("heading", { name: "At a glance" })).toBeVisible({
    timeout: 90_000,
  });
  await expect(page.locator(".chart svg.marks")).toBeVisible();
  await expect(
    page.getByText("Uploaded ROC · Alternative ages").first(),
  ).toBeVisible();

  await page.getByRole("button", { name: "Export", exact: true }).click();
  const report = page.waitForEvent("download");
  await page.getByRole("menuitem", { name: "Download report" }).click();
  expect((await report).suggestedFilename()).toMatch(/\.html$/);

  await page.getByRole("tab", { name: "Cost effectiveness" }).click();
  await expect(
    page.getByRole("heading", { name: "Cost-effectiveness plane" }),
  ).toBeVisible();
  await expect(page.locator(".chart svg.marks")).toBeVisible();

  await page.getByRole("button", { name: "Reanalyze" }).click();
  const sheet = page.getByRole("dialog", { name: "Reanalyze" });
  // Keep only $0, then add $75,000.
  const removable = sheet.getByRole("button", { name: /^Remove \$(?!0$)/ });
  while ((await removable.count()) > 0) await removable.first().click();
  await sheet
    .getByRole("textbox", { name: "Add a threshold (USD per QALY)" })
    .fill("75000");
  await sheet.getByRole("button", { name: "Add", exact: true }).click();
  await expect(sheet.getByRole("button", { name: /^Remove \$/ })).toHaveCount(
    2,
  );
  await sheet.getByRole("button", { name: "Recalculate comparisons" }).click();
  await expect(page.getByRole("heading", { name: "At a glance" })).toBeVisible({
    timeout: 45_000,
  });
  await expect(
    page
      .getByRole("radiogroup", { name: "Willingness to pay / QALY" })
      .getByRole("radio", { name: "$75k" }),
  ).toBeChecked();
  expect(errors).toEqual([]);
});

test("dark theme is the default and the selection persists", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: "Switch to light mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.getByRole("button", { name: "Switch to dark mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

test("mobile builder, advanced settings and storage remain usable", async ({
  page,
  request,
}) => {
  const c = (await (await request.get("/api/catalog")).json()).defaults;
  await request.put("/api/draft", { data: { configuration: c } });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.getByText("10,000 women", { exact: false })).toBeVisible();
  expect(await horizontalOverflow(page)).toEqual([]);

  await page.getByRole("link", { name: "Advanced settings" }).click();
  await expect(
    page.getByRole("heading", { name: "Advanced settings" }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Costs and utilities" }).click();
  await expect(
    page.getByRole("heading", { name: "Costs and utilities" }),
  ).toBeVisible();
  expect(await horizontalOverflow(page)).toEqual([]);

  await page
    .getByRole("link", { name: "Storage and application information" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Storage", exact: true }),
  ).toBeVisible();
  const path = page.locator(".path-field code");
  await expect(path).toHaveText(/^\/.*\.riskonomix\/browser-tests$/);
  expect(await horizontalOverflow(page)).toEqual([]);
});
