"""Explicit schemas for scientific records, including empty and nested tables.

Record constructors use complete schemas rather than sampling early records:
rare clinical events and absent diagnoses must have the same types in every run.
"""

from collections.abc import Sequence
from typing import Any

import polars as pl

TABLE_SCHEMAS: dict[str, pl.Schema] = {
    "sampling_support": pl.Schema(
        {
            **dict.fromkeys("model_id role outcome density".split(), pl.String),
            **dict.fromkeys(
                "replication source_count source_records sampled_women".split(),
                pl.Int64,
            ),
            **dict.fromkeys(
                "age age_min age_max weighted_age effective_sample_size".split(),
                pl.Float64,
            ),
            "extrapolation": pl.Boolean,
        }
    ),
    "score_scale_operating_points": pl.Schema(
        {
            **dict.fromkeys("model_id point_kind threshold_kind".split(), pl.String),
            "point_index": pl.Int64,
            **dict.fromkeys(
                "native_threshold score_threshold target_fpr target_tpr selected_fpr_gt selected_tpr_gt selected_fpr_ge selected_tpr_ge".split(),
                pl.Float64,
            ),
        }
    ),
    "score_distributions": pl.Schema(
        {
            **dict.fromkeys("model_id score_kind group".split(), pl.String),
            **dict.fromkeys("bin_index n n_group".split(), pl.Int64),
            **dict.fromkeys(
                "lower upper density theoretical_control_density".split(), pl.Float64
            ),
        }
    ),
    "allocation_diagnostics": pl.Schema(
        {
            **dict.fromkeys(
                "model_id role generator configuration_json execution_seed noise_identity reason".split(),
                pl.String,
            ),
            **dict.fromkeys(
                "replication n_total n_eligible n_excluded n_cases n_controls n_incomplete n_occult n_resolved n_comparable evaluations bootstrap_samples bootstrap_successes".split(),
                pl.Int64,
            ),
            **dict.fromkeys(
                "target coefficient residual original_auc final_auc original_cindex final_cindex confidence".split(),
                pl.Float64,
            ),
            **dict.fromkeys(
                "tuned target_matched constant_scoring_age".split(), pl.Boolean
            ),
            "confidence_interval": pl.List(pl.Float64),
        }
    ),
    "allocation_traces": pl.Schema(
        {
            **dict.fromkeys("model_id role".split(), pl.String),
            **dict.fromkeys("replication evaluation".split(), pl.Int64),
            **dict.fromkeys("coefficient achieved target".split(), pl.Float64),
        }
    ),
    "allocation_subgroups": pl.Schema(
        {
            **dict.fromkeys(
                "model_id role group density outcome_group score_kind metric reason".split(),
                pl.String,
            ),
            **dict.fromkeys(
                "replication n n_cases n_controls n_comparable bootstrap_samples bootstrap_successes".split(),
                pl.Int64,
            ),
            **dict.fromkeys(
                "age mean sd minimum maximum achieved confidence".split(), pl.Float64
            ),
            "quantiles": pl.List(pl.Float64),
            "confidence_interval": pl.List(pl.Float64),
        }
    ),
    "density_diagnostics": pl.Schema(
        {
            **dict.fromkeys("role age_group density".split(), pl.String),
            **dict.fromkeys(
                "replication retained_women trajectory_count onsets lmp_onsets progressive_onsets".split(),
                pl.Int64,
            ),
            **dict.fromkeys(
                "source_prevalence relative_risk source_mean_relative_risk retained_prevalence eligible_person_years expected_onsets population_average_expected_onsets potential_onset_rate_per_100000".split(),
                pl.Float64,
            ),
        }
    ),
    "histories": pl.Schema(
        {
            "density": pl.List(pl.String),
            **dict.fromkeys(
                "attendance_draws biopsy_draws screening_draws symptom_draws".split(),
                pl.List(pl.Float64),
            ),
            **dict.fromkeys("candidate replication".split(), pl.Int64),
            "eligible": pl.Boolean,
            **dict.fromkeys(
                "entry_age followup_age other_death_age preentry_diagnosis_age".split(),
                pl.Float64,
            ),
            "episodes": pl.List(
                pl.Struct(
                    {
                        "cure_draw": pl.Float64,
                        "distant_age": pl.Float64,
                        "episode_id": pl.Int64,
                        "growth": pl.Float64,
                        "initial_nodes": pl.Int64,
                        "lmp": pl.Boolean,
                        "onset_age": pl.Float64,
                        "regression_age": pl.Float64,
                        "subtype_draw": pl.Float64,
                        "survival_draw": pl.Float64,
                        "trajectory": pl.List(
                            pl.Struct(
                                {
                                    "age": pl.Float64,
                                    "diameter": pl.Float64,
                                    "nodes": pl.Int64,
                                    "resolved": pl.Boolean,
                                    "stage": pl.String,
                                }
                            )
                        ),
                    }
                )
            ),
            **dict.fromkeys("role woman_id".split(), pl.String),
        }
    ),
    "endpoints": pl.Schema(
        {
            "replication": pl.Int64,
            **dict.fromkeys("role status woman_id".split(), pl.String),
            **dict.fromkeys("signal time".split(), pl.Float64),
        }
    ),
    "calibration": pl.Schema(
        {
            "preparation_kind": pl.String,
            "theoretical_auc": pl.Float64,
            **dict.fromkeys("achieved coefficient target".split(), pl.Float64),
            **dict.fromkeys(
                "calibration_fingerprint generator model_id reason".split(), pl.String
            ),
            **dict.fromkeys("iterations n_comparable".split(), pl.Int64),
            "sample_counts": pl.Struct(
                {
                    "competing_death": pl.Int64,
                    "event_free": pl.Int64,
                    "incident": pl.Int64,
                    "incomplete": pl.Int64,
                    "occult": pl.Int64,
                    "resolved": pl.Int64,
                    "total": pl.Int64,
                }
            ),
            "success": pl.Boolean,
            "trace": pl.List(pl.List(pl.Float64)),
        }
    ),
    "validation": pl.Schema(
        {
            "theoretical_auc": pl.Float64,
            **dict.fromkeys(
                "achieved coefficient confidence target".split(), pl.Float64
            ),
            **dict.fromkeys(
                "bootstrap_samples bootstrap_successes n_comparable".split(), pl.Int64
            ),
            "confidence_interval": pl.List(pl.Float64),
            **dict.fromkeys(
                "generator model_id reason uncertainty_method".split(), pl.String
            ),
            "sample_counts": pl.Struct(
                {
                    "competing_death": pl.Int64,
                    "event_free": pl.Int64,
                    "incident": pl.Int64,
                    "incomplete": pl.Int64,
                    "occult": pl.Int64,
                    "resolved": pl.Int64,
                    "total": pl.Int64,
                }
            ),
            "valid": pl.Boolean,
        }
    ),
    "traces": pl.Schema(
        {
            **dict.fromkeys("achieved coefficient target".split(), pl.Float64),
            "evaluation": pl.Int64,
            "model_id": pl.String,
        }
    ),
    "auc_operating_points": pl.Schema(
        {
            **dict.fromkeys(("model_id", "roc_family"), pl.String),
            **dict.fromkeys(("point_index", "n_cases", "n_controls"), pl.Int64),
            **dict.fromkeys(
                ("fpr", "tpr", "threshold", "observed_fpr", "observed_tpr"), pl.Float64
            ),
        }
    ),
    "roc_vertices": pl.Schema(
        {
            "model_id": pl.String,
            "point_index": pl.Int64,
            **dict.fromkeys("fpr tpr threshold".split(), pl.Float64),
        }
    ),
    "roc_intervals": pl.Schema(
        {
            "model_id": pl.String,
            "segment_index": pl.Int64,
            **dict.fromkeys(
                "score_lower score_upper control_mass case_mass".split(), pl.Float64
            ),
        }
    ),
    "roc_operating_points": pl.Schema(
        {
            **dict.fromkeys("model_id point_kind reason".split(), pl.String),
            **dict.fromkeys("point_index n_cases n_controls".split(), pl.Int64),
            **dict.fromkeys(
                "threshold target_fpr target_tpr achieved_fpr achieved_tpr".split(),
                pl.Float64,
            ),
        }
    ),
    "roc_empirical": pl.Schema(
        {
            "model_id": pl.String,
            "point_index": pl.Int64,
            **dict.fromkeys("fpr tpr threshold".split(), pl.Float64),
        }
    ),
    "roc_summary": pl.Schema(
        {
            **dict.fromkeys(
                "model_id definition_id secondary_cindex_reason secondary_cindex_role".split(),
                pl.String,
            ),
            **dict.fromkeys(
                "theoretical_auc published_auc published_cindex secondary_cindex".split(),
                pl.Float64,
            ),
        }
    ),
    "clinical_calibration": pl.Schema(
        {
            **dict.fromkeys(
                "achieved_survival baseline_achieved_survival baseline_cure baseline_raw_cure baseline_residual baseline_target cure diagnosis_weight effect effective_tumors fully_cured_survival previous_residual raw_cure residual residual_pp terminal_diagnosis_weight treated_target uncured_survival".split(),
                pl.Float64,
            ),
            **dict.fromkeys(
                "age_group baseline_status previous_status reason size_group stage status subtype".split(),
                pl.String,
            ),
            **dict.fromkeys(
                "baseline_target_matched boundary_solution calculation_defined success target_matched".split(),
                pl.Boolean,
            ),
            **dict.fromkeys("contributing_tumors reference_tumors".split(), pl.Int64),
        }
    ),
    "detection_calibration": pl.Schema(
        {
            **dict.fromkeys(
                "achieved cancer_weight difference_pp effective_histories target".split(),
                pl.Float64,
            ),
            **dict.fromkeys(
                "age_group density cancer_type interval reason reference_role".split(),
                pl.String,
            ),
            **dict.fromkeys("calculation_defined target_matched".split(), pl.Boolean),
            **dict.fromkeys(
                "contributing_histories reference_histories".split(), pl.Int64
            ),
        }
    ),
    "detection_validation": pl.Schema(
        {
            **dict.fromkeys(
                "achieved cancer_weight difference_pp effective_histories target".split(),
                pl.Float64,
            ),
            **dict.fromkeys(
                "age_group density cancer_type interval reason reference_role".split(),
                pl.String,
            ),
            **dict.fromkeys("calculation_defined target_matched".split(), pl.Boolean),
            **dict.fromkeys(
                "contributing_histories reference_histories".split(), pl.Int64
            ),
        }
    ),
    "detection_curves": pl.Schema(
        {
            "interval": pl.String,
            "age_group": pl.String,
            "density": pl.String,
            **dict.fromkeys("diameter_cm probability".split(), pl.Float64),
        }
    ),
    "predictions": pl.Schema(
        {
            **dict.fromkeys(
                "endpoint_status model_id role woman_id scoring_density".split(),
                pl.String,
            ),
            **dict.fromkeys(
                "endpoint_time score original_score native_score native_original_score scoring_age signal".split(),
                pl.Float64,
            ),
            **dict.fromkeys(("thresholds", "native_thresholds"), pl.List(pl.Float64)),
            "replication": pl.Int64,
            "allocation_eligible": pl.Boolean,
        }
    ),
    "clinical_events": pl.Schema(
        {
            **dict.fromkeys(
                "boundary_order episode_id nodes replication".split(), pl.Int64
            ),
            **dict.fromkeys(
                "cause event density modality mode regimen result stage strategy subtype woman_id".split(),
                pl.String,
            ),
            **dict.fromkeys(
                "cure_probability diameter distant_age exposure_age relative_risk gap_years potential_cancer_death_age sensitivity specificity time".split(),
                pl.Float64,
            ),
            **dict.fromkeys("cured er her2 terminal".split(), pl.Boolean),
        }
    ),
    "clinical_outcomes": pl.Schema(
        {
            **dict.fromkeys(
                "cure_probability diagnosis_time end_time interval_years score".split(),
                pl.Float64,
            ),
            **dict.fromkeys("cured er her2".split(), pl.Boolean),
            **dict.fromkeys(
                "death_cause diagnosis_mode diagnosis_stage regimen strategy subtype woman_id".split(),
                pl.String,
            ),
            **dict.fromkeys(
                "end_order false_negative false_positive nonattendance replication screens true_negative true_positive".split(),
                pl.Int64,
            ),
        }
    ),
    "resource_events": pl.Schema(
        {
            **dict.fromkeys("age quantity time".split(), pl.Float64),
            **dict.fromkeys("boundary_order episode_id replication".split(), pl.Int64),
            **dict.fromkeys("resource stage strategy woman_id".split(), pl.String),
        }
    ),
    "health_intervals": pl.Schema(
        {
            **dict.fromkeys("age diagnosis_time end start".split(), pl.Float64),
            **dict.fromkeys(
                "diagnosis_stage state strategy woman_id".split(), pl.String
            ),
            "replication": pl.Int64,
        }
    ),
    "harms": pl.Schema(
        {
            **dict.fromkeys("end start".split(), pl.Float64),
            **dict.fromkeys("kind strategy woman_id".split(), pl.String),
            "replication": pl.Int64,
        }
    ),
}


def records_frame(name: str, records: Sequence[dict[str, Any]]) -> pl.DataFrame:
    """Construct a current-format table without dropping unexpected fields."""
    schema = TABLE_SCHEMAS[name]
    unknown = set().union(*(row.keys() for row in records)) - set(schema)
    if unknown:
        raise ValueError(f"Unexpected {name} fields: {sorted(unknown)}")
    return pl.from_dicts(records, schema=schema, strict=True)


TABLE_SCHEMAS["cutoff_audit"] = pl.Schema(
    {
        **dict.fromkeys("scenario_id model_id role strategy".split(), pl.String),
        **dict.fromkeys(
            "cutoff_index n_total n_cases n_controls at_or_above equal_to_cutoff".split(),
            pl.Int64,
        ),
        **dict.fromkeys(
            "cutoff selection_fraction observed_fpr observed_tpr expected_fpr expected_tpr".split(),
            pl.Float64,
        ),
    }
)
# One row per risk band: band 1 holds the lowest scores; lower bounds are
# inclusive, so a score equal to a cutoff joins the higher band.
TABLE_SCHEMAS["risk_bands"] = pl.Schema(
    {
        **dict.fromkeys("scenario_id model_id role strategy".split(), pl.String),
        **dict.fromkeys("band band_count n_women".split(), pl.Int64),
        **dict.fromkeys("lower upper fraction interval_years".split(), pl.Float64),
    }
)
