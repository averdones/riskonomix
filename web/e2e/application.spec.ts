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

test("local and demo open on the same experiment with different limits", async ({
  page,
  browser,
}) => {
  const demo = await browser.newPage();
  await page.goto("/");
  await demo.goto("http://127.0.0.1:8011/");
  const strategies = (p: Page) => p.getByRole("table", { name: "Strategies" });
  const name = (p: Page) => p.getByRole("textbox", { name: "Experiment name" });
  await expect(strategies(page)).toBeVisible();
  await expect(strategies(demo)).toBeVisible();
  await expect(name(page)).toHaveValue(await name(demo).inputValue());
  expect(await strategies(page).innerText()).toBe(await strategies(demo).innerText());
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Population/ })).toContainText("10,000 women");
  await expect(demo.getByRole("button", { name: /^Population/ })).toContainText("2,000 women");
  await expect(page.getByRole("radio", { name: "Detailed" })).toBeVisible();
  await expect(demo.getByRole("radio", { name: "Detailed" })).toHaveCount(0);
  await demo.close();
});

test("the methods page links to the model equations and input data", async ({
  page,
}) => {
  await page.goto("/");
  const opened = page.waitForEvent("popup");
  await page.getByRole("link", { name: "Scientific methods" }).click();
  const methods = await opened;
  await methods.setViewportSize({ width: 375, height: 800 });
  await expect(methods.getByRole("heading", { level: 1 })).toHaveText("Methods");
  await methods.getByRole("link", { name: "Prediction scores" }).click();
  await expect(methods.locator("#prediction-scores")).toBeInViewport();
  await expect(methods.locator(".equation math").first()).toBeVisible();
  expect(await horizontalOverflow(methods)).toEqual([]);
  const downloaded = methods.waitForEvent("download");
  await methods.getByRole("link", { name: "apc.csv" }).click();
  expect((await downloaded).suggestedFilename()).toBe("apc.csv");
  await methods.close();
});

test("mixed models, schedule variants, real simulation, results and reanalysis", async ({
  page,
  request,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await request.put("/api/draft", {
    data: { configuration: await smallDraft(request) },
  });
  await page.goto("/");
  const table = page.getByRole("table", { name: "Strategies" });
  await expect(table).toBeVisible();

  // A new risk model from the add menu becomes its own strategy.
  await page.getByRole("button", { name: "Add strategy" }).click();
  await page.getByRole("menuitem", { name: "New risk model…" }).click();
  const modelSheet = page.getByRole("dialog", { name: "New risk model" });
  await modelSheet
    .getByRole("textbox", { name: "Model name" })
    .fill("Uploaded ROC");
  await modelSheet.getByRole("radio", { name: "ROC curve" }).click();
  await modelSheet.locator("summary", { hasText: "File format" }).click();
  await expect(
    modelSheet.getByRole("cell", { name: "fpr", exact: true }),
  ).toBeVisible();
  await expect(
    modelSheet.getByRole("link", { name: "ROC curve template" }),
  ).toHaveAttribute("href", "/api/input-templates/roc_curve");
  await modelSheet.getByText("Advanced model settings").click();
  await expect(
    modelSheet.getByRole("heading", { name: "Scores of women without cancer" }),
  ).toBeVisible();
  await expect(modelSheet.getByText(/undefined/)).toHaveCount(0);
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
  await expect(
    table.getByRole("row").filter({ hasText: "Uploaded ROC" }),
  ).toHaveCount(1);

  // A shared schedule changed for this strategy only.
  await table
    .getByRole("button", { name: /^Screening schedule for Uploaded ROC/ })
    .click();
  await page
    .getByRole("menuitem", { name: /^Edit Schedule A/ })
    .click();
  const scheduleSheet = page.getByRole("dialog", {
    name: "Screening schedule",
  });
  await expect(scheduleSheet.getByText(/Also used by/)).toBeVisible();
  await scheduleSheet
    .getByRole("textbox", { name: "Schedule name" })
    .fill("Alternative ages");
  await scheduleSheet.getByRole("textbox", { name: "Start age" }).fill("55");
  await scheduleSheet.getByRole("textbox", { name: "Start age" }).blur();
  await scheduleSheet.getByRole("button", { name: "Add a risk band" }).click();
  await expect(scheduleSheet.getByText("5 bands")).toBeVisible();
  await scheduleSheet
    .getByRole("button", { name: "Only this strategy" })
    .click();
  await expect(table.getByText(/Ages 55–74 · 5 risk bands/)).toHaveCount(1);
  await expect(table.getByText(/Ages 50–74 · 4 risk bands/)).toHaveCount(2);
  await expect(table.getByText("Intervals 4 / 3 / 2 / 1 yr")).toHaveCount(2);

  // The same scores under a second schedule.
  await table.getByRole("button", { name: "Actions for Uploaded ROC" }).click();
  await page.getByRole("menuitem", { name: "Duplicate" }).click();
  await table
    .getByRole("button", {
      name: /^Screening schedule for Uploaded ROC.*\(2\)/,
    })
    .click();
  await page.getByRole("menuitem", { name: /^Schedule A/ }).click();
  await expect(
    table.getByText("Uploaded ROC · Schedule A", { exact: true }),
  ).toBeVisible();
  await expect(
    table.getByText("Uploaded ROC · Alternative ages", { exact: true }),
  ).toBeVisible();

  await expect(
    page.getByRole("switch", { name: "Price uncertainty" }),
  ).toHaveAttribute("aria-checked", "true");
  await expect(
    page
      .getByRole("radiogroup", { name: "Saved output" })
      .getByRole("radio", { name: "Standard" }),
  ).toBeChecked();

  await page.getByRole("button", { name: "Run simulation" }).click();
  await expect(
    page.getByRole("button", { name: "Cancel simulation" }),
  ).toBeVisible();
  // Progress counts stages, so it never jumps back to 0% at a new stage.
  await expect(page.locator(".job-pill")).toContainText(/stage \d+ of \d+/);
  await expect(page.locator(".progress-stage")).toHaveText(
    /^Stage \d+ of \d+$/,
  );
  const stages = page.getByRole("list", { name: "Simulation stages" });
  await expect(
    stages.getByText("Simulating the women who are screened", { exact: true }),
  ).toBeVisible();
  await expect(
    stages
      .getByText("Simulating women to check risk scores", { exact: true })
      .locator("../.."),
  ).toHaveAttribute("data-state", "not_needed");
  await page.reload(); // The worker survives the browser's lifecycle.
  await page
    .getByRole("navigation", { name: "Main navigation" })
    .getByRole("link", { name: "Results" })
    .click();
  await page
    .getByRole("link", { name: /^Open run / })
    .first()
    .click();
  await expect(
    page.getByRole("heading", { name: "Extra cost and health gained" }),
  ).toBeVisible({ timeout: 90_000 });
  // A finished run is one line, with the cat, instead of the full stage card.
  await expect(page.locator(".completed-strip .mascot")).toHaveAttribute(
    "data-pose",
    "done",
  );
  await expect(page.locator(".progress-card")).toHaveCount(0);
  await expect(page.locator(".results-toolbar .mascot")).toHaveCount(0);
  await expect(
    page.getByRole("tab", { name: "Technical details" }),
  ).toHaveCount(0);
  // Every stage and the technical checks live in the Run details panel.
  await page.getByRole("button", { name: "Run details" }).click();
  const details = page.getByRole("dialog", { name: "Run details" });
  const allStages = details.getByRole("list", { name: "Simulation stages" });
  await expect(
    allStages.getByText("Saving results", { exact: true }).locator("../.."),
  ).toHaveAttribute("data-state", "completed");
  await expect(
    allStages.locator('[data-state="waiting"], [data-state="running"]'),
  ).toHaveCount(0);
  await expect(
    details.getByRole("heading", { name: "Run settings" }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(details).toHaveCount(0);
  await expect(
    page.getByText(
      "Research simulation. Not clinical advice or a validated reproduction of CISNET Model W.",
      { exact: false },
    ),
  ).toHaveCount(0);
  await expect(page.locator(".chart svg.marks").first()).toBeVisible();
  await expect(
    page.locator(".chart svg").filter({ hasText: "2018" }),
  ).toHaveCount(0);
  // The comparison table is the default view.
  await expect(page.getByRole("radio", { name: "Table" })).toBeChecked();
  await expect(
    page
      .getByRole("table")
      .getByText("Uploaded ROC · Alternative ages")
      .first(),
  ).toBeVisible();
  // Smaller precomputed willingness-to-pay values.
  await page
    .getByRole("radiogroup", { name: "Willingness to pay per QALY" })
    .getByRole("radio", { name: "$20k" })
    .click();
  await expect(page.getByText(/\$20,000 per QALY/).first()).toBeVisible();
  // Compare with another strategy, recomputed from saved results.
  const compare = page.getByRole("combobox", { name: "Compare with" });
  const baseline = await compare.inputValue();
  const options = await compare.locator("option").evaluateAll((nodes) =>
    nodes.map((n) => ({
      value: (n as HTMLOptionElement).value,
      text: n.textContent ?? "",
    })),
  );
  const other = options.find((o) => o.value !== baseline)!;
  await compare.selectOption(other.value);
  await expect(
    page.getByRole("heading", {
      name: `Each strategy compared with the baseline, ${other.text.trim()}`,
    }),
  ).toBeVisible();
  await compare.selectOption(baseline);
  // Both controls keep the same place on every tab; where they don't apply
  // they stay visible but disabled. The tab list never scrolls vertically.
  const wtpGroup = page.getByRole("radiogroup", {
    name: "Willingness to pay per QALY",
  });
  const places = async () => [
    await compare.boundingBox(),
    await wtpGroup.boundingBox(),
  ];
  const home = await places();
  for (const tab of ["Health", "Costs and value", "Uncertainty", "Summary"]) {
    await page.getByRole("tab", { name: tab }).click();
    expect(await places()).toEqual(home);
    const list = page.getByRole("tablist", { name: "Result sections" });
    expect(await list.evaluate((el) => el.scrollHeight - el.clientHeight)).toBe(
      0,
    );
    const firstWtp = wtpGroup.getByRole("radio").first();
    if (tab === "Health") await expect(firstWtp).toBeDisabled();
    else await expect(firstWtp).toBeEnabled();
    if (tab === "Uncertainty") await expect(compare).toBeDisabled();
    else await expect(compare).toBeEnabled();
  }

  await page.getByRole("button", { name: "Export", exact: true }).click();
  const report = page.waitForEvent("download");
  await page.getByRole("menuitem", { name: "Download report" }).click();
  expect((await report).suggestedFilename()).toMatch(/\.html$/);

  await page.getByRole("tab", { name: "Costs and value" }).click();
  await expect(
    page.getByRole("heading", {
      name: "Net monetary benefit by willingness to pay",
    }),
  ).toBeVisible();
  await expect(page.locator(".chart svg.marks").first()).toBeVisible();
  await page.getByRole("tab", { name: "Uncertainty" }).click();
  await expect(
    page.getByRole("heading", {
      name: "Cost-effectiveness acceptability curves",
    }),
  ).toBeVisible();
  await page.getByRole("tab", { name: "Health" }).click();
  await expect(
    page.getByRole("heading", { name: "Women in each risk band" }),
  ).toBeVisible();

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
  await expect(
    sheet.getByRole("button", { name: /^Add recommended values .*\$10k/ }),
  ).toBeVisible();
  await sheet.getByRole("button", { name: "Recalculate comparisons" }).click();
  await expect(
    page.getByRole("heading", { name: "Extra cost and health gained" }),
  ).toBeVisible({ timeout: 45_000 });
  await expect(
    page
      .getByRole("radiogroup", { name: "Willingness to pay per QALY" })
      .getByRole("radio", { name: "$75k" }),
  ).toBeChecked();
  expect(errors).toEqual([]);
});

test("a single strategy runs and reports its own outcomes", async ({
  page,
  request,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await request.put("/api/draft", {
    data: { configuration: await smallDraft(request) },
  });
  await page.goto("/");
  const table = page.getByRole("table", { name: "Strategies" });
  for (const label of ["Standard of care", "Model B"]) {
    await table.getByRole("button", { name: `Actions for ${label}` }).click();
    await page.getByRole("menuitem", { name: "Remove strategy" }).click();
  }
  await expect(table.getByRole("row")).toHaveCount(2); // header and one strategy
  await expect(table.getByText("Baseline")).toHaveCount(0);
  await page.getByRole("button", { name: "Run simulation" }).click();
  await expect(page.getByText(/^Results for /)).toBeVisible({
    timeout: 90_000,
  });
  await expect(page.getByText("Cost per woman")).toBeVisible();
  expect(errors).toEqual([]);
});

test("How it works opens on demand and offers starting points", async ({
  page,
}) => {
  await page.goto("/");
  const guide = page.getByRole("dialog", { name: "How Riskonomix works" });
  await page.getByRole("button", { name: "How it works" }).click();
  await expect(guide).toBeVisible();
  await guide
    .getByRole("button", { name: /^One model, two schedules/ })
    .click();
  await page.getByRole("button", { name: "Use example" }).click();
  await expect(guide).toBeHidden();
  const table = page.getByRole("table", { name: "Strategies" });
  await expect(table.getByRole("row")).toHaveCount(4);
  await expect(
    table.getByText("More frequent for higher risk", { exact: true }),
  ).toBeVisible();
  await page.reload();
  await expect(page.getByRole("table", { name: "Strategies" })).toBeVisible();
  await expect(guide).toBeHidden();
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
  await expect(page.getByRole("button", { name: /^Population/ })).toContainText(
    "10,000 women",
  );
  expect(await horizontalOverflow(page)).toEqual([]);

  await page.getByRole("link", { name: /^Advanced settings/ }).click();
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
  await expect(path).toHaveText(/^\/.*\/riskonomix-browser-tests-[^/]+$/);
  expect(await horizontalOverflow(page)).toEqual([]);
});
