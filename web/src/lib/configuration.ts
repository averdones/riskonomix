/**
 * Pure draft-configuration edits used by the builder. Each function mutates the
 * configuration it receives; callers pass a structured clone.
 */
import {
  uid,
  type Catalog,
  type Configuration,
  type Model,
  type Policy,
  type Strategy,
} from "../api";

export type PolicyEdit = {
  policy: Policy;
  /** edit: change an existing policy; add: a new strategy for modelId; custom: replace a strategy's shared policy. */
  kind: "edit" | "add" | "custom";
  modelId?: string;
  strategyId?: string;
  conventional: boolean;
};

export const SHARED_POLICY = "shared";
export const CONVENTIONAL = "conventional";

const strategyLabel = (c: Configuration, modelId: string, policy: Policy) =>
  `${c.models[modelId].definition.label}${policy.id === SHARED_POLICY ? "" : ` · ${policy.label}`}`;

function keepReference(c: Configuration) {
  if (!c.strategies.includes(c.reference)) c.reference = c.strategies[0] ?? "";
}

export function removeModel(c: Configuration, id: string) {
  delete c.models[id];
  c.strategy_specs = c.strategy_specs?.filter((s) => s.model_id !== id);
  c.strategies = c.strategy_specs?.map((s) => s.id) ?? [];
  keepReference(c);
}

export function saveModel(
  c: Configuration,
  id: string,
  model: Model,
  isNew: boolean,
) {
  c.models[id] = model;
  c.method = "mixed";
  if (isNew) {
    c.strategy_specs ??= [];
    c.strategy_specs.push({
      id,
      label: model.definition.label,
      model_id: id,
      policy_id: SHARED_POLICY,
    });
    c.strategies.push(id);
    if (!c.reference) c.reference = id;
  } else
    c.strategy_specs = c.strategy_specs?.map((s) =>
      s.model_id === id
        ? {
            ...s,
            label: `${model.definition.label}${s.policy_id === SHARED_POLICY ? "" : ` · ${c.policies?.find((p) => p.id === s.policy_id)?.label ?? ""}`}`,
          }
        : s,
    );
}

export function newModel(catalog: Catalog, c: Configuration) {
  const id = uid("model");
  const model = structuredClone(catalog.model_templates.auc) as Model;
  model.noise_identity = id;
  model.definition.label = `Prediction model ${Object.keys(c.models).length + 1}`;
  model.definition.prediction_horizon_years = c.prediction.horizon_years;
  model.definition.evaluation_horizon_years = c.prediction.horizon_years;
  return { id, model };
}

/** A copy gets its own noise identity, so its scores are independent draws. */
export function duplicateModel(c: Configuration, id: string) {
  const next = uid("model");
  const model = structuredClone(c.models[id]);
  model.noise_identity = next;
  model.definition.label = `${model.definition.label} (copy)`;
  saveModel(c, next, model, true);
  return next;
}

export function savePolicy(c: Configuration, edit: PolicyEdit, policy: Policy) {
  c.policies ??= [];
  if (edit.kind === "edit") {
    c.policies = c.policies.map((p) => (p.id === policy.id ? policy : p));
    c.strategy_specs = c.strategy_specs?.map((s) =>
      s.policy_id !== policy.id
        ? s
        : {
            ...s,
            label:
              s.model_id == null
                ? policy.label
                : strategyLabel(c, s.model_id, policy),
          },
    );
    return;
  }
  c.policies.push(policy);
  if (edit.kind === "add") {
    const id = uid("strategy");
    c.strategy_specs?.push({
      id,
      label: `${c.models[edit.modelId!].definition.label} · ${policy.label}`,
      model_id: edit.modelId!,
      policy_id: policy.id,
    });
    c.strategies.push(id);
  } else
    c.strategy_specs = c.strategy_specs?.map((s) =>
      s.id === edit.strategyId
        ? {
            ...s,
            policy_id: policy.id,
            label: `${c.models[edit.modelId!].definition.label} · ${policy.label}`,
          }
        : s,
    );
}

export function setConventional(c: Configuration, enabled: boolean) {
  if (enabled) {
    if (c.strategy_specs?.some((s) => s.model_id == null)) return;
    c.strategy_specs ??= [];
    c.strategy_specs.push({
      id: CONVENTIONAL,
      label: "Conventional screening",
      model_id: null,
      policy_id: "usual",
    });
    c.strategies.push(CONVENTIONAL);
    if (!c.reference) c.reference = CONVENTIONAL;
  } else {
    c.strategy_specs = c.strategy_specs?.filter((s) => s.model_id != null);
    c.strategies = c.strategy_specs?.map((s) => s.id) ?? [];
    keepReference(c);
  }
}

export function removeStrategy(c: Configuration, id: string) {
  c.strategy_specs = c.strategy_specs?.filter((x) => x.id !== id);
  c.strategies = c.strategies.filter((x) => x !== id);
  keepReference(c);
}

export function setAnalysis(c: Configuration, name: string, enabled: boolean) {
  const rest = c.analyses.filter((a) => a !== name);
  c.analyses = (enabled ? [...rest, name] : rest) as Configuration["analyses"];
}

export function setHorizon(c: Configuration, years: number) {
  c.prediction.horizon_years = years;
  Object.values(c.models).forEach((m) => {
    m.definition.prediction_horizon_years = years;
    m.definition.evaluation_horizon_years = years;
  });
}

export const POPULATION_PRESETS = [
  { id: "quick", label: "Quick", cohort_n: 500, replications: 2 },
  { id: "browser", label: "Standard", cohort_n: 1000, replications: 10 },
  { id: "research", label: "Research", cohort_n: 5000, replications: 20 },
] as const;

export function populationPreset(c: Configuration) {
  return (
    POPULATION_PRESETS.find(
      (p) =>
        p.cohort_n === c.population.cohort_n &&
        p.replications === c.population.replications,
    )?.id ?? "custom"
  );
}

export function evaluationWomen(c: Pick<Configuration, "population">) {
  return c.population.cohort_n * c.population.replications;
}

export const strategyPolicy = (c: Configuration, s: Strategy) =>
  c.policies?.find((p) => p.id === s.policy_id);

export function describeSchedule(policy: Policy, conventional: boolean) {
  const s = policy.screening;
  const ages = `Ages ${s.start_age}–${s.stop_age}`;
  if (conventional)
    return `${ages} · every ${s.conventional_interval_years} y`;
  return `${ages} · every ${s.intervals_years.join(" / ")} y by score band`;
}
