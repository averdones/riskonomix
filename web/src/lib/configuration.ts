/**
 * Pure draft-configuration edits used by the builder. Each function mutates the
 * configuration it receives; callers pass a structured clone.
 *
 * An experiment is a list of strategies. Each strategy pairs an optional risk
 * model (none means screening by age only) with one named screening schedule.
 * Models and schedules are reusable: several strategies may share either.
 */
import {
  uid,
  type Catalog,
  type Configuration,
  type Model,
  type Policy,
  type Strategy,
} from "../api";

export const SHARED_POLICY = "shared";
export const USUAL_POLICY = "usual";
export const CONVENTIONAL = "conventional";

type Kind = "risk" | "age";
const kindOf = (s: Pick<Strategy, "model_id">): Kind =>
  s.model_id == null ? "age" : "risk";

const specs = (c: Configuration) => (c.strategy_specs ??= []);
const policies = (c: Configuration) => (c.policies ??= []);

export const strategyPolicy = (c: Configuration, s: Strategy) =>
  c.policies?.find((p) => p.id === s.policy_id);

/** The name a strategy receives unless the user renamed it. */
export function autoLabel(c: Configuration, s: Strategy): string {
  const policy = strategyPolicy(c, s);
  if (s.model_id == null) return policy?.label ?? "Age-based screening";
  const model = c.models[s.model_id]?.definition.label ?? "Risk model";
  const shared = (c.strategy_specs ?? []).some(
    (x) => x.id !== s.id && x.model_id === s.model_id,
  );
  return shared && policy ? `${model} · ${policy.label}` : model;
}

function uniqueLabels(c: Configuration, ids: Set<string>) {
  const seen = new Map<string, number>();
  for (const s of specs(c)) {
    const count = (seen.get(s.label) ?? 0) + 1;
    seen.set(s.label, count);
    if (count > 1 && ids.has(s.id)) s.label = `${s.label} (${count})`;
  }
}

const isAutomatic = (label: string, auto: string) =>
  label === auto ||
  (label.startsWith(auto) && /^ \(\d+\)$/.test(label.slice(auto.length)));

/**
 * Apply an edit, then rename every strategy that still carried its automatic
 * name. Strategies the user renamed keep their names.
 */
function withLabels<T>(c: Configuration, edit: () => T): T {
  const before = new Map(specs(c).map((s) => [s.id, autoLabel(c, s)]));
  const result = edit();
  const changed = new Set<string>();
  for (const s of specs(c)) {
    const previous = before.get(s.id);
    if (previous === undefined || isAutomatic(s.label, previous)) {
      s.label = autoLabel(c, s);
      changed.add(s.id);
    }
  }
  uniqueLabels(c, changed);
  return result;
}

function keepReference(c: Configuration) {
  if (!c.strategies.includes(c.reference)) c.reference = c.strategies[0] ?? "";
}

function syncStrategies(c: Configuration) {
  c.strategies = specs(c).map((s) => s.id);
  keepReference(c);
}

export function uniquePolicyLabel(c: Configuration, base: string) {
  const labels = new Set(policies(c).map((p) => p.label));
  if (!labels.has(base)) return base;
  let n = 2;
  while (labels.has(`${base} ${n}`)) n += 1;
  return `${base} ${n}`;
}

/** Strategies that use one schedule. */
export const policyUsage = (c: Configuration, policyId: string) =>
  (c.strategy_specs ?? []).filter((s) => s.policy_id === policyId);

/** Strategies that use one model. */
export const modelUsage = (c: Configuration, modelId: string) =>
  (c.strategy_specs ?? []).filter((s) => s.model_id === modelId);

/**
 * Schedules offered to a strategy: those already used by strategies of the
 * same kind, plus unused ones other than the other kind's default.
 */
export function policiesFor(c: Configuration, ageOnly: boolean) {
  const kind: Kind = ageOnly ? "age" : "risk";
  const otherDefault = ageOnly ? SHARED_POLICY : USUAL_POLICY;
  return policies(c).filter((p) => {
    const users = policyUsage(c, p.id);
    return users.length
      ? users.some((s) => kindOf(s) === kind)
      : p.id !== otherDefault;
  });
}

/** The schedule a new strategy of this kind starts with. */
export function defaultPolicy(c: Configuration, kind: Kind, exclude?: string): string {
  const counts = new Map<string, number>();
  for (const s of specs(c))
    if (kindOf(s) === kind && s.id !== exclude)
      counts.set(s.policy_id, (counts.get(s.policy_id) ?? 0) + 1);
  const used = [...counts].sort((a, b) => b[1] - a[1])[0]?.[0];
  if (used) return used;
  const preferred = kind === "age" ? USUAL_POLICY : SHARED_POLICY;
  return policies(c).some((p) => p.id === preferred)
    ? preferred
    : (policies(c)[0]?.id ?? preferred);
}

/** Add a strategy using a model (or none for age-based screening). */
export function addStrategy(
  c: Configuration,
  modelId: string | null,
  policyId = defaultPolicy(c, modelId == null ? "age" : "risk"),
) {
  const id =
    modelId == null && !c.strategies.includes(CONVENTIONAL)
      ? CONVENTIONAL
      : modelId != null && !c.strategies.includes(modelId)
        ? modelId
        : uid("strategy");
  withLabels(c, () => {
    specs(c).push({ id, label: "", model_id: modelId, policy_id: policyId });
    syncStrategies(c);
  });
  return id;
}

export function duplicateStrategy(c: Configuration, id: string) {
  const s = specs(c).find((x) => x.id === id);
  if (!s) return undefined;
  const next = uid("strategy");
  withLabels(c, () => {
    const index = specs(c).indexOf(s);
    specs(c).splice(index + 1, 0, {
      id: next,
      label: "",
      model_id: s.model_id,
      policy_id: s.policy_id,
    });
    syncStrategies(c);
  });
  return next;
}

export function removeStrategy(c: Configuration, id: string) {
  withLabels(c, () => {
    c.strategy_specs = specs(c).filter((x) => x.id !== id);
    syncStrategies(c);
  });
}

export function renameStrategy(c: Configuration, id: string, label: string) {
  const s = specs(c).find((x) => x.id === id);
  if (s) s.label = label.trim() || autoLabel(c, s);
}

/**
 * Change the model a strategy uses. Switching between risk-based and
 * age-based screening also switches to a schedule of that kind.
 */
export function setStrategyModel(
  c: Configuration,
  id: string,
  modelId: string | null,
) {
  withLabels(c, () => {
    const s = specs(c).find((x) => x.id === id);
    if (!s) return;
    const kindChanged = kindOf(s) !== (modelId == null ? "age" : "risk");
    s.model_id = modelId;
    if (kindChanged) s.policy_id = defaultPolicy(c, kindOf(s), s.id);
  });
}

export function setStrategyPolicy(c: Configuration, id: string, policyId: string) {
  withLabels(c, () => {
    const s = specs(c).find((x) => x.id === id);
    if (s) s.policy_id = policyId;
  });
}

/** A new schedule based on an existing one, not yet part of the draft. */
export function newPolicy(c: Configuration, base: Policy): Policy {
  return {
    ...structuredClone(base),
    id: uid("schedule"),
    label: uniquePolicyLabel(c, "New schedule"),
  };
}

/**
 * Save a schedule edit. "all" changes the schedule for every strategy that
 * uses it; "this" saves it as a separate schedule for one strategy only.
 */
export function savePolicy(
  c: Configuration,
  policy: Policy,
  scope: { mode: "all" | "this"; strategyId?: string },
) {
  return withLabels(c, () => {
    const exists = policies(c).some((p) => p.id === policy.id);
    if (scope.mode === "all" && exists) {
      c.policies = policies(c).map((p) => (p.id === policy.id ? policy : p));
      return policy.id;
    }
    const original = policies(c).find((p) => p.id === policy.id);
    const saved = {
      ...policy,
      id: exists ? uid("schedule") : policy.id,
      label:
        exists && original?.label === policy.label
          ? uniquePolicyLabel(c, policy.label)
          : policy.label,
    };
    policies(c).push(saved);
    const s = specs(c).find((x) => x.id === scope.strategyId);
    if (s) s.policy_id = saved.id;
    return saved.id;
  });
}

/** Add or replace a model. A new model also gets its own strategy row. */
export function saveModel(
  c: Configuration,
  id: string,
  model: Model,
  isNew: boolean,
) {
  withLabels(c, () => {
    c.models[id] = model;
    c.method = "mixed";
  });
  if (isNew) addStrategy(c, id);
}

/** Add a model to the draft without a strategy. */
export function addModel(c: Configuration, id: string, model: Model) {
  withLabels(c, () => {
    c.models[id] = model;
    c.method = "mixed";
  });
}

export function removeModel(c: Configuration, id: string) {
  withLabels(c, () => {
    delete c.models[id];
    c.strategy_specs = specs(c).filter((s) => s.model_id !== id);
    syncStrategies(c);
  });
}

export function newModel(catalog: Catalog, c: Configuration) {
  const id = uid("model");
  const model = structuredClone(catalog.model_templates.auc) as Model;
  model.noise_identity = id;
  model.definition.label = `Risk model ${Object.keys(c.models).length + 1}`;
  model.definition.prediction_horizon_years = c.prediction.horizon_years;
  model.definition.evaluation_horizon_years = c.prediction.horizon_years;
  return { id, model };
}

/**
 * An independent copy: the same specification with its own noise identity,
 * so its scores are separate draws with the same accuracy. With addRow, the
 * copy also gets its own strategy.
 */
export function duplicateModel(c: Configuration, id: string, addRow = true) {
  const next = uid("model");
  const model = structuredClone(c.models[id]);
  model.noise_identity = next;
  model.definition.label = `${model.definition.label} (copy)`;
  if (addRow) saveModel(c, next, model, true);
  else addModel(c, next, model);
  return next;
}

/**
 * The configuration submitted for a run: models and schedules that no
 * strategy uses stay in the draft but are not prepared or simulated.
 */
export function pruneUnused(config: Configuration): Configuration {
  const c = structuredClone(config);
  const used = new Set(specs(c).map((s) => s.model_id).filter((m) => m != null));
  const usedPolicies = new Set(specs(c).map((s) => s.policy_id));
  c.models = Object.fromEntries(
    Object.entries(c.models).filter(([id]) => used.has(id)),
  );
  c.policies = policies(c).filter((p) => usedPolicies.has(p.id));
  const varied = c.sensitivity?.models;
  if (Array.isArray(varied))
    c.sensitivity.models = varied.filter((m) => used.has(m));
  return c;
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

export function describeSchedule(policy: Policy, ageOnly: boolean) {
  const s = policy.screening;
  const ages = `Ages ${s.start_age}–${s.stop_age}`;
  if (ageOnly) return `${ages} · every ${s.conventional_interval_years} y`;
  return `${ages} · ${s.intervals_years.length} risk bands · every ${s.intervals_years.join(" / ")} y`;
}

/* Starting points. They only prefill strategies; every one can be edited. */

export const TEMPLATES = [
  {
    id: "single",
    title: "One risk model",
    description: "Costs and health outcomes of one risk-based strategy on its own.",
  },
  {
    id: "same-accuracy",
    title: "Same accuracy, different models",
    description:
      "Two models with the same AUC but independent scores, against age-based screening.",
  },
  {
    id: "different-accuracy",
    title: "Different accuracy, same schedule",
    description: "Models with AUC 0.65 and 0.75 on one schedule, against age-based screening.",
  },
  {
    id: "schedules",
    title: "One model, two schedules",
    description: "The same risk scores under two schedules, against age-based screening.",
  },
] as const;
export type TemplateId = (typeof TEMPLATES)[number]["id"];

function templateModel(catalog: Catalog, c: Configuration, target: number, label: string) {
  const { id, model } = newModel(catalog, c);
  if ("target" in model.definition) model.definition.target = target;
  model.definition.label = label;
  return { id, model };
}

/** Replace the draft's models and strategies with a starting point. */
export function applyTemplate(c: Configuration, catalog: Catalog, template: TemplateId) {
  c.models = {};
  c.strategy_specs = [];
  c.strategies = [];
  c.reference = "";
  c.method = "mixed";
  const keep = new Set([SHARED_POLICY, USUAL_POLICY]);
  c.policies = policies(c).filter((p) => keep.has(p.id));
  const add = (target: number, label: string) => {
    const { id, model } = templateModel(catalog, c, target, label);
    addModel(c, id, model);
    return id;
  };
  if (template !== "single") addStrategy(c, null);
  if (template === "single") addStrategy(c, add(0.7, "Risk model AUC 0.70"));
  if (template === "same-accuracy") {
    const a = add(0.7, "Model A · AUC 0.70");
    addStrategy(c, a);
    addStrategy(c, duplicateModel(c, a, false));
    c.models[c.strategy_specs.at(-1)!.model_id!].definition.label = "Model B · AUC 0.70";
  }
  if (template === "different-accuracy") {
    addStrategy(c, add(0.65, "Model AUC 0.65"));
    addStrategy(c, add(0.75, "Model AUC 0.75"));
  }
  if (template === "schedules") {
    const m = add(0.7, "Risk model AUC 0.70");
    addStrategy(c, m);
    const base = policies(c).find((p) => p.id === SHARED_POLICY) ?? policies(c)[0];
    if (base) {
      const yearly = newPolicy(c, base);
      yearly.label = "More frequent for higher risk";
      yearly.screening.intervals_years = base.screening.intervals_years.map(
        (_, i) => (i === 0 ? 2 : 1),
      );
      policies(c).push(yearly);
      addStrategy(c, m, yearly.id);
    }
  }
  for (const s of specs(c)) s.label = autoLabel(c, s);
  uniqueLabels(c, new Set(specs(c).map((s) => s.id)));
  syncStrategies(c);
}
