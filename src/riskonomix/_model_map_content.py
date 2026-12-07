"""Reviewed diagram semantics; numerical defaults and options come from configuration.

This module is documentation data, never a second simulation implementation.
Field annotations deliberately require exact coverage: new fields need a review.
"""

from __future__ import annotations

# Component ID, parent, label, explanation, implementation symbol.
COMPONENTS = [
    (
        "system",
        None,
        "Riskonomix",
        "Paired individual breast-screening microsimulation with economic valuation. Software verification is separate from scientific validation.",
        "study.Study",
    ),
    (
        "configuration",
        "system",
        "Study design and configuration",
        "Resolve baseline, selected cards, experiment overrides, then explicit run overrides; reject unsupported combinations.",
        "config.load_settings",
    ),
    (
        "inputs",
        "system",
        "Scientific inputs",
        "Validated offline source tables, lookup conventions and evidence; reference-only data do not enable mechanisms.",
        "inputs.load_inputs",
    ),
    (
        "population",
        "system",
        "Population preparation",
        "Prepare independent roles, enforce entry eligibility, retain shared potential histories. Calibration references are not evaluation women.",
        "study.prepare_histories",
    ),
    (
        "clinical",
        "system",
        "Clinical simulation engine",
        "Fresh strategy states consume the same potential history and appropriate shared draws on a fixed six-month grid.",
        "clinical.simulate_branch",
    ),
    (
        "onset",
        "clinical",
        "Cancer onset",
        "Forward-lagged no-screening APC incidence becomes biological onset, optionally adjusted for density. Predictions never cause onset.",
        "clinical.onset_probability",
    ),
    (
        "growth",
        "clinical",
        "Tumor growth and spread",
        "Episode-specific Gompertz growth, nodal spread, aggressiveness, staging and LMP regression; new onset has no same-interval growth.",
        "clinical.make_episode",
    ),
    (
        "density",
        "clinical",
        "Breast density",
        "Shared A-D trajectory assigned at 40 with stay/drop-one transitions at 50 and 65; affects onset and digital mammography.",
        "density.draw_density",
    ),
    (
        "mortality",
        "clinical",
        "Death and survival",
        "Other-cause mortality is shared; cancer survival starts at first distant progression. Cure cancels progression and cancer death.",
        "clinical.cancer_death_age",
    ),
    (
        "detection",
        "clinical",
        "Screening and symptomatic detection",
        "Separate attendance, sensitivity, specificity and symptoms; classify four screen outcomes and record unpriced workup.",
        "detection.DetectionModel",
    ),
    (
        "treatment",
        "clinical",
        "Subtype, treatment and cure",
        "Diagnosis-specific subtype unless already frozen at hidden distant progression; most-effective full-adherence regimen and prepared cure probability.",
        "treatment.regimen_for",
    ),
    (
        "cure_fit",
        "system",
        "Clinical cure preparation",
        "Independent unscreened treatment-eligible weighted reference. Defined, boundary and target-matched diagnostics are separate.",
        "treatment.fit_cures",
    ),
    (
        "detection_fit",
        "system",
        "Digital detection preparation",
        "Independent fitting and validation references with 12-month exam attribution; defined converged mismatches remain visible.",
        "detection.fit_detection",
    ),
    (
        "prediction",
        "system",
        "Synthetic prediction models",
        "Select one method per experiment: Gaussian AUC, Gaussian C-index or supplied ROC. Scores rank incident onset and are not calibrated absolute risks.",
        "study.generator_for",
    ),
    (
        "prediction_fit",
        "prediction",
        "Fit and independently assess predictions",
        "Fit on calibration women, measure independent validation women and bootstrap precision; resolve frozen cutoffs from all-retained calibration quantiles or configured hard thresholds.",
        "study._fit_models",
    ),
    (
        "allocation",
        "prediction",
        "Optional age/density allocation",
        "Reassign existing scores with fixed ordering noise. ROC/AUC preserve class pools; C-index preserves the eligible pool and tunes its signal coefficient.",
        "allocation.allocate_scores",
    ),
    (
        "score_scale",
        "prediction",
        "Score representation",
        "Transform native scores using a selected non-case CDF. Percentile cutoffs transform with scores; hard cutoffs use final-score units. ROC plateaus may become intentional ties; equal final scores stay together.",
        "score_scale.transform_for",
    ),
    (
        "policy",
        "system",
        "Screening policy",
        "Two frozen score cutoffs assign three intervals. Conventional screening uses one interval. No routine screening after diagnosis.",
        "clinical.screening_interval",
    ),
    (
        "valuation",
        "system",
        "Economic and health valuation",
        "Price unpriced clinical resources and integrate bounded health utilities; preserve per-woman and cohort interpretations.",
        "economics.value_ledgers",
    ),
    (
        "costs",
        "valuation",
        "Costs",
        "Boundary resources are priced at event time; follow-up costs are valued over alive intervals and discounted at midpoints.",
        "economics._event_price",
    ),
    (
        "health",
        "valuation",
        "Life-years and QALYs",
        "Age-step utilities, stage decrements and temporary-harm overlaps determine bounded utilities; discount alive intervals at midpoints.",
        "economics._utility_integral",
    ),
    (
        "comparison",
        "system",
        "Cost-effectiveness comparison",
        "Paired replication increments, ICER statuses, frontier and NMB = willingness to pay times QALYs minus cost.",
        "economics.analyze_outcomes",
    ),
    (
        "psa",
        "system",
        "Price uncertainty",
        "Shared mean-one lognormal screening/prediction price multipliers revalue fixed pathways; a dense WTP grid does not add draws.",
        "economics.run_valuation_psa",
    ),
    (
        "sensitivity",
        "system",
        "Exploratory sensitivity",
        "Disease, treatment, quality-of-life and nonreference accuracy scenarios; optional combined scenarios. Child studies inherit PSA and disable recursion.",
        "study._run_sensitivity",
    ),
    (
        "execution",
        "system",
        "Execution and reuse",
        "Stable process keys, independent model noise, workers, chunking and stage-specific cache identities. Layout must not alter scientific results.",
        "study._map_chunks",
    ),
    (
        "results",
        "system",
        "Saved numerical results",
        "Portable histories, ordered ledgers, numerical analyses, configuration/input snapshots, assumptions, provenance and failure statuses.",
        "persistence.new_bundle",
    ),
    (
        "presentation",
        "system",
        "Reports and inspection",
        "Saved numerical artifacts feed offline reports and read-only inspection; neither operation runs simulation.",
        "report.render_report",
    ),
    (
        "reanalysis",
        "results",
        "Analysis of completed results",
        "Validate compatible saved outcomes and price draws, preserve source provenance, recalculate comparisons and completed sensitivity children, then stage and publish without scientific simulation or sampling.",
        "reanalysis.reanalyze",
    ),
]

# Class: owning component, default consumer, annotation lines (field | unit | meaning).
FIELD_GROUPS = {
    "Population": (
        "population",
        "population",
        """
preparation_age|years|Start of potential-history preparation; pre-entry years do not accrue evaluated costs or health.
entry_age|years|Common scoring age and start of each strategy comparison.
entry_year|calendar year|Calendar year at entry; with entry age/month determines birth cohort and calendar lookups.
entry_month|calendar month|January or July entry aligns the half-year grid.
maximum_age|years|Administrative end of observation, not a death or forced diagnosis.
calibration_n|retained women|Prediction fitting and frozen-cutoff population size, separate from clinical calibration references.
validation_n|retained women|Independent prediction assessment population size.
cohort_n|retained women per replication|Evaluation cohort size; women are shared across strategies.
replications|cohorts|Independent evaluation replications used for paired Monte Carlo precision.
max_candidate_multiplier|multiplier|Candidate-attempt limit relative to requested retained size; exhausted eligibility stops preparation.
""",
    ),
    "Inputs": (
        "inputs",
        "inputs",
        """
directory|path or packaged|Processed input directory with validated schemas and manifest; explicit directory paths resolve from the working directory.
dataset|identifier|Supported processed dataset identity.
apc_extrapolation|rule|Hold nearest APC grid boundary outside observed ages/calendar years.
survival_age_extrapolation|rule|Use youngest or 70+ source survival groups outside interior bands.
survival_tail|rule|Continue the last annual survival hazard beyond the supplied 20 years.
""",
    ),
    "Disease": (
        "clinical",
        "growth",
        """
cycle_years|years|Fixed half-year clinical time grid; affects onset, progression, detection, death and accounting boundaries.
ordering|rule|Fixed six-month event precedence; see patient_flow.
onset_after_regression|boolean|Undetected LMP regression restores eligibility for another episode.
onset_lag_direction|rule|Biological onset precedes clinical incidence; APC lookups move forward in age and calendar time.
onset_lag_years|years|Forward age/calendar offset for the APC no-screening incidence lookup.
onset_proportion|fraction|Multiplier of no-screening incidence before dividing by one minus the LMP fraction.
lmp_fraction|probability|Episode probability of limited malignant potential; also enters the onset-rate conversion.
initial_diameter_cm|cm|Diameter at biological onset.
maximum_diameter_cm|cm|Gompertz asymptotic diameter.
growth_mean_per_month|month^-1|Mean of the episode-specific Gamma growth parameter; shape = mean squared / variance.
growth_variance_per_month2|month^-2|Variance of the Gamma growth parameter; scale = variance / mean.
lmp_maximum_cm|cm|LMP diameter cap with no nodal spread.
lmp_dwell_years|years|Time at the LMP cap before undetected regression; must lie on the half-year grid.
in_situ_boundary_cm|cm|Node-negative threshold separating in-situ from localized stage.
aggressive_probability|probability|Probability of regional-stage initial nodes among non-LMP episodes.
highly_aggressive_probability|probability|Probability of distant-stage initial nodes among non-LMP episodes.
aggressive_nodes|nodes|Regional initial node count for aggressive episodes.
distant_nodes|nodes|Threshold for distant stage and initial nodes for highly aggressive episodes.
nodal_coefficients|mixed inferred monthly units|Three coefficients b1,b2,b3 of the historical integrated nodal intensity, in that order; consult the nodal rule.
nodal_diameter_multiplier|ratio|Diameter multiplier before converting tumor diameter to volume for nodal intensity.
nodal_time_unit|unit|Months, inferred from the historical source; distinct from the half-year simulation step.
distant_survival_law|rule|Joint ER/HER2 source survival anchored at first distant progression.
""",
    ),
    "Density": (
        "density",
        "density",
        "mechanism|selection|Age-only A-D density trajectory or population-average mode without density.",
    ),
    "Detection": (
        "detection",
        "detection",
        """
mechanism|selection|Prepared digital mammography or historical film curves; film requires density disabled.
attendance|probability per due exam|Probability of attending a scheduled exam, separate from test sensitivity and specificity.
specificity_first_gap_years|years|A gap greater than this, or no previous attended exam, uses first-screen specificity.
interval_cancer_window_years|years|Time since last attended exam qualifying symptomatic diagnosis for screen/interval subtype probabilities.
false_positive_biopsy_probability|probability|Chance of biopsy rather than imaging-only workup after a false-positive exam.
workup_delay_years|years|Only immediate workup is implemented; a positive delay is rejected.
""",
    ),
    "Treatment": (
        "treatment",
        "cure_fit",
        """
stages|ordered categories|Fixed order: in_situ, localized, regional, distant. All stage-specific vectors use this order.
scenario|selection|Only most-effective treatment with full adherence is implemented.
subtype_source|selection|Pooled joint ER/HER2 source with stage and detection-route probabilities.
chemotherapy_effect|annual mortality-odds multiplier|Component effect for localized/regional disease; lower means stronger treatment.
hormonal_effect|annual mortality-odds multiplier|ER-positive hormonal component; combined multiplicatively with eligible components.
trastuzumab_effect|annual mortality-odds multiplier|HER2-positive localized/regional component.
distant_her2_effect|annual mortality-odds multiplier|HER2-positive distant-disease component.
in_situ_baseline_cure|probability|Baseline in-situ cure mixture before treatment effects.
""",
    ),
    "ClinicalCalibration": (
        "cure_fit",
        "cure_fit",
        """
reference_tumors|tumors|Independent non-LMP reference tumors, integrated over onset ages; not retained study women.
reference_years|years|Maximum onset-to-diagnosis reference window.
age_step_years|years|Fixed half-year reference integration grid.
horizon_years|years|Fixed ten-year all-cause survival-to-cure calculation.
minimum_denominator|probability difference|Minimum identifiable difference between fully cured and uncured survival.
probability_cutoff|probability weight|Cutoff for negligible remaining undetected reference weight.
match_tolerance|probability difference|Numerical target-match tolerance; not population validation tolerance.
""",
    ),
    "DetectionCalibration": (
        "detection_fit",
        "detection_fit",
        """
reference_histories|histories|Independent case-enriched digital fitting references.
validation_histories|histories|Separate reference histories for independent digital assessment, without retuning.
preparation_age|years|Start of reference history preparation.
maximum_age|years|Reference follow-up limit, including the full attribution window.
screening_start_age|years|First reference exam age; conditional coverage requirements depend on density mode.
screening_stop_age|years|Last reference exam age.
max_iterations|iterations|Maximum optimizer iterations for digital curves.
optimizer_tolerance|objective tolerance|Digital fitting numerical stopping tolerance.
match_tolerance|probability difference|Reporting threshold for target matching; converged mismatches remain visible.
""",
    ),
    "Prediction": (
        "prediction",
        "prediction_fit",
        """
endpoint|selection|Incident biological onset is the supported prediction endpoint; diagnosis evidence requires declared transport.
horizon_years|years after entry|Common prediction/evaluation horizon for every selected model; separate from lifetime follow-up.
noise_mean|native score units|Mean of ordinary Gaussian noise for scalar generators.
noise_sd|native score units|Positive ordinary Gaussian noise standard deviation.
occult_score_policy|rule|Method-specific native occult scores: ordinary C-index noise, midpoint Gaussian AUC noise, Uniform(0,1) ROC; excluded from discrimination, included in percentile-cutoff calculation.
incomplete_noise_mean|native score units|Gaussian mean for incomplete endpoint records.
incomplete_noise_sd|native score units|Gaussian standard deviation for incomplete endpoint records.
non_event_signal|signal units|Fixed zero C-index onset signal for event-free women; not the AUC control center.
competing_death_signal|signal units|Fixed zero C-index signal for competing deaths.
coefficient_lower|signal coefficient|Lower scalar fitting bracket.
coefficient_upper|signal coefficient|Upper scalar fitting bracket.
fit_tolerance|discrimination units|Maximum discrepancy between fitted empirical metric and requested target.
max_iterations|iterations|Scalar fitting iteration limit.
coefficient_width_tolerance|signal coefficient|Bracket-width stopping tolerance; narrowness alone is not a successful target match.
cindex_score_tie_tolerance|native score units|Absolute tolerance for Harrell score ties; binary AUC uses exact ties.
bootstrap_samples|resamples|Patient bootstrap repetitions for independent prediction precision; no refitting.
confidence_level|probability|Prediction confidence interval level.
age_density_allocation|configuration block|Optional reassignment assumptions; see the allocation component.
""",
    ),
    "AgeDensityAllocation": (
        "allocation",
        "allocation",
        """
enabled|boolean|Enable reassignment of existing scores; disabled assumptions do not consume allocation draws.
beta_age|ordering units per year|Age coefficient. Current cohorts have one entry age, so its contribution is constant.
reference_age|years|Centering age for the additional age contribution.
density_effect|ordering units by category|Additional A/B/C/D effects, not inferred from pooled discrimination evidence.
noise_sd|ordering units|Independent fixed Gaussian ordering-noise SD; zero allows deterministic covariate ordering.
seed|integer salt|Allocation stream salt combined with execution seed and stable model noise identity.
coefficient_lower|signal coefficient|Lower bound for C-index allocation tuning.
coefficient_upper|signal coefficient|Upper bound for C-index allocation tuning.
tolerance|discrimination units|Required allocation metric-match tolerance.
max_iterations|objective evaluations|Total C-index allocation evaluation budget, including initial points.
minimum_subgroup_cases|women|Case-count display gate for subgroup diagnostics; not a guarantee of reliability.
minimum_subgroup_controls|women|Control-count display gate for subgroup diagnostics.
minimum_subgroup_events|women|Event-count display gate for subgroup diagnostics.
""",
    ),
    "DensityEffects": (
        "allocation",
        "allocation",
        "\n".join(
            f"{d}|ordering units|Additional score-ordering effect for BI-RADS category {d}."
            for d in "ABCD"
        ),
    ),
    "Screening": (
        "policy",
        "policy",
        """
start_age|years|First due routine screening age, at or after evaluation entry.
stop_age|years|Last eligible routine screening age, inclusive if due; follow-up continues afterward.
cutoff_mode|selection|Percentile-derived cutoffs (default) or hard thresholds on final scores; equality goes to the more intensive band.
hard_cutoffs|score units|Two finite increasing thresholds shared across models in hard mode; inactive in percentile mode. No implied risk calibration.
percentiles|quantile fractions|Exactly two increasing fractions inside (0,1), computed on all retained calibration scores separately for each model; not absolute cancer risk or ROC FPR.
intervals_years|years|Exactly three intervals: below first cutoff, first to below second, at or above second. Equality enters the higher band.
conventional_interval_years|years|Fixed interval for the optional conventional strategy, which has no prediction charge.
fixed_baseline_predictions|boolean|Only fixed baseline predictions are supported.
freeze_calibration_thresholds|boolean|Percentile-derived calibration cutoffs stay frozen; hard thresholds are also fixed.
""",
    ),
    "Economics": (
        "valuation",
        "valuation",
        """
currency|currency code|Supported valuation currency.
price_year|calendar year|Supported price basis; changing numbers does not silently rebase currency/year.
perspective|selection|Federal-payer proxy perspective with documented transferred and illustrative tariffs.
cost_discount_rate|annual proportion|Discount event costs at event time and ongoing costs at interval midpoints.
health_discount_rate|annual proportion|Discount life-years and QALYs at alive-interval midpoints.
screening_cost|USD per exam|Unit mammography tariff, also varied by price PSA.
prediction_cost|USD per woman|One baseline prediction charge for each prediction-guided strategy; illustrative price, varied by PSA.
false_imaging_cost|USD per workup|Imaging-only false-positive workup price.
age_bands|years|Increasing diagnostic tariff boundaries; equality selects the next band.
true_workup_costs|USD per workup|True-positive/symptomatic workup prices; one more entry than age boundaries, lowest age band first.
false_biopsy_costs|USD per workup|False-positive biopsy prices in the same age-band order.
treatment_costs|USD per diagnosis|Four initial treatment prices in treatment.stages order.
terminal_costs|USD per cancer death|Four terminal-care prices by diagnosis stage; no automatic terminal cancer charge for other death.
annual_followup_costs|USD per year|Four illustrative ongoing follow-up prices by diagnosis stage.
utility_ages|years|Increasing lower age boundaries for stepwise general-health utilities.
utility_values|utility weights|Values corresponding one-to-one to utility_ages; hold youngest value below first age.
utility_interpolation|rule|Only age-band step utilities are implemented.
stage_utility_decrements|utility weights|Four cancer/treatment losses in treatment.stages order.
stage_decrement_durations|years|Four loss durations from diagnosis; -1 means until death/censoring, otherwise nonnegative.
screening_harm_decrement|utility weight|Temporary loss following an attended screen.
screening_harm_years|years|Duration of screening harm; overlap with alive intervals determines accrued loss.
diagnostic_harm_decrement|utility weight|Temporary loss following nonterminal diagnostic workup.
diagnostic_harm_years|years|Duration of diagnostic harm, truncated by alive time.
utility_min|utility weight|Lower bound applied after combining overlapping losses.
utility_max|utility weight|Upper bound on combined utility.
willingness_to_pay|USD per QALY|Nonempty nonnegative summary thresholds for NMB; also retained in the dense CEAC grid.
confidence_level|probability|Economic Monte Carlo interval level for paired replication estimates.
""",
    ),
    "Execution": (
        "execution",
        "execution",
        """
seed|integer seed|Root of stable role/replication/woman/process/event random keys; affects scientific draws.
workers|processes|Worker count; must not change scientific outcomes.
chunk_size|women per batch|Execution batch size; must not change scientific outcomes.
cache_root|path|Disposable stage-cache location, resolved from working directory.
output_root|path|Publication root; one latest successful result per experiment, with protected replacement.
use_cache|boolean|Enable reuse of scientifically compatible prepared artifacts.
progress|boolean|Display progress; no scientific effect.
""",
    ),
    "PSA": (
        "psa",
        "psa",
        """
draws|price vectors|Independent price vectors; shared between strategies within each draw.
ceac_points|WTP points|Equally spaced grid between minimum and maximum summary WTP, unioned with all summary values; one point if endpoints coincide.
screening_multiplier_sd|multiplier SD|Mean-one lognormal screening-price uncertainty; zero is deterministic.
prediction_multiplier_sd|multiplier SD|Independent mean-one lognormal prediction-price uncertainty; other prices/utilities remain fixed.
""",
    ),
    "Sensitivity": (
        "sensitivity",
        "sensitivity",
        """
areas|selections|Enabled exploratory areas; separate from price PSA.
disease_tests|selections|Individual growth-mean, growth-variance, LMP-fraction or LMP-duration tests.
treatment_tests|selections|Individual treatment components or all components together.
quality_of_life_tests|selections|Screening, diagnostic, all cancer-treatment losses or both procedural losses set to zero.
accuracy_tests|selections|Individual selected nonreference models or all selected nonreference models together.
disease_factors|multipliers|Relative growth and LMP-fraction grid; not uncertainty bounds.
lmp_duration_factors|multipliers|Relative LMP-duration grid; off-grid durations are unavailable rather than rounded.
treatment_factors|multipliers|Relative treatment-effect grid; lower factors imply stronger treatment.
procedure_loss_factors|multipliers|Relative screening/diagnostic utility losses with durations unchanged.
cancer_loss_factors|multipliers|Relative losses for all four cancer stages with durations unchanged.
accuracy_changes|metric differences|Additive scalar AUC/C-index changes, or theoretical-AUC changes to hypothetical ROC variants.
targets|metric targets|Nonempty absolute scalar grid replaces relative changes for individual/grouped accuracy; unavailable for ROC.
models|model IDs or all_nonreference|Selected nonreference risk models eligible for accuracy scenarios; conventional is excluded.
combined_scenarios|selections|Explicitly selected named cross-area stress scenarios; empty by default.
combined|configuration block|Low/high factors for the named combined scenarios.
""",
    ),
    "CombinedSensitivity": (
        "sensitivity",
        "sensitivity",
        """
growth_factors|multipliers|Low/high growth-mean factors used by named combined scenarios.
treatment_factors|multipliers|Low/high factors for all treatment components; lower is stronger.
procedure_loss_factors|multipliers|Low/high procedural utility-loss factors.
cancer_loss_factors|multipliers|Low/high four-stage utility-loss factors.
accuracy_changes|metric differences|Weaker/stronger nonreference prediction changes for combined scenarios.
""",
    ),
    "Presentation": (
        "presentation",
        "presentation",
        """
score_distribution_bins|bins|Resolution of saved independent score histograms; no added simulation draws.
title|text|Report heading; experiment title replaces the baseline presentation title before overrides.
render|boolean|Generate presentation after numerical results; disabled rendering still saves numerical artifacts.
figure_dpi|dots per inch|Raster report figure resolution.
""",
    ),
}

SCALAR_FIELDS = """
score_scale|configuration union|Native or selected non-case distribution; all required family parameters must be supplied when changing kind.
target|discrimination units|Synthetic scenario target, separate from source-reported performance.
prediction_horizon_years|years|Horizon represented by the synthetic score; must equal evaluation and experiment horizons.
evaluation_horizon_years|years|Horizon of Riskonomix performance assessment.
acknowledge_transport|boolean|Explicit acknowledgement of known source endpoint/censoring transfers.
transport_rationale|text|Nonempty explanation when transport is acknowledged.
source|evidence record|Source-reported evidence and conventions, not scenario target values.
"""
ROC_FIELDS = """
curve_path|path|Ordered complete ROC CSV, relative to its model card even after overrides; only selected ROC inputs are scientifically loaded.
prediction_horizon_years|years|Horizon of the supplied ROC; equals evaluation and experiment horizons.
evaluation_horizon_years|years|Riskonomix binary assessment horizon.
interpolation|rule|Piecewise-linear ROC path, including supported native vertical/horizontal segments.
score_scale|configuration union|Native or selected non-case distribution; vertical ROC segments can create intentional finite score atoms; infinite atoms and accidental collapses fail.
other_excluded_status_law|rule|Native Uniform(0,1) scores for incomplete/resolved statuses; occult also uses Uniform(0,1).
published_auc_tolerance|AUC units|Allowed discrepancy between curve area and published AUC before acknowledgement is required; does not alter curve.
sparse_warning_vertices|vertices|Warn when the supplied ROC has fewer vertices than this threshold.
acknowledge_auc_discrepancy|boolean|Explicit acceptance of curve-area versus reported-AUC discrepancy.
auc_discrepancy_rationale|text|Required explanation when accepting an AUC discrepancy.
acknowledge_transport|boolean|Acceptance of known endpoint/control/censoring transfers.
transport_rationale|text|Required explanation of acknowledged transport.
source|evidence record|Published/illustrative ROC conventions; published C-index is metadata, never a fitted target.
variant|optional record|Internal hypothetical ROC sensitivity provenance; not an alternative source dataset.
"""
SOURCE_FIELDS = """
score_description|text|What the source score ranks or predicts.
citation|text|Evidence citation; published scalar cards require a citation and reported value.
population|text|Population in which source performance was reported.
endpoint|source convention|Reported outcome; choices here document evidence and do not enable alternative Riskonomix endpoints.
case_definition|source convention|Reported case eligibility; known mismatch requires transport acknowledgement.
control_definition|source convention|Reported control eligibility; not_applicable is specific to concordance.
competing_death|source convention|Treatment of competing death in source evidence; Riskonomix C-index censors and binary AUC counts controls.
censoring_method|source convention|Source handling of incomplete observation; unknown values generate warnings.
definition_notes|text|Additional evidence definitions and limitations.
"""
FIELD_GROUPS.update(
    {
        "ScalarSpecification": ("prediction", "prediction_fit", SCALAR_FIELDS),
        "GaussianDefinition": (
            "prediction",
            "prediction_fit",
            SCALAR_FIELDS
            + "\nlabel|text|Selected model display label.\ngenerator|selection|Gaussian C-index construction independently of output score scale.",
        ),
        "ROCSpecification": ("prediction", "prediction_fit", ROC_FIELDS),
        "ROCDefinition": (
            "prediction",
            "prediction_fit",
            ROC_FIELDS
            + "\nlabel|text|Selected model display label.\ngenerator|selection|Supplied ROC generator.",
        ),
        "ScalarSource": (
            "prediction",
            "results",
            SOURCE_FIELDS
            + """
metric|source convention|Harrell C-index or ordinary binary AUC; must match selected Gaussian generator.
reported_value|discrimination units|Optional performance reported by source, kept separate from scenario target.
sample_size|people|Optional source study sample size.
reported_interval|discrimination units|Optional ordered lower/upper source interval; not a scenario grid.
""",
        ),
        "ROCSource": (
            "prediction",
            "results",
            SOURCE_FIELDS
            + """
origin|evidence category|Illustrative, author-supplied or digitized curve origin.
published_auc|AUC units|Optional reported AUC used for discrepancy diagnostics.
published_cindex|concordance units|Optional reported C-index for context only.
sample_size|people|Optional source study size.
published_auc_interval|AUC units|Optional ordered lower/upper reported AUC interval.
""",
        ),
        "ROCVariant": (
            "sensitivity",
            "sensitivity",
            "requested_auc|AUC units|Target theoretical AUC of an explicitly hypothetical derived curve.\nsource_sha256|SHA-256|Hash of unchanged original ROC bytes.",
        ),
        "NativeScoreScale": (
            "score_scale",
            "score_scale",
            "kind|selection|Preserve the underlying generator's native score representation.",
        ),
        "UniformScoreScale": (
            "score_scale",
            "score_scale",
            "kind|selection|Uniform non-case distribution.\nlower|score units|Finite lower bound.\nupper|score units|Finite upper bound greater than lower, with finite width.",
        ),
        "NormalScoreScale": (
            "score_scale",
            "score_scale",
            "kind|selection|Normal non-case distribution.\nmean|score units|Non-case mean.\nsd|score units|Positive non-case standard deviation.",
        ),
        "LogNormalScoreScale": (
            "score_scale",
            "score_scale",
            "kind|selection|Lognormal non-case distribution.\nlog_mean|natural-log units|Mean on the log scale.\nlog_sd|natural-log units|Positive standard deviation on the log scale.",
        ),
        "LogitNormalScoreScale": (
            "score_scale",
            "score_scale",
            "kind|selection|Logit-normal non-case distribution.\nlogit_mean|logit units|Mean on the logit scale; bounded scores are not automatically calibrated risks.\nlogit_sd|logit units|Positive standard deviation on the logit scale.",
        ),
        "LogitNormalComponent": (
            "score_scale",
            "score_scale",
            "weight|proportion|Strictly positive supplied component weight; accepted rounding is normalized for calculation and recorded separately.\nlogit_mean|logit units|Component mean on the logit scale.\nlogit_sd|logit units|Strictly positive component standard deviation on the logit scale.",
        ),
        "LogitNormalMixtureScoreScale": (
            "score_scale",
            "score_scale",
            "kind|selection|Mixture of logit-normal non-case distributions; does not establish risk calibration.\ncomponents|component list|One to four immutable components; replace the whole list when overriding. Inversion is deterministic and introduces no component sampling.",
        ),
        "ModelCard": (
            "prediction",
            "configuration",
            """
id|identifier|Unique arbitrary configured model ID; conventional is reserved.
label|text|Model display label.
noise_identity|identifier|Stable independent noise stream identity, preserved when reusing a card.
origin|evidence category|Illustrative, published or author-supplied model evidence.
auc|optional specification|Explicit scalar AUC specification; missing method fails without fallback.
cindex|optional specification|Explicit scalar C-index specification.
roc|optional specification|Explicit supplied ROC specification.
""",
        ),
        "ModelSpec": (
            "prediction",
            "configuration",
            "noise_identity|identifier|Selected model's stable independent noise stream identity.\norigin|evidence category|Selected card's origin.\ndefinition|configuration union|Only the experiment-selected Gaussian or ROC definition.",
        ),
        "ExperimentFile": (
            "configuration",
            "configuration",
            """
id|identifier|Experiment identity, also used for publication directory.
title|text|Experiment/report title.
defaults|path|Shared baseline file relative to experiment file.
method|selection|One common auc/cindex/roc method required in every selected model card.
model_cards|paths|Selected card files relative to experiment file; order determines strategy order.
reference|strategy ID|Selected reference strategy for paired comparisons.
comparators|strategy IDs|Optional conventional age-based comparator without a prediction card.
overrides|checked mapping|Existing setting paths overridden after baseline/card composition; identity selections belong in experiment fields.
""",
        ),
        "Settings": (
            "configuration",
            "configuration",
            """
study_name|identifier|Resolved experiment identity.
method|selection|Resolved common prediction generation method.
strategies|strategy IDs|Ordered selected risk models plus explicit conventional comparator.
reference|strategy ID|Selected comparator used for paired differences.
analyses|analysis selections|Baseline all resolves to valuation_psa and sensitivity; explicit list replaces that policy, including empty.
inputs|configuration block|Scientific input sources and supported lookup rules.
clinical_calibration|configuration block|Independent cure preparation controls.
detection_calibration|configuration block|Independent digital fitting and validation controls.
population|configuration block|Study population, ages and calendar context.
disease|configuration block|Natural history parameters and fixed time rules.
density|configuration block|Density mechanism selection.
detection|configuration block|Mammography, attendance and workup conventions.
treatment|configuration block|Treatment and subtype assumptions.
models|keyed model collection|Serialized as a model-ID mapping; internally immutable sorted key/spec pairs. IDs are arbitrary.
prediction|configuration block|Common endpoint, noise, fitting, measurement and allocation controls.
screening|configuration block|Common screening policy for all compared risk models.
economics|configuration block|Prices, utilities, discounting and WTP.
execution|configuration block|Scientific seed and operational controls.
psa|configuration block|Price-only uncertainty controls, active when valuation_psa is selected.
sensitivity|configuration block|Scenario catalog, active when sensitivity is selected.
presentation|configuration block|Saved-report controls.
""",
        ),
    }
)

# Direct consumer refinements; broad group ownership does not imply causation.
CONSUMERS = {
    "Disease.cycle_years": [
        "onset",
        "growth",
        "mortality",
        "detection",
        "clinical",
        "valuation",
    ],
    "Disease.ordering": ["clinical"],
    "Disease.onset_lag_direction": ["onset"],
    "Disease.onset_lag_years": ["onset"],
    "Disease.onset_proportion": ["onset"],
    "Disease.lmp_fraction": ["onset", "growth"],
    "Disease.distant_survival_law": ["mortality", "cure_fit"],
    "Population.entry_age": [
        "population",
        "prediction",
        "policy",
        "clinical",
        "allocation",
    ],
    "Population.entry_year": [
        "onset",
        "mortality",
        "detection",
        "cure_fit",
        "detection_fit",
    ],
    "Population.entry_month": [
        "onset",
        "mortality",
        "detection",
        "cure_fit",
        "detection_fit",
    ],
    "Population.maximum_age": ["population", "clinical", "prediction"],
    "Population.calibration_n": ["population", "prediction_fit"],
    "Population.validation_n": ["population", "prediction_fit"],
    "Population.replications": ["population", "comparison"],
    "Inputs.apc_extrapolation": ["onset"],
    "Inputs.survival_age_extrapolation": ["mortality", "cure_fit"],
    "Inputs.survival_tail": ["mortality", "cure_fit"],
    "Treatment.stages": ["treatment", "cure_fit", "costs", "health"],
    "Treatment.scenario": ["treatment", "cure_fit"],
    "Treatment.subtype_source": ["treatment", "mortality", "cure_fit"],
    "Detection.mechanism": ["detection_fit", "detection"],
    "Detection.interval_cancer_window_years": ["treatment"],
    "Screening.percentiles": ["prediction_fit", "policy"],
    "Economics.willingness_to_pay": ["comparison", "psa"],
    "Economics.confidence_level": ["comparison"],
    "Economics.screening_harm_years": ["clinical", "health"],
    "Economics.diagnostic_harm_years": ["clinical", "health"],
    "Execution.seed": [
        "population",
        "growth",
        "density",
        "cure_fit",
        "detection_fit",
        "prediction",
        "allocation",
        "psa",
    ],
    "Execution.output_root": ["results"],
    "Execution.progress": ["presentation"],
    "Settings.analyses": ["psa", "sensitivity"],
    "Settings.reference": ["comparison", "sensitivity"],
    "ExperimentFile.reference": ["configuration", "comparison"],
    "ModelCard.noise_identity": ["prediction", "allocation"],
    "ModelSpec.noise_identity": ["prediction", "allocation"],
}

for _field in (
    "currency",
    "price_year",
    "perspective",
    "cost_discount_rate",
    "screening_cost",
    "prediction_cost",
    "false_imaging_cost",
    "age_bands",
    "true_workup_costs",
    "false_biopsy_costs",
    "treatment_costs",
    "terminal_costs",
    "annual_followup_costs",
):
    CONSUMERS[f"Economics.{_field}"] = ["costs"]
for _field in (
    "health_discount_rate",
    "utility_ages",
    "utility_values",
    "utility_interpolation",
    "stage_utility_decrements",
    "stage_decrement_durations",
    "screening_harm_decrement",
    "diagnostic_harm_decrement",
    "utility_min",
    "utility_max",
):
    CONSUMERS[f"Economics.{_field}"] = ["health"]

# Every Pydantic model validator must have a semantic explanation here.
VALIDATORS = {
    "UniformScoreScale.bounds": "Uniform bounds must increase and their difference must remain finite.",
    "LogitNormalMixtureScoreScale.weight_total": "Require one to four positive-weight components with a total between 0.999999 and 1.000001 inclusive; retain supplied weights and normalize for calculation.",
    "ScalarSource.evidence": "Source score description, citation and population cannot be blank; reported interval endpoints must be ordered.",
    "ScalarSpecification.acknowledgement": "Acknowledged source transport requires a nonblank rationale.",
    "GaussianDefinition.metric_matches": "Gaussian AUC requires binary_auc source metric; Gaussian C-index requires harrell_cindex.",
    "ROCSource.check_interval": "Reported ROC AUC interval endpoints must be ordered.",
    "ROCSpecification.acknowledgements": "Acknowledged source transport or AUC discrepancy requires its own nonblank rationale.",
    "ModelCard.available": "A card needs at least one explicit auc/cindex/roc/empirical specification; conventional is reserved.",
    "Models.from_mapping": "Compile a keyed model mapping into sorted immutable key/spec pairs.",
    "Models.unique": "Model IDs are unique and conventional is reserved.",
    "Screening.ordered_hard_cutoffs": "Require two finite increasing hard thresholds in selected-score units.",
    "AgeDensityAllocation.ordered_bounds": "Allocation coefficient lower bound must be strictly below the upper bound.",
    "Sensitivity.unique_selections": "Each area/test/combined-scenario selection must be unique.",
    "Settings.resolve_analyses": "The shorthand all resolves to valuation_psa and sensitivity; an explicit list replaces it.",
    "Settings.check_consistency": "Apply the cross-field constraints listed in configuration_rules before preparing any scientific work.",
}

CONFIGURATION_RULES = [
    "All runtime settings are recursively immutable, unknown inputs and nonfinite numbers are rejected. A field schema's enum/const is authoritative; source-evidence enums do not enable new simulation mechanisms.",
    "Allocation requires density enabled and entry age >=40. Density requires preparation age <40, digital detection, and 50 <= screening start <= stop <=74.",
    "Density detection references require preparation <40, screening exactly 50-74 and maximum age >75. Without density: preparation < reference start <40 <65 < reference stop < maximum. Reference ages lie on the half-year grid.",
    "Require population preparation < entry < maximum, and entry <= screening start <= stop < maximum. Population ages, screening ages/intervals, prediction horizon, cure reference years and LMP dwell lie on the half-year grid.",
    "Utility ages strictly increase, contain at least two entries and match utility values. Utility min < max and all baseline utility values lie within those bounds. Tariff ages strictly increase; workup vectors each have one more entry than tariff ages.",
    "Stages must be exactly in_situ, localized, regional, distant. Treatment/terminal/follow-up prices and stage losses/durations each have four entries. Durations are nonnegative or -1 for ongoing loss.",
    "Screening cutoff_mode selects percentile (default) or hard. Two percentiles satisfy 0 < first < second <1; two finite hard cutoffs strictly increase. Only the selected pair affects policy identities. Final-score equality receives the more intensive band, including intentional ROC ties. Exactly three positive intervals are required; interval ordering is not otherwise constrained by the validator.",
    "Aggressive plus highly-aggressive probability <=1. Initial diameter < LMP maximum < tumor maximum. Aggressive nodes < distant nodes. Prediction coefficient lower < upper.",
    "Strategies are nonempty and unique, reference is selected, and risk strategies exactly match model IDs. Independent model noise identities are distinct; explicit draw groups couple quantiles across representations. Optional analyses are unique. WTP is nonempty and nonnegative; order and duplicate WTP values are not prohibited by configuration validation.",
    "Sensitivity model selections are unique selected nonreference risk models. Scenario settings are separately validated when constructed: out-of-range/off-grid/unreachable scenarios are reported unavailable, not clipped. Execution/fitting failures are failed scenarios.",
    "Each condition uses its explicitly selected method; simple experiments may select one common method. Its prediction and evaluation horizons equal the experiment prediction horizon. Missing selected specifications fail without fallback; unused ROC specifications do not load curve files.",
    "Known source endpoint/case/control/competing-death/censoring differences require transport acknowledgement. Unknown definitions produce warnings. Published scalar cards require a source citation and reported value. Scenario targets remain separate from reported evidence.",
    "Baseline cannot define experiment identity/model selection. Compose baseline plus selected cards, then checked experiment overrides, then checked explicit run overrides. Unknown paths and conflicting run override paths fail. Changing score-scale kind requires a complete valid family object.",
    "Defaults/card paths resolve relative to the experiment; ROC paths resolve relative to the owning card even under overrides. Output/cache/input-directory paths resolve from the working directory.",
]

ASSUMPTION_COMPONENTS = {
    "scientific_validation": ["system"],
    "source_hierarchy": ["inputs"],
    "natural_history": ["growth", "onset"],
    "onset": ["onset"],
    "population": ["population", "density"],
    "timing": ["clinical", "growth", "mortality"],
    "selection": ["population"],
    "detection": ["detection", "detection_fit"],
    "mortality": ["mortality"],
    "treatment": ["treatment", "cure_fit"],
    "screening": ["policy"],
    "prediction": ["prediction", "prediction_fit", "allocation", "score_scale"],
    "economics": ["valuation", "costs", "health", "comparison"],
    "uncertainty": ["comparison", "psa"],
    "validation": ["density", "results"],
    "sensitivity": ["sensitivity"],
}

# Empirical inputs and paired representations.
EMPIRICAL_FIELDS = """
scores_path|path|Case/control score-frequency CSV; preserves observed support and ties.
prediction_horizon_years|years|Riskonomix endpoint horizon to which source distributions are applied.
evaluation_horizon_years|years|Riskonomix performance assessment horizon.
score_scale|configuration|Native observed score units; empirical scores are not transformed.
acknowledge_transport|boolean|Acknowledgement of source endpoint and horizon transfers.
transport_rationale|text|Explanation of the selected endpoint transfer.
source|evidence record|Source population, labels, units and sample size.
"""
FIELD_GROUPS.update(
    {
        "EmpiricalSpecification": ("prediction", "prediction_fit", EMPIRICAL_FIELDS),
        "EmpiricalDefinition": (
            "prediction",
            "prediction_fit",
            EMPIRICAL_FIELDS
            + "\nlabel|text|Selected condition display label.\ngenerator|selection|Observed score-frequency sampling.",
        ),
        "Condition": (
            "configuration",
            "configuration",
            """
id|identifier|Unique strategy alias within this experiment.
card|path|Reusable model card relative to the experiment file.
method|selection|Selected empirical, ROC, AUC or C-index specification.
label|optional text|Condition label override; does not change science.
family|identifier|Physical model identity shared across information levels.
information_level|optional selection|Empirical, ROC or AUC comparison group.
draw_group|optional identifier|Explicit shared quantile stream for paired representations; independent streams otherwise.
prediction_cost|optional USD per prediction|Experiment price overriding the common economic default, including zero.
""",
        ),
    }
)
for _name, _extra in {
    "ScalarSpecification": "construction|selection|Fit Gaussian scores to calibration data or construct analytic binormal AUC separation.",
    "GaussianDefinition": "construction|selection|Fit Gaussian scores to calibration data or construct analytic binormal AUC separation.",
    "ModelCard": "empirical|optional specification|Observed case/control score-frequency input.\nscore_scale_path|optional path|Single reusable non-case distribution TOML for selected AUC/ROC specifications.\nsource_metadata_path|optional path|Importer provenance snapshot; descriptive evidence only.",
    "ModelSpec": "family|optional identifier|Physical model identity across information levels.\ninformation_level|optional selection|Comparison group for empirical, ROC or AUC inputs.\ndraw_group|optional identifier|Explicit shared ranking quantile stream; independent by default.\nprediction_cost|optional USD per prediction|Condition price; changes valuation only.",
    "ExperimentFile": "conditions|condition records|Explicit per-condition selections, mutually exclusive with global method/card selection.",
}.items():
    _owner, _consumer, _lines = FIELD_GROUPS[_name]
    FIELD_GROUPS[_name] = (_owner, _consumer, _lines + "\n" + _extra)
VALIDATORS.update(
    {
        "EmpiricalSpecification.acknowledgement": "Known source transfers require explicit nonempty acknowledgement; empirical scores retain their native units.",
        "ModelCard.shared_scale_placeholder": "A shared scale file supplies the selected AUC/ROC scale; conflicting inline scales are rejected.",
        "ExperimentFile.selection": "Require one selection interface: global method/cards or unique explicit conditions.",
    }
)
VALIDATORS["Condition.matching_level"] = (
    "A declared information level must match the selected empirical, ROC or AUC method."
)


# Fixed external covariate relationships and information-level policy results.
FIELD_GROUPS.update(
    {
        "CovariateEquation": (
            "allocation",
            "prediction",
            """
intercept|normalized response units|External within-outcome intercept, retained for provenance; cancels from ordering.
beta_age|normalized response units per year|Full-precision external linear age coefficient after residual-SD normalization.
density_effects|normalized response units|Ordered density A/B/C/D effects with A as reference.
residual_sd|normalized response units|Fixed residual standard deviation one.
""",
        ),
        "CovariateEffects": (
            "allocation",
            "prediction",
            """
reference_age|years|External equations center age at 50.
case|equation|Fixed normalized case-specific equation.
control|equation|Fixed normalized non-case-specific equation.
source_sha256|SHA-256|Hash of the complete external parameter CSV.
""",
        ),
    }
)
for _name, _extra in {
    "EmpiricalSpecification": "sampling|selection|Pooled case/control sampling or age/density-conditioned observed-score sampling.\nage_bandwidth_years|optional years|Positive Gaussian age bandwidth required only for conditional sampling.",
    "EmpiricalDefinition": "sampling|selection|Pooled case/control sampling or age/density-conditioned observed-score sampling.\nage_bandwidth_years|optional years|Positive Gaussian age bandwidth required only for conditional sampling.",
    "ModelSpec": "covariate_effects|optional equations|Fixed outcome-specific ordering equations for ROC/AUC and pooled empirical scores.\nresidual_draw_group|optional identifier|Shared family residual quantile for conditional empirical sampling or outcome-specific score ordering, independent of pooled score draws.",
    "Condition": "residual_draw_group|optional identifier|Shared family residual quantile for conditional sampling or shared outcome-specific ordering.",
    "ModelCard": "covariate_effects_path|optional path|External full-precision normalized linear coefficients CSV.\ncovariate_source_model|optional text|Exact source model name selecting equations from the CSV.\ncovariate_diagnostics_path|optional path|Aggregate source diagnostics and estimation uncertainty snapshot.",
}.items():
    _owner, _consumer, _lines = FIELD_GROUPS[_name]
    FIELD_GROUPS[_name] = (_owner, _consumer, _lines + "\n" + _extra)
VALIDATORS["EmpiricalSpecification.sampling_settings"] = (
    "Conditional sampling requires an explicit positive age bandwidth; pooled sampling rejects one."
)

_AUC_FIELDS = (
    FIELD_GROUPS["ScalarSpecification"][2]
    + """
roc_family|configuration union|Population ROC assumed for a scalar AUC. Shape parameters apply only to the selected family.
occult_scores|configuration union|Native score law for prevalent occult disease in an AUC model.
"""
)
FIELD_GROUPS.update(
    {
        "AUCSpecification": ("prediction", "prediction_fit", _AUC_FIELDS),
        "AUCDefinition": (
            "prediction",
            "prediction_fit",
            _AUC_FIELDS
            + """
label|text|Selected model display label.
generator|selection|Equal Gaussian or other parametric AUC generator.
""",
        ),
        "SimpleROCFamily": (
            "prediction",
            "prediction_fit",
            "kind|selection|Equal binormal, either Lehmann orientation, or equal-scale bilogistic ROC.",
        ),
        "UnequalBinormal": (
            "prediction",
            "prediction_fit",
            "kind|selection|Unequal-variance binormal ROC.\nsd_ratio|ratio|Latent case SD divided by control SD.",
        ),
        "BetaROC": (
            "prediction",
            "prediction_fit",
            "kind|selection|Concave beta CDF ROC.\nconcentration|shape|Sum of the two beta shapes at fixed AUC.",
        ),
        "ProperBinormal": (
            "prediction",
            "prediction_fit",
            "kind|selection|Likelihood-ratio binormal ROC.\nnoncentrality|shape|Control noncentrality in the bi-chi-squared representation.\nbranch|selection|Wider or narrower latent case distribution.",
        ),
        "GaussianOccultScores": (
            "prediction",
            "prediction_fit",
            "kind|selection|Ordinary Gaussian noise for occult women.",
        ),
        "InterpolatedOccultScores": (
            "prediction",
            "prediction_fit",
            "kind|selection|Interpolate matched native case and control quantiles.\ncase_weight|fraction|Zero gives the control quantile and one the case quantile.",
        ),
        "AUCDefaults": (
            "prediction",
            "prediction_fit",
            """
roc_family|selection|Default ROC family for a scalar AUC.
occult_scores|selection|Default occult-score law for a scalar AUC.
sd_ratio|ratio|Default unequal-binormal case/control SD ratio.
concentration|shape|Default beta shape sum.
noncentrality|shape|Default proper-binormal control noncentrality.
branch|selection|Default proper-binormal variance branch.
case_weight|fraction|Default occult interpolation weight.
population_auc_tolerance|AUC units|Maximum absolute error in deterministic population inversion.
solver_iterations|iterations|Maximum root-finder iterations for population inversion.
""",
        ),
    }
)
_owner, _consumer, _fields = FIELD_GROUPS["Prediction"]
FIELD_GROUPS["Prediction"] = (
    _owner,
    _consumer,
    _fields
    + "\nauc_defaults|configuration block|Family selection defaults and population solver settings.",
)
VALIDATORS.update(
    {
        "AUCSpecification.selection_defaults": "Resolve selected family and occult defaults and use population construction for alternatives.",
        "AUCSpecification.family_target": "Binary AUC evidence, valid family target, concave beta shapes and supported construction.",
        "AUCDefinition.generator_matches": "The generator identity must match the resolved ROC family.",
        "GaussianDefinition.metric_matches": "The C-index generator requires Harrell concordance evidence and finite-sample fitting.",
    }
)
