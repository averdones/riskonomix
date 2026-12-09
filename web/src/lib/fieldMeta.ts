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
  "prediction.noise_sd": { label: "Noise SD" },
  "prediction.incomplete_noise_sd": { label: "Incomplete-history noise SD" },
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
  "psa.draws": { label: "Price draws" },
  "psa.ceac_points": { label: "CEAC grid points" },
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

export function metaFor(path: string): FieldMeta {
  return FIELD_META[path] ?? {};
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
