import { humanize } from "./format";

/**
 * Presentation-only metadata for schema-generated settings, keyed by the
 * configuration path. Values are still stored exactly as the engine expects;
 * this only changes labels, units and grouping in the browser.
 */
export type FieldMeta = {
  label?: string;
  unit?: string;
  /** Stored as a fraction, edited as a percentage. */
  percent?: boolean;
  warning?: string;
  /** Plain-language explanation shown under the field. */
  hint?: string;
};

export const FIELD_META: Record<string, FieldMeta> = {
  "population.preparation_age": { unit: "years" },
  "population.entry_age": { unit: "years" },
  "population.maximum_age": { unit: "years" },
  "population.calibration_n": { label: "Calibration women", unit: "women" },
  "population.validation_n": { label: "Validation women", unit: "women" },
  "population.cohort_n": {
    label: "Evaluation women per replication",
    unit: "women",
  },
  "population.replications": { label: "Replications" },
  "population.max_candidate_multiplier": {
    label: "Maximum candidate multiplier",
    unit: "×",
  },
  "prediction.horizon_years": { label: "Prediction horizon", unit: "years" },
  "prediction.noise_sd": {
    label: "Score noise (SD)",
    hint: "Spread of the random part of every simulated score. It sets the internal scale only; discrimination targets do not depend on it.",
  },
  "prediction.incomplete_noise_sd": {
    label: "Score noise for incomplete histories (SD)",
  },
  "prediction.cindex_score_tie_tolerance": {
    label: "C-index score tie tolerance",
  },
  "prediction.confidence_level": { percent: true, unit: "%" },
  "economics.cost_discount_rate": { percent: true, unit: "% per year" },
  "economics.health_discount_rate": { percent: true, unit: "% per year" },
  "economics.screening_cost": { unit: "USD" },
  "economics.prediction_cost": { unit: "USD" },
  "economics.false_imaging_cost": { unit: "USD" },
  "economics.screening_harm_years": { unit: "years" },
  "economics.diagnostic_harm_years": { unit: "years" },
  "economics.confidence_level": { percent: true, unit: "%" },
  "economics.willingness_to_pay": {
    label: "Willingness-to-pay thresholds",
    unit: "USD / QALY",
  },
  "psa.draws": {
    label: "Price samples",
    hint: "Random sets of prices. Every strategy is valued with the same samples, applied to the same simulated women.",
  },
  "psa.ceac_points": {
    label: "Points on the acceptability curve",
    hint: "Values of a QALY at which the acceptability curve is evaluated. More points do not add price samples.",
  },
  "psa.screening_multiplier_sd": { label: "Screening price multiplier SD" },
  "psa.prediction_multiplier_sd": { label: "Prediction price multiplier SD" },
  "execution.artifacts": {
    warning:
      "Detailed saves individual histories and ledgers and can use gigabytes of storage.",
  },
  "execution.use_cache": {
    label: "Scientific cache",
    warning:
      "The scientific cache is stored in your data folder and can grow large.",
  },
  "presentation.figure_dpi": { label: "Figure DPI" },
};

/** Parallel arrays shown together as one editable table. */
export type ArrayTable = {
  title: string;
  description?: string;
  /** Array whose values define the row boundaries, if any. */
  boundaries?: string;
  columns: { key: string; label: string; unit?: string }[];
  rowLabels?: (record: Record<string, unknown>) => string[];
  /** Whether rows can be added and removed together. */
  resizable: boolean;
};

const STAGES = ["In situ", "Localized", "Regional", "Distant"];

function bandLabels(record: Record<string, unknown>, key: string) {
  const bounds = (record[key] as number[] | undefined) ?? [];
  return [
    `Under ${bounds[0]}`,
    ...bounds
      .slice(1)
      .map((upper, i) => `${bounds[i]}–${upper - (upper % 1 ? 0 : 1)}`),
    `${bounds[bounds.length - 1]} and over`,
  ];
}

export const ARRAY_TABLES: Record<string, ArrayTable[]> = {
  economics: [
    {
      title: "Costs by age at event",
      description: "2018 USD. Age bands are lower boundaries.",
      boundaries: "age_bands",
      columns: [
        { key: "true_workup_costs", label: "True-positive work-up" },
        { key: "false_biopsy_costs", label: "False-positive biopsy" },
        { key: "treatment_costs", label: "Treatment" },
        { key: "terminal_costs", label: "Terminal care" },
        { key: "annual_followup_costs", label: "Annual follow-up" },
      ],
      rowLabels: (r) => bandLabels(r, "age_bands"),
      resizable: true,
    },
    {
      title: "General-health utilities",
      description: "Constant from each age until the next.",
      columns: [
        { key: "utility_ages", label: "From age", unit: "years" },
        { key: "utility_values", label: "Utility" },
      ],
      resizable: true,
    },
    {
      title: "Stage utility decrements",
      description: "A duration of −1 lasts until death or censoring.",
      columns: [
        { key: "stage_utility_decrements", label: "Decrement" },
        { key: "stage_decrement_durations", label: "Duration", unit: "years" },
      ],
      rowLabels: () => STAGES,
      resizable: false,
    },
  ],
};

/**
 * Risk-model settings, keyed by their path inside one model ("model." plus
 * the engine's field path). Model collections are keyed by user-chosen IDs,
 * so these are kept apart from the settings-path contract above.
 */
export const MODEL_META: Record<string, FieldMeta> = {
  "model.prediction_cost": {
    label: "Cost of one risk assessment",
    unit: "USD",
    hint: "Leave empty to use the shared cost from the economic settings.",
  },
  "model.origin": {
    label: "Where the model comes from",
  },
  "model.noise_identity": {
    label: "Random-number stream",
    hint: "Name of this model's own random numbers. Two models with different names get independent score noise. It must be unique.",
  },
  "model.draw_group": {
    label: "Shared ranking group",
    hint: "Models with the same group name rank women using shared random numbers, so their scores are positively related. Leave empty for an independent model.",
  },
  "model.residual_draw_group": {
    label: "Shared age/density adjustment group",
    hint: "Only used with age and breast-density adjustment or age/density sampling.",
  },
  "model.definition.score_scale": { label: "Distribution" },
  "model.definition.score_scale.mean": { label: "Mean" },
  "model.definition.score_scale.sd": { label: "Standard deviation" },
  "model.definition.score_scale.logit_mean": { label: "Mean on the logit scale" },
  "model.definition.score_scale.logit_sd": {
    label: "Standard deviation on the logit scale",
  },
  "model.definition.score_scale.log_mean": { label: "Mean on the log scale" },
  "model.definition.score_scale.log_sd": {
    label: "Standard deviation on the log scale",
  },
  "model.definition.score_scale.lower": { label: "Lowest score" },
  "model.definition.score_scale.upper": { label: "Highest score" },
  "model.definition.roc_family": { label: "Curve family" },
  "model.definition.roc_family.sd_ratio": {
    label: "Spread of case scores relative to control scores",
  },
  "model.definition.roc_family.concentration": { label: "Concentration" },
  "model.definition.roc_family.noncentrality": { label: "Noncentrality" },
  "model.definition.roc_family.branch": { label: "Curve branch" },
  "model.definition.occult_scores": { label: "Scores of these women" },
  "model.definition.occult_scores.case_weight": {
    label: "Position between controls (0) and cases (1)",
  },
  "model.definition.construction": {
    label: "How the signal strength is set",
    hint: "Fit searches for the signal strength that reaches the target C-index on simulated calibration women. Analytic uses a closed-form approximation.",
  },
  "model.definition.prediction_horizon_years": {
    label: "Prediction horizon",
    unit: "years",
    hint: "The model predicts cancer onset within this many years of entry.",
  },
  "model.definition.evaluation_horizon_years": {
    label: "Horizon used to check the target",
    unit: "years",
  },
  "model.definition.acknowledge_transport": {
    label: "The published definitions differ, and I accept using the value here",
  },
  "model.definition.transport_rationale": {
    label: "Why the published value still applies",
  },
  "model.definition.source.score_description": { label: "What the score is" },
  "model.definition.source.citation": { label: "Citation" },
  "model.definition.source.population": { label: "Study population" },
  "model.definition.source.endpoint": { label: "Outcome predicted" },
  "model.definition.source.metric": { label: "Reported measure" },
  "model.definition.source.case_definition": { label: "Who counted as a case" },
  "model.definition.source.control_definition": {
    label: "Who counted as a control",
  },
  "model.definition.source.competing_death": {
    label: "How deaths from other causes were handled",
  },
  "model.definition.source.censoring_method": {
    label: "How incomplete follow-up was handled",
  },
  "model.definition.source.definition_notes": { label: "Notes" },
  "model.definition.source.reported_value": { label: "Reported value" },
  "model.definition.source.sample_size": { label: "Sample size" },
  "model.definition.source.reported_interval": { label: "Reported interval" },
  "model.definition.source.published_auc": { label: "Published AUC" },
  "model.definition.source.published_cindex": { label: "Published C-index" },
  "model.definition.source.published_auc_interval": {
    label: "Published AUC interval",
  },
  "model.definition.source.origin": { label: "Where the curve comes from" },
  "model.definition.published_auc_tolerance": {
    label: "Allowed difference from the published AUC",
  },
  "model.definition.sparse_warning_vertices": {
    label: "Warn when the curve has this many points or fewer",
  },
  "model.definition.acknowledge_auc_discrepancy": {
    label: "The curve's AUC differs from the published AUC, and I accept it",
  },
  "model.definition.auc_discrepancy_rationale": {
    label: "Why the curve is used unchanged",
  },
  "model.definition.age_bandwidth_years": {
    label: "Age window",
    unit: "years",
  },
};

export function metaFor(path: string): FieldMeta {
  return FIELD_META[path] ?? MODEL_META[path] ?? {};
}

/** Plain names for engine choice values and variant classes. */
const OPTION_LABELS: Record<string, string> = {
  native: "Internal scale (no transformation)",
  normal: "Normal",
  uniform: "Uniform",
  lognormal: "Log-normal",
  logitnormal: "Logit-normal (scores between 0 and 1)",
  logitnormal_mixture: "Mixture of logit-normals",
  binormal_equal: "Binormal, equal spread (standard)",
  binormal_unequal: "Binormal, unequal spread",
  proper_binormal: "Proper binormal (never crosses the diagonal)",
  lehmann: "Lehmann",
  lehmann_reverse: "Lehmann, reversed",
  bilogistic: "Bilogistic",
  beta: "Concave beta",
  gaussian_noise: "Halfway between controls and cases",
  quantile_interpolation: "At a chosen position between controls and cases",
  fit: "Fit to simulated women",
  analytic: "Analytic",
  illustrative: "Simulation assumption",
  published: "Published study",
  author_supplied: "Supplied by me",
  incident_onset: "Cancer onset",
  diagnosis: "Diagnosis",
  harrell_cindex: "Harrell's C-index",
  binary_auc: "AUC at a fixed horizon",
  incident_by_horizon_before_competing_death:
    "Cancer by the horizon, before death from other causes",
  event_free_or_competing_death:
    "No cancer by the horizon, or death from other causes first",
  alive_event_free_at_horizon: "Alive without cancer at the horizon",
  not_applicable: "Not applicable",
  control: "Counted as controls",
  censored: "Censored",
  excluded: "Excluded",
  right_censored: "Censored at end of follow-up",
  exclude_incomplete: "Excluded",
  none: "None",
  ipcw: "Inverse-probability weighting",
  other: "Other",
  unknown: "Unknown",
  pooled: "All ages and densities pooled",
  age_density: "Matched on age and breast density",
};

export function optionLabel(value: string): string {
  return OPTION_LABELS[value] ?? humanize(value.replace(/Definition$/, ""));
}

/** Paths the metadata refers to, for contract tests against the schema. */
export function metadataPaths(): string[] {
  const paths = Object.keys(FIELD_META);
  for (const [group, tables] of Object.entries(ARRAY_TABLES))
    for (const table of tables) {
      if (table.boundaries) paths.push(`${group}.${table.boundaries}`);
      for (const column of table.columns) paths.push(`${group}.${column.key}`);
    }
  return paths;
}
