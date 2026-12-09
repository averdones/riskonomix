import { describe, expect, it } from "vitest";
import openapi from "../../openapi.json";
import {
  explicitConfiguration,
  type Catalog,
  type Configuration,
  type Model,
  type Policy,
} from "../api";
import {
  CONVENTIONAL,
  duplicateModel,
  newModel,
  populationPreset,
  removeModel,
  removeStrategy,
  saveModel,
  savePolicy,
  setAnalysis,
  setConventional,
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
    expect(created.definition.label).toBe("Prediction model 3");
  });

  it("adds a policy variant as a new strategy for one model", () => {
    const c = draft();
    const policy = {
      id: "annual",
      label: "Annual",
      screening: structuredClone(screening),
    } as unknown as Policy;
    savePolicy(
      c,
      { policy, kind: "add", modelId: "b", conventional: false },
      policy,
    );
    const added = c.strategy_specs?.at(-1);
    expect(added).toMatchObject({
      model_id: "b",
      policy_id: "annual",
      label: "Model B · Annual",
    });
    expect(c.strategies.at(-1)).toBe(added?.id);
  });

  it("customizes one strategy without changing the others", () => {
    const c = draft();
    const policy = {
      id: "custom",
      label: "Custom",
      screening: structuredClone(screening),
    } as unknown as Policy;
    savePolicy(
      c,
      {
        policy,
        kind: "custom",
        modelId: "a",
        strategyId: "a",
        conventional: false,
      },
      policy,
    );
    expect(c.strategy_specs?.find((s) => s.id === "a")?.policy_id).toBe(
      "custom",
    );
    expect(c.strategy_specs?.find((s) => s.id === "b")?.policy_id).toBe(
      "shared",
    );
  });

  it("toggles the conventional comparator without duplicates", () => {
    const c = draft();
    setConventional(c, true);
    expect(c.strategies.filter((s) => s === CONVENTIONAL)).toHaveLength(1);
    setConventional(c, false);
    expect(c.strategies).toEqual(["a", "b"]);
    expect(c.reference).toBe("a");
    setConventional(c, true);
    expect(c.strategies).toEqual(["a", "b", "conventional"]);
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
