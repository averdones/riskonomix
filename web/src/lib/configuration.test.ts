import { describe, expect, it } from "vitest";
import openapi from "../../openapi.json";
import {
  explicitConfiguration,
  type Catalog,
  type Configuration,
  type Model,
} from "../api";
import {
  CONVENTIONAL,
  TEMPLATES,
  addModel,
  addStrategy,
  applyTemplate,
  duplicateModel,
  duplicateStrategy,
  newPolicy,
  policiesFor,
  policyUsage,
  pruneUnused,
  renameStrategy,
  setStrategyModel,
  setStrategyPolicy,
  newModel,
  populationPreset,
  removeModel,
  removeStrategy,
  saveModel,
  savePolicy,
  setAnalysis,
  setHorizon,
} from "./configuration";
import { metadataPaths } from "./fieldMeta";
import { strategyColors, strategyOrder } from "./strategyColors";

const model = (label: string, noise: string): Model =>
  ({
    noise_identity: noise,
    definition: {
      label,
      method: "auc",
      target: 0.7,
      prediction_horizon_years: 10,
      evaluation_horizon_years: 10,
    },
  }) as unknown as Model;

const screening = {
  start_age: 50,
  stop_age: 74,
  intervals_years: [3, 2, 1],
  conventional_interval_years: 2,
  cutoff_mode: "percentile",
  percentiles: [0.8, 0.95],
};

function draft(): Configuration {
  return explicitConfiguration({
    method: "mixed",
    models: { a: model("Model A", "a"), b: model("Model B", "b") },
    strategies: ["a", "conventional", "b"],
    strategy_specs: [],
    reference: "conventional",
    screening,
    analyses: ["psa"],
    population: { cohort_n: 1000, replications: 10 },
    prediction: { horizon_years: 10 },
  } as unknown as Configuration);
}

describe("builder configuration edits", () => {
  it("makes strategy specifications explicit with shared and usual policies", () => {
    const c = draft();
    expect(
      c.strategy_specs?.map((s) => [s.id, s.model_id, s.policy_id]),
    ).toEqual([
      ["a", "a", "shared"],
      ["conventional", null, "usual"],
      ["b", "b", "shared"],
    ]);
    expect(c.policies?.map((p) => p.id)).toEqual(["shared", "usual"]);
  });

  it("restores the demo's age-based label after reusing a model-only run", () => {
    const defaults = draft();
    defaults.policies!.find((p) => p.id === "usual")!.label = "Standard of care";
    const c = draft();
    removeStrategy(c, CONVENTIONAL);
    const reused = explicitConfiguration(pruneUnused(c), defaults);
    addStrategy(reused, null);
    expect(reused.strategy_specs!.at(-1)!.label).toBe("Standard of care");
  });

  it("removes a model with its strategies and keeps a valid reference", () => {
    const c = draft();
    c.reference = "a";
    removeModel(c, "a");
    expect(c.models.a).toBeUndefined();
    expect(c.strategies).toEqual(["conventional", "b"]);
    expect(c.reference).toBe("conventional");
  });

  it("adds a saved new model as a shared-policy strategy", () => {
    const c = draft();
    saveModel(c, "c", model("Model C", "c"), true);
    expect(c.strategies.at(-1)).toBe("c");
    expect(c.strategy_specs?.at(-1)).toMatchObject({
      id: "c",
      model_id: "c",
      policy_id: "shared",
    });
    expect(c.method).toBe("mixed");
  });

  it("renames strategy labels when an existing model changes", () => {
    const c = draft();
    saveModel(c, "a", model("Renamed", "a"), false);
    expect(c.strategy_specs?.find((s) => s.id === "a")?.label).toBe("Renamed");
    expect(c.strategies).toEqual(["a", "conventional", "b"]);
  });

  it("gives a duplicated model its own noise identity", () => {
    const c = draft();
    const id = duplicateModel(c, "a");
    expect(c.models[id].noise_identity).toBe(id);
    expect(c.models[id].noise_identity).not.toBe(c.models.a.noise_identity);
    expect(c.models[id].definition.label).toBe("Model A (copy)");
    expect(c.strategies).toContain(id);
  });

  it("creates new models from the AUC template at the shared horizon", () => {
    const c = draft();
    c.prediction.horizon_years = 5;
    const catalog = {
      model_templates: { auc: model("Template", "template") },
    } as unknown as Catalog;
    const { id, model: created } = newModel(catalog, c);
    expect(created.noise_identity).toBe(id);
    expect(created.definition.prediction_horizon_years).toBe(5);
    expect(created.definition.label).toBe("Risk model 3");
  });

  it("saves a schedule for every strategy or splits it off for one", () => {
    const c = draft();
    const shared = c.policies!.find((p) => p.id === "shared")!;
    expect(policyUsage(c, "shared").map((s) => s.id)).toEqual(["a", "b"]);
    savePolicy(
      c,
      { ...shared, screening: { ...shared.screening, start_age: 45 } },
      { mode: "all" },
    );
    expect(c.policies!.find((p) => p.id === "shared")?.screening.start_age).toBe(45);
    const id = savePolicy(
      c,
      { ...shared, screening: { ...shared.screening, intervals_years: [2, 1, 1] } },
      { mode: "this", strategyId: "b" },
    );
    expect(id).not.toBe("shared");
    expect(c.strategy_specs?.find((s) => s.id === "b")?.policy_id).toBe(id);
    expect(c.strategy_specs?.find((s) => s.id === "a")?.policy_id).toBe("shared");
    expect(c.policies!.find((p) => p.id === id)?.label).toBe("Risk-based schedule 2");
  });

  it("swaps a row's model and picks a schedule of the new kind", () => {
    const c = draft();
    setStrategyModel(c, "a", "b");
    const a = c.strategy_specs!.find((s) => s.id === "a")!;
    expect(a).toMatchObject({ model_id: "b", policy_id: "shared" });
    expect(a.label).toBe("Model B · Risk-based schedule");
    setStrategyModel(c, "b", null);
    const b = c.strategy_specs!.find((s) => s.id === "b")!;
    expect(b.policy_id).toBe("usual");
    expect(b.label).toBe("Conventional screening (2)");
    expect(c.strategy_specs!.find((s) => s.id === "a")!.label).toBe("Model B");
  });

  it("names strategies sharing a model by their schedules and keeps renames", () => {
    const c = draft();
    renameStrategy(c, "b", "My strategy");
    const copy = duplicateStrategy(c, "a")!;
    expect(c.strategies).toEqual(["a", copy, "conventional", "b"]);
    const base = c.policies!.find((p) => p.id === "shared")!;
    const annual = newPolicy(c, base);
    annual.label = "Annual";
    savePolicy(c, annual, { mode: "this", strategyId: copy });
    expect(c.strategy_specs!.map((s) => s.label)).toEqual([
      "Model A · Risk-based schedule",
      "Model A · Annual",
      "Conventional screening",
      "My strategy",
    ]);
    setStrategyPolicy(c, copy, "shared");
    expect(c.strategy_specs!.find((s) => s.id === copy)?.label).toBe(
      "Model A · Risk-based schedule (2)",
    );
  });

  it("adds age-based and model strategies with default schedules", () => {
    const c = draft();
    removeStrategy(c, "conventional");
    expect(c.reference).toBe("a");
    expect(addStrategy(c, null)).toBe(CONVENTIONAL);
    expect(c.strategy_specs!.at(-1)).toMatchObject({ model_id: null, policy_id: "usual" });
    const again = addStrategy(c, "a");
    expect(again).not.toBe("a");
    expect(c.strategy_specs!.at(-1)?.policy_id).toBe("shared");
  });

  it("drops unused models and schedules from the submitted configuration", () => {
    const c = draft();
    c.sensitivity = { models: ["a", "b"] } as unknown as Configuration["sensitivity"];
    addModel(c, "unused", model("Unused", "unused"));
    removeStrategy(c, "b");
    const submitted = pruneUnused(c);
    expect(Object.keys(submitted.models)).toEqual(["a"]);
    expect(submitted.policies!.map((p) => p.id)).toEqual(["shared", "usual"]);
    expect(submitted.sensitivity.models).toEqual(["a"]);
    expect(Object.keys(c.models)).toContain("unused");
  });

  it("applies starting points without limiting later edits", () => {
    const catalog = {
      model_templates: { auc: model("Template", "template") },
    } as unknown as Catalog;
    for (const t of TEMPLATES) {
      const c = draft();
      applyTemplate(c, catalog, t.id);
      const submitted = pruneUnused(c);
      expect(c.strategies).toEqual(c.strategy_specs!.map((s) => s.id));
      expect(c.strategies).toContain(c.reference);
      const noise = Object.values(submitted.models).map((m) => m.noise_identity);
      expect(new Set(noise).size).toBe(noise.length);
      expect(
        new Set(c.strategy_specs!.filter((s) => s.model_id).map((s) => s.model_id)),
      ).toEqual(new Set(Object.keys(submitted.models)));
    }
    const c = draft();
    applyTemplate(c, catalog, "different-accuracy");
    expect(c.reference).toBe(CONVENTIONAL);
    expect(
      c.strategy_specs!.map((s) =>
        s.model_id ? (c.models[s.model_id].definition as { target: number }).target : null,
      ),
    ).toEqual([null, 0.65, 0.75]);
    const shared = c.policies!.find((p) => p.id === "shared")!.screening;
    shared.percentiles = [0.2, 0.5, 0.85];
    shared.intervals_years = [4, 3, 2, 1];
    applyTemplate(c, catalog, "schedules");
    expect(new Set(c.strategy_specs!.map((s) => s.policy_id)).size).toBe(3);
    expect(c.policies!.at(-1)!.screening.intervals_years).toEqual([2, 1, 1, 1]);
  });

  it("removes one strategy and moves the reference when needed", () => {
    const c = draft();
    removeStrategy(c, "conventional");
    expect(c.strategies).toEqual(["a", "b"]);
    expect(c.reference).toBe("a");
  });

  it("toggles analyses and applies the horizon to every model", () => {
    const c = draft();
    setAnalysis(c, "sensitivity", true);
    setAnalysis(c, "psa", false);
    expect(c.analyses).toEqual(["sensitivity"]);
    setHorizon(c, 5);
    for (const m of Object.values(c.models)) {
      expect(m.definition.prediction_horizon_years).toBe(5);
      expect(m.definition.evaluation_horizon_years).toBe(5);
    }
  });

  it("recognizes population presets", () => {
    const c = draft();
    expect(populationPreset(c)).toBe("browser");
    c.population.cohort_n = 777;
    expect(populationPreset(c)).toBe("custom");
  });
});

describe("strategy identity colors", () => {
  it("follow declared order and survive filtering and reference changes", () => {
    const c = draft();
    const before = strategyColors(c);
    expect(before).toEqual({
      a: "var(--series-1)",
      conventional: "var(--series-2)",
      b: "var(--series-3)",
    });
    expect(
      strategyColors({
        ...c,
        strategies: ["b"],
        reference: "b",
      } as Configuration).b,
    ).toBe(before.b);
  });

  it("use a neutral ink instead of cycling past eight strategies", () => {
    const ids = Array.from({ length: 10 }, (_, i) => `s${i}`);
    const colors = strategyColors({ strategies: ids });
    expect(strategyOrder({ strategies: ids })).toEqual(ids);
    expect(colors.s7).toBe("var(--series-8)");
    expect(colors.s8).toBe("var(--text-3)");
    expect(colors.s9).toBe("var(--text-3)");
  });
});

type Schema = {
  $ref?: string;
  properties?: Record<string, Schema>;
  anyOf?: Schema[];
  allOf?: Schema[];
};
const schemas = (openapi as { components: { schemas: Record<string, Schema> } })
  .components.schemas;

function resolve(schema: Schema | undefined): Schema | undefined {
  if (!schema) return undefined;
  if (schema.$ref) return resolve(schemas[schema.$ref.split("/").at(-1)!]);
  const nested = [...(schema.allOf ?? []), ...(schema.anyOf ?? [])]
    .map(resolve)
    .find((s) => s?.properties);
  return nested ?? schema;
}

describe("field presentation metadata", () => {
  it("refers only to configuration fields in the API schema", () => {
    const root = schemas["Settings-Output"];
    const missing = metadataPaths().filter((path) => {
      let node: Schema | undefined = root;
      for (const key of path.split("."))
        node = resolve(node)?.properties?.[key];
      return node == null;
    });
    expect(missing).toEqual([]);
  });
});

describe("schedule choices", () => {
  it("offer schedules of the strategy's own kind", () => {
    const c = draft();
    expect(policiesFor(c, false).map((p) => p.id)).toEqual(["shared"]);
    expect(policiesFor(c, true).map((p) => p.id)).toEqual(["usual"]);
    removeStrategy(c, "conventional");
    expect(policiesFor(c, false).map((p) => p.id)).toEqual(["shared"]);
    expect(policiesFor(c, true).map((p) => p.id)).toEqual(["usual"]);
  });
});
