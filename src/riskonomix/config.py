"""Required, validated configuration compiled into recursively frozen models."""

from __future__ import annotations

import copy
import itertools
import json
import math
import tomllib
from math import fsum
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    TypeAdapter,
    ValidationInfo,
    field_validator,
    model_serializer,
    model_validator,
)

Probability = Annotated[float, Field(ge=0, le=1)]
Positive = Annotated[float, Field(gt=0)]
Nonnegative = Annotated[float, Field(ge=0)]
Count = Annotated[int, Field(gt=0)]


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class NativeScoreScale(Frozen):
    kind: Literal["native"]


class UniformScoreScale(Frozen):
    kind: Literal["uniform"]
    lower: float
    upper: float

    @model_validator(mode="after")
    def bounds(self) -> UniformScoreScale:
        import math

        if not self.lower < self.upper or not math.isfinite(self.upper - self.lower):
            raise ValueError("Uniform score bounds must have a finite positive width")
        return self


class NormalScoreScale(Frozen):
    kind: Literal["normal"]
    mean: float
    sd: Positive


class LogNormalScoreScale(Frozen):
    kind: Literal["lognormal"]
    log_mean: float
    log_sd: Positive


class LogitNormalScoreScale(Frozen):
    kind: Literal["logitnormal"]
    logit_mean: float
    logit_sd: Positive


class LogitNormalComponent(Frozen):
    weight: Positive
    logit_mean: float
    logit_sd: Positive


class LogitNormalMixtureScoreScale(Frozen):
    kind: Literal["logitnormal_mixture"]
    components: Annotated[
        tuple[LogitNormalComponent, ...], Field(min_length=1, max_length=4)
    ]

    @model_validator(mode="after")
    def weight_total(self) -> LogitNormalMixtureScoreScale:
        try:
            total = fsum(component.weight for component in self.components)
        except OverflowError as exc:
            raise ValueError("Mixture weights must sum to 1 within 0.000001") from exc
        if not 1 - 1e-6 <= total <= 1 + 1e-6:
            raise ValueError("Mixture weights must sum to 1 within 0.000001")
        return self


ScoreScale = Annotated[
    NativeScoreScale
    | UniformScoreScale
    | NormalScoreScale
    | LogNormalScoreScale
    | LogitNormalScoreScale
    | LogitNormalMixtureScoreScale,
    Field(discriminator="kind"),
]


class Population(Frozen):
    preparation_age: Nonnegative
    entry_age: Positive
    entry_year: int
    entry_month: Literal[1, 7]
    maximum_age: Positive
    calibration_n: Count
    validation_n: Count
    cohort_n: Count
    replications: Count
    max_candidate_multiplier: Count


class Disease(Frozen):
    cycle_years: Annotated[float, Field(ge=0.5, le=0.5)]
    ordering: Literal["six_month"]
    onset_after_regression: Literal[True]
    onset_lag_direction: Literal["biological_onset_precedes_incidence"]
    onset_lag_years: Nonnegative
    onset_proportion: Probability
    lmp_fraction: Annotated[float, Field(ge=0, lt=1)]
    initial_diameter_cm: Positive
    maximum_diameter_cm: Positive
    growth_mean_per_month: Positive
    growth_variance_per_month2: Positive
    lmp_maximum_cm: Positive
    lmp_dwell_years: Nonnegative
    in_situ_boundary_cm: Positive
    aggressive_probability: Probability
    highly_aggressive_probability: Probability
    aggressive_nodes: Count
    distant_nodes: Count
    nodal_coefficients: tuple[Nonnegative, Nonnegative, Nonnegative]
    nodal_diameter_multiplier: Positive
    nodal_time_unit: Literal["month"]
    distant_survival_law: Literal["uncured_weibull_mixture"]


class Inputs(Frozen):
    directory: Annotated[str, Field(min_length=1)]
    dataset: Literal["cisnet_selected_v3"]
    apc_extrapolation: Literal["hold_boundary"]
    survival_age_extrapolation: Literal["youngest_and_70plus"]
    survival_tail: Literal["last_annual_hazard"]


class Density(Frozen):
    mechanism: Literal["none", "cisnet_2018_age_only"]

    @property
    def enabled(self) -> bool:
        return self.mechanism != "none"


class Detection(Frozen):
    mechanism: Literal["registry_2013_film", "cisnet_2018_digital"]
    attendance: Probability
    specificity_first_gap_years: Positive
    interval_cancer_window_years: Positive
    false_positive_biopsy_probability: Probability
    workup_delay_years: Annotated[float, Field(ge=0.0, le=0.0)]


class Treatment(Frozen):
    stages: tuple[Literal["in_situ", "localized", "regional", "distant"], ...]
    scenario: Literal["most_effective_full_adherence"]
    subtype_source: Literal["bcsc_2024_all_age_pooled"]
    chemotherapy_effect: Probability
    hormonal_effect: Probability
    trastuzumab_effect: Probability
    distant_her2_effect: Probability
    in_situ_baseline_cure: Probability


class SurvivalPreparation(Frozen):
    scale_bounds: tuple[Positive, Positive]
    shape_bounds: tuple[Positive, Positive]
    optimizer_tolerance: Positive
    max_evaluations: Count

    @model_validator(mode="after")
    def ordered_bounds(self) -> SurvivalPreparation:
        if any(a >= b for a, b in (self.scale_bounds, self.shape_bounds)):
            raise ValueError("Survival preparation bounds must increase")
        return self


class ClinicalCalibration(Frozen):
    reference_tumors: Count
    reference_years: Positive
    age_step_years: Annotated[float, Field(ge=0.5, le=0.5)]
    horizon_years: Annotated[float, Field(ge=10, le=10)]
    minimum_denominator: Positive
    probability_cutoff: Annotated[float, Field(gt=0, lt=1)]
    match_tolerance: Positive


class DetectionCalibration(Frozen):
    reference_histories: Count
    validation_histories: Count
    preparation_age: Nonnegative
    maximum_age: Positive
    screening_start_age: Nonnegative
    screening_stop_age: Positive
    max_iterations: Count
    optimizer_tolerance: Positive
    match_tolerance: Probability

    intercept_bounds: tuple[float, float]
    slope_bounds: tuple[Nonnegative, Positive]

    @model_validator(mode="after")
    def curve_bounds(self) -> DetectionCalibration:
        if not (
            self.intercept_bounds[0] <= 0 <= self.intercept_bounds[1]
            and self.slope_bounds[0] <= 1 <= self.slope_bounds[1]
            and self.intercept_bounds[0] < self.intercept_bounds[1]
            and self.slope_bounds[0] < self.slope_bounds[1]
        ):
            raise ValueError(
                "Detection bounds must increase and contain the initial curve (0,1)"
            )
        return self


class ScalarSource(Frozen):
    """Evidence describes the reported metric, independently of scenario targets."""

    score_description: Annotated[str, Field(min_length=1)]
    citation: Annotated[str, Field(min_length=1)]
    population: Annotated[str, Field(min_length=1)]
    endpoint: Literal["incident_onset", "diagnosis", "other", "unknown"]
    metric: Literal["harrell_cindex", "binary_auc"]
    case_definition: Literal[
        "incident_by_horizon_before_competing_death", "other", "unknown"
    ]
    control_definition: Literal[
        "event_free_or_competing_death",
        "alive_event_free_at_horizon",
        "not_applicable",
        "other",
        "unknown",
    ]
    competing_death: Literal["control", "censored", "excluded", "unknown"]
    censoring_method: Literal[
        "right_censored", "exclude_incomplete", "none", "ipcw", "other", "unknown"
    ]
    definition_notes: str
    reported_value: Probability | None = None
    sample_size: Count | None = None
    reported_interval: tuple[Probability, Probability] | None = None

    @model_validator(mode="after")
    def evidence(self) -> ScalarSource:
        if any(
            not value.strip()
            for value in (self.score_description, self.citation, self.population)
        ):
            raise ValueError(
                "Source description, citation and population cannot be blank"
            )
        if (
            self.reported_interval
            and self.reported_interval[0] > self.reported_interval[1]
        ):
            raise ValueError("Reported discrimination interval must be ordered")
        return self


class ScalarSpecification(Frozen):
    construction: Literal["fit", "analytic"] = "fit"
    score_scale: ScoreScale
    target: Annotated[float, Field(gt=0, lt=1)]
    prediction_horizon_years: Positive
    evaluation_horizon_years: Positive
    acknowledge_transport: bool
    transport_rationale: str
    source: ScalarSource

    def transport_issues(self, endpoint: str) -> tuple[str, ...]:
        binary = self.source.metric == "binary_auc"
        expected = {
            "endpoint": endpoint,
            "case_definition": "incident_by_horizon_before_competing_death",
            "control_definition": "event_free_or_competing_death"
            if binary
            else "not_applicable",
            "competing_death": "control" if binary else "censored",
            "censoring_method": "exclude_incomplete" if binary else "right_censored",
        }
        return tuple(
            f"{key}: source={getattr(self.source, key)}, Riskonomix={value}"
            for key, value in expected.items()
            if getattr(self.source, key) not in (value, "unknown")
        )

    def source_warnings(self, endpoint: str) -> tuple[str, ...]:
        warnings = [
            f"Unknown source {key}; applying Riskonomix's convention is an unverified transport assumption."
            for key, value in self.source.model_dump().items()
            if value == "unknown"
        ]
        issues = self.transport_issues(endpoint)
        if issues:
            warnings.append(
                f"Acknowledged transport: {'; '.join(issues)}. {self.transport_rationale}"
            )
        if (
            self.source.reported_value is not None
            and self.target != self.source.reported_value
        ):
            warnings.append(
                f"Synthetic scenario target {self.target:g} differs from source-reported discrimination "
                f"{self.source.reported_value:g}; the source evidence is unchanged."
            )
        return tuple(warnings)

    @model_validator(mode="after")
    def acknowledgement(self) -> ScalarSpecification:
        if self.acknowledge_transport and not self.transport_rationale.strip():
            raise ValueError("An acknowledgement requires a nonempty rationale")
        return self


class SimpleROCFamily(Frozen):
    kind: Literal["binormal_equal", "lehmann", "lehmann_reverse", "bilogistic"]


class UnequalBinormal(Frozen):
    kind: Literal["binormal_unequal"]
    sd_ratio: Positive = 1.5


class BetaROC(Frozen):
    kind: Literal["beta"]
    concentration: Positive = 2.0


class ProperBinormal(Frozen):
    kind: Literal["proper_binormal"]
    noncentrality: Nonnegative = 1.0
    branch: Literal["case_wider", "case_narrower"] = "case_wider"


ROCFamily = Annotated[
    SimpleROCFamily | UnequalBinormal | BetaROC | ProperBinormal,
    Field(discriminator="kind"),
]


class GaussianOccultScores(Frozen):
    kind: Literal["gaussian_noise"]


class InterpolatedOccultScores(Frozen):
    kind: Literal["quantile_interpolation"]
    case_weight: Probability = 0.5


OccultScores = Annotated[
    GaussianOccultScores | InterpolatedOccultScores, Field(discriminator="kind")
]


class AUCDefaults(Frozen):
    roc_family: Literal[
        "binormal_equal",
        "binormal_unequal",
        "proper_binormal",
        "lehmann",
        "lehmann_reverse",
        "beta",
        "bilogistic",
    ]
    occult_scores: Literal["gaussian_noise", "quantile_interpolation"]
    sd_ratio: Positive
    concentration: Positive
    noncentrality: Nonnegative
    branch: Literal["case_wider", "case_narrower"]
    case_weight: Probability
    population_auc_tolerance: Positive
    solver_iterations: Count

    def block(self, name: str, value: dict[str, Any]) -> dict[str, Any]:
        kind = value.get("kind", getattr(self, name))
        if not isinstance(kind, str):
            raise ValueError(f"{name}.kind must be a selection name")
        fields = {
            "binormal_unequal": ("sd_ratio",),
            "beta": ("concentration",),
            "proper_binormal": ("noncentrality", "branch"),
            "quantile_interpolation": ("case_weight",),
        }.get(kind, ())
        adapter = (
            TypeAdapter(ROCFamily)
            if name == "roc_family"
            else TypeAdapter(OccultScores)
        )
        return adapter.validate_python(
            {"kind": kind, **{key: getattr(self, key) for key in fields}, **value}
        ).model_dump()


class AUCSpecification(ScalarSpecification):
    construction: Literal["analytic"] = "analytic"
    roc_family: ROCFamily = SimpleROCFamily(kind="binormal_equal")
    occult_scores: OccultScores = GaussianOccultScores(kind="gaussian_noise")

    @model_validator(mode="before")
    @classmethod
    def selection_defaults(cls, value: Any, info: ValidationInfo) -> Any:
        if not isinstance(value, dict):
            return value
        value = value.copy()
        defaults = (info.context or {}).get("auc_defaults")
        if defaults is not None:
            for key in ("roc_family", "occult_scores"):
                selected = value.get(key, {})
                if not isinstance(selected, dict):
                    raise ValueError(f"{key} must be a configuration table")
                value[key] = defaults.block(key, selected)
        family = value.get("roc_family", {})
        kind = (
            family.get("kind", "binormal_equal")
            if isinstance(family, dict)
            else getattr(family, "kind", None)
        )
        if kind != "binormal_equal":
            value.setdefault("construction", "analytic")
        return value

    @model_validator(mode="after")
    def family_target(self) -> AUCSpecification:
        family = self.roc_family
        if family.kind != "binormal_equal" and self.construction == "fit":
            raise ValueError(
                "Finite-sample fitting is available only for binormal_equal"
            )
        if isinstance(family, (ProperBinormal, BetaROC)) and self.target < 0.5:
            raise ValueError(f"{family.kind} requires target AUC at least 0.5")
        if isinstance(family, BetaROC) and not (
            1 / self.target <= family.concentration <= 1 / (1 - self.target)
        ):
            raise ValueError(
                "Concave beta ROC requires 1/AUC <= concentration <= 1/(1-AUC)"
            )
        if self.source.metric != "binary_auc":
            raise ValueError("Source metric must be binary_auc for AUC construction")
        return self


def auc_generator(kind: str) -> str:
    return "gaussian_auc" if kind == "binormal_equal" else "parametric_auc"


class AUCDefinition(AUCSpecification):
    label: Annotated[str, Field(min_length=1)]
    generator: Literal["gaussian_auc", "parametric_auc"]

    @model_validator(mode="after")
    def generator_matches(self) -> AUCDefinition:
        if self.generator != auc_generator(self.roc_family.kind):
            raise ValueError("AUC generator must match the selected ROC family")
        return self


class GaussianDefinition(ScalarSpecification):
    label: Annotated[str, Field(min_length=1)]
    generator: Literal["gaussian_cindex"]

    @model_validator(mode="after")
    def metric_matches(self) -> GaussianDefinition:
        if self.construction != "fit":
            raise ValueError("Analytic construction is only available for AUC")
        if self.source.metric != "harrell_cindex":
            raise ValueError("Source metric must be harrell_cindex for gaussian_cindex")
        return self


class ROCSource(Frozen):
    score_description: Annotated[str, Field(min_length=1)]
    endpoint: Literal["incident_onset", "diagnosis", "other", "unknown"]
    case_definition: Literal[
        "incident_by_horizon_before_competing_death", "other", "unknown"
    ]
    control_definition: Literal[
        "event_free_or_competing_death",
        "alive_event_free_at_horizon",
        "other",
        "unknown",
    ]
    competing_death: Literal["control", "censored", "excluded", "unknown"]
    censoring_method: Literal["exclude_incomplete", "none", "ipcw", "other", "unknown"]
    citation: Annotated[str, Field(min_length=1)]
    population: Annotated[str, Field(min_length=1)]
    origin: Literal["illustrative", "author_supplied", "digitized"]
    definition_notes: str
    published_auc: Probability | None = None
    published_cindex: Probability | None = None
    sample_size: Count | None = None
    published_auc_interval: tuple[Probability, Probability] | None = None

    @model_validator(mode="after")
    def check_interval(self) -> ROCSource:
        if (
            self.published_auc_interval
            and self.published_auc_interval[0] > self.published_auc_interval[1]
        ):
            raise ValueError("Published AUC interval must be ordered")
        return self


class ROCVariant(Frozen):
    """Hypothetical derived input; source evidence and bytes remain unchanged."""

    requested_auc: float
    source_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ROCSpecification(Frozen):
    curve_path: Annotated[str, Field(min_length=1)]
    prediction_horizon_years: Positive
    evaluation_horizon_years: Positive
    interpolation: Literal["linear"]
    score_scale: ScoreScale
    other_excluded_status_law: Literal["uniform_0_1"]
    published_auc_tolerance: Nonnegative
    sparse_warning_vertices: Count
    acknowledge_auc_discrepancy: bool
    auc_discrepancy_rationale: str
    acknowledge_transport: bool
    transport_rationale: str
    source: ROCSource
    variant: ROCVariant | None = None

    def transport_issues(self, endpoint: str) -> tuple[str, ...]:
        expected = {
            "endpoint": endpoint,
            "case_definition": "incident_by_horizon_before_competing_death",
            "control_definition": "event_free_or_competing_death",
            "competing_death": "control",
            "censoring_method": "exclude_incomplete",
        }
        return tuple(
            f"{key}: source={getattr(self.source, key)}, Riskonomix={value}"
            for key, value in expected.items()
            if getattr(self.source, key) not in (value, "unknown")
        )

    @model_validator(mode="after")
    def acknowledgements(self) -> ROCSpecification:
        for acknowledged, rationale in (
            (self.acknowledge_transport, self.transport_rationale),
            (self.acknowledge_auc_discrepancy, self.auc_discrepancy_rationale),
        ):
            if acknowledged and not rationale.strip():
                raise ValueError("An acknowledgement requires a nonempty rationale")
        return self


class ROCDefinition(ROCSpecification):
    label: Annotated[str, Field(min_length=1)]
    generator: Literal["roc_curve"]


class EmpiricalSpecification(Frozen):
    sampling: Literal["pooled", "age_density"] = "pooled"
    age_bandwidth_years: Positive | None = None

    @model_validator(mode="after")
    def sampling_settings(self) -> EmpiricalSpecification:
        if (self.sampling == "age_density") != (self.age_bandwidth_years is not None):
            raise ValueError(
                "Age/density sampling requires an explicit age bandwidth; pooled sampling does not"
            )
        return self

    scores_path: Annotated[str, Field(min_length=1)]
    prediction_horizon_years: Positive
    evaluation_horizon_years: Positive
    acknowledge_transport: bool
    transport_rationale: str
    source: ROCSource
    score_scale: NativeScoreScale = Field(
        default_factory=lambda: NativeScoreScale(kind="native")
    )

    def transport_issues(self, endpoint: str) -> tuple[str, ...]:
        expected = {
            "endpoint": endpoint,
            "case_definition": "incident_by_horizon_before_competing_death",
            "control_definition": "event_free_or_competing_death",
            "competing_death": "control",
            "censoring_method": "exclude_incomplete",
        }
        return tuple(
            f"{key}: source={getattr(self.source, key)}, Riskonomix={value}"
            for key, value in expected.items()
            if getattr(self.source, key) not in (value, "unknown")
        )

    @model_validator(mode="after")
    def acknowledgement(self) -> EmpiricalSpecification:
        if self.acknowledge_transport and not self.transport_rationale.strip():
            raise ValueError("An acknowledgement requires a nonempty rationale")
        return self


class EmpiricalDefinition(EmpiricalSpecification):
    label: Annotated[str, Field(min_length=1)]
    generator: Literal["empirical_scores"]


ModelDefinition = Annotated[
    GaussianDefinition | AUCDefinition | ROCDefinition | EmpiricalDefinition,
    Field(discriminator="generator"),
]
Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]
Method = Literal["auc", "cindex", "roc", "empirical"]
StudyMethod = Literal["auc", "cindex", "roc", "empirical", "mixed"]


class CovariateEquation(Frozen):
    intercept: float
    beta_age: float
    density_effects: tuple[float, float, float, float]
    residual_sd: Annotated[float, Field(ge=1.0, le=1.0)]


class CovariateEffects(Frozen):
    reference_age: Annotated[float, Field(ge=50.0, le=50.0)]
    case: CovariateEquation
    control: CovariateEquation
    source_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ModelCard(Frozen):
    id: Identifier
    label: Annotated[str, Field(min_length=1)]
    noise_identity: Annotated[str, Field(min_length=1)]
    origin: Literal["illustrative", "published", "author_supplied"]
    auc: AUCSpecification | None = None
    cindex: ScalarSpecification | None = None
    roc: ROCSpecification | None = None
    empirical: EmpiricalSpecification | None = None
    score_scale_path: str | None = None
    source_metadata_path: str | None = None
    covariate_effects_path: str | None = None
    covariate_source_model: str | None = None
    covariate_diagnostics_path: str | None = None

    @model_validator(mode="before")
    @classmethod
    def shared_scale_placeholder(cls, value: Any) -> Any:
        if isinstance(value, dict) and value.get("score_scale_path"):
            value = copy.deepcopy(value)
            for method in ("auc", "cindex", "roc"):
                if value.get(method) is not None:
                    if "score_scale" in value[method]:
                        raise ValueError(
                            "Choose either a common score-scale file or inline score scales"
                        )
                    value[method]["score_scale"] = {"kind": "native"}
        return value

    @model_validator(mode="after")
    def available(self) -> ModelCard:
        if bool(self.covariate_effects_path) != bool(self.covariate_source_model):
            raise ValueError(
                "External coefficients require both a path and source model"
            )
        if self.covariate_diagnostics_path and not self.covariate_effects_path:
            raise ValueError("Coefficient diagnostics require coefficient inputs")
        if self.id == "conventional" or not any(
            (self.auc, self.cindex, self.roc, self.empirical)
        ):
            raise ValueError("Model cards require a specification and a nonreserved ID")
        return self

    def select(self, method: Method, directory: Path) -> ModelDefinition:
        spec = getattr(self, method)
        if spec is None:
            raise ValueError(
                f"Model {self.id!r} lacks the selected {method} specification"
            )
        if isinstance(spec, EmpiricalSpecification):
            return EmpiricalDefinition.model_validate(
                {
                    **spec.model_dump(),
                    "scores_path": str((directory / spec.scores_path).resolve()),
                    "label": self.label,
                    "generator": "empirical_scores",
                }
            )
        if self.score_scale_path:
            scale = TypeAdapter(ScoreScale).validate_python(
                tomllib.loads((directory / self.score_scale_path).read_text())
            )
            spec = type(spec).model_validate(
                {**spec.model_dump(), "score_scale": scale.model_dump()}
            )
        if isinstance(spec, ROCSpecification):
            return ROCDefinition.model_validate(
                {
                    **spec.model_dump(),
                    "curve_path": str((directory / spec.curve_path).resolve()),
                    "label": self.label,
                    "generator": "roc_curve",
                }
            )
        if isinstance(spec, AUCSpecification):
            return AUCDefinition.model_validate(
                {
                    **spec.model_dump(),
                    "label": self.label,
                    "generator": auc_generator(spec.roc_family.kind),
                }
            )
        return GaussianDefinition(
            label=self.label,
            generator="gaussian_cindex",
            **spec.model_dump(),
        )


class ModelSpec(Frozen):
    covariate_effects: CovariateEffects | None = None
    draw_group: Annotated[str, Field(min_length=1)] | None = None
    residual_draw_group: Annotated[str, Field(min_length=1)] | None = None
    prediction_cost: Nonnegative | None = None
    noise_identity: Annotated[str, Field(min_length=1)]
    origin: Literal["illustrative", "published", "author_supplied"]
    definition: ModelDefinition


class Models(RootModel[tuple[tuple[Identifier, ModelSpec], ...]]):
    """Selected immutable models, serialized as a keyed mapping."""

    model_config = ConfigDict(frozen=True)

    @field_validator("root", mode="before", json_schema_input_type=dict[str, ModelSpec])
    @classmethod
    def from_mapping(cls, value: Any) -> Any:
        return tuple(sorted(value.items())) if isinstance(value, dict) else value

    @model_validator(mode="after")
    def unique(self) -> Models:
        names = [name for name, _ in self.root]
        if len(set(names)) != len(names) or "conventional" in names:
            raise ValueError("Require unique, nonreserved model IDs")
        return self

    @model_serializer
    def serialize(self) -> dict[str, ModelSpec]:
        return dict(self.root)

    def __getitem__(self, key: str) -> ModelSpec:
        for name, spec in self.root:
            if name == key:
                return spec
        raise ValueError(f"Unknown model ID: {key}")

    def __iter__(self):
        return (name for name, _ in self.root)

    def __len__(self) -> int:
        return len(self.root)


class Condition(Frozen):
    id: Identifier
    card: Annotated[str, Field(min_length=1)]
    method: Method
    label: Annotated[str, Field(min_length=1)] | None = None
    draw_group: Annotated[str, Field(min_length=1)] | None = None
    residual_draw_group: Annotated[str, Field(min_length=1)] | None = None
    prediction_cost: Nonnegative | None = None


class ExperimentFile(BaseModel):
    """Input document; only compiled Settings are retained at runtime."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    id: Identifier
    title: Annotated[str, Field(min_length=1)]
    defaults: Annotated[str, Field(min_length=1)]
    method: Method | None = None
    model_cards: tuple[Annotated[str, Field(min_length=1)], ...] = ()
    conditions: tuple[Condition, ...] = ()
    reference: Identifier
    comparators: tuple[Literal["conventional"], ...] = ()
    policies: tuple[ScreeningPolicy, ...] = ()
    strategy_specs: tuple[StrategySpec, ...] = ()
    overrides: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def selection(self) -> ExperimentFile:
        if self.conditions:
            if self.method is not None or self.model_cards:
                raise ValueError(
                    "Conditions cannot be combined with method/model_cards"
                )
            if len({item.id for item in self.conditions}) != len(self.conditions):
                raise ValueError("Duplicate condition ID")
        elif self.method is None:
            raise ValueError("An experiment requires a method or explicit conditions")
        return self


class DensityEffects(Frozen):
    """Additional score-ordering assumptions, using Riskonomix's density labels."""

    A: float
    B: float
    C: float
    D: float


class AgeDensityAllocation(Frozen):
    enabled: bool
    beta_age: float
    reference_age: Nonnegative
    density_effect: DensityEffects
    noise_sd: Nonnegative
    seed: Annotated[int, Field(ge=0)]
    coefficient_lower: Nonnegative
    coefficient_upper: Positive
    tolerance: Positive
    max_iterations: Count
    minimum_subgroup_cases: Count
    minimum_subgroup_controls: Count
    minimum_subgroup_events: Count

    @model_validator(mode="after")
    def ordered_bounds(self) -> AgeDensityAllocation:
        if self.coefficient_lower >= self.coefficient_upper:
            raise ValueError("Allocation coefficient bounds must be increasing")
        return self


class Prediction(Frozen):
    auc_defaults: AUCDefaults
    endpoint: Literal["incident_onset"]
    horizon_years: Positive
    noise_mean: float
    noise_sd: Positive
    occult_score_policy: Literal["method_specific"]
    incomplete_noise_mean: float
    incomplete_noise_sd: Positive
    non_event_signal: Annotated[float, Field(ge=0.0, le=0.0)]
    competing_death_signal: Annotated[float, Field(ge=0.0, le=0.0)]
    coefficient_lower: Nonnegative
    coefficient_upper: Positive
    fit_tolerance: Positive
    max_iterations: Count
    coefficient_width_tolerance: Positive
    cindex_score_tie_tolerance: Nonnegative
    bootstrap_samples: Count
    confidence_level: Annotated[float, Field(gt=0, lt=1)]
    age_density_allocation: AgeDensityAllocation


MAX_RISK_BANDS = 6


class Screening(Frozen):
    start_age: Nonnegative
    stop_age: Positive
    cutoff_mode: Literal["percentile", "hard"]
    percentiles: Annotated[
        tuple[Probability, ...], Field(min_length=1, max_length=MAX_RISK_BANDS - 1)
    ]
    hard_cutoffs: Annotated[
        tuple[float, ...], Field(min_length=1, max_length=MAX_RISK_BANDS - 1)
    ]
    intervals_years: Annotated[
        tuple[Positive, ...], Field(min_length=2, max_length=MAX_RISK_BANDS)
    ]
    conventional_interval_years: Positive
    fixed_baseline_predictions: Literal[True]
    freeze_calibration_thresholds: Literal[True]

    @model_validator(mode="after")
    def ordered_cutoffs(self) -> Screening:
        if any(not math.isfinite(x) for x in self.hard_cutoffs) or any(
            not a < b for a, b in itertools.pairwise(self.hard_cutoffs)
        ):
            raise ValueError("Hard cutoffs must be finite and strictly increase")
        if (
            not 0 < self.percentiles[0]
            or not self.percentiles[-1] < 1
            or any(not a < b for a, b in itertools.pairwise(self.percentiles))
        ):
            raise ValueError("Percentiles must strictly increase inside (0,1)")
        if len(self.active_cutoffs) != len(self.intervals_years) - 1:
            raise ValueError(
                "Each risk band needs one screening interval: "
                f"{len(self.active_cutoffs)} {self.cutoff_mode} cutoffs define "
                f"{len(self.active_cutoffs) + 1} bands but "
                f"{len(self.intervals_years)} intervals were given"
            )
        return self

    @property
    def active_cutoffs(self) -> tuple[float, ...]:
        return (
            self.percentiles if self.cutoff_mode == "percentile" else self.hard_cutoffs
        )

    @property
    def band_count(self) -> int:
        return len(self.intervals_years)

    @property
    def cutoff_specification(self) -> dict:
        """Only the selected policy parameters affect scientific dependencies."""
        return {
            "mode": self.cutoff_mode,
            "values": list(self.active_cutoffs),
        }


class ScreeningPolicy(Frozen):
    """A named, reusable schedule; score construction belongs to the model."""

    id: Identifier
    label: Annotated[str, Field(min_length=1)]
    screening: Screening


class StrategySpec(Frozen):
    """An explicit model–policy pairing. No model means conventional screening."""

    id: Identifier
    label: Annotated[str, Field(min_length=1)]
    model_id: Identifier | None = None
    policy_id: Identifier


class Economics(Frozen):
    currency: Literal["USD"]
    price_year: Literal[2018]
    perspective: Literal["federal_payer_proxy"]
    cost_discount_rate: Nonnegative
    health_discount_rate: Nonnegative
    screening_cost: Nonnegative
    prediction_cost: Nonnegative
    false_imaging_cost: Nonnegative
    age_bands: tuple[float, ...]
    true_workup_costs: tuple[Nonnegative, ...]
    false_biopsy_costs: tuple[Nonnegative, ...]
    treatment_costs: tuple[Nonnegative, ...]
    terminal_costs: tuple[Nonnegative, ...]
    annual_followup_costs: tuple[Nonnegative, ...]
    utility_ages: tuple[float, ...]
    utility_values: tuple[Probability, ...]
    utility_interpolation: Literal["step"]
    stage_utility_decrements: tuple[Nonnegative, ...]
    stage_decrement_durations: tuple[float, ...]
    screening_harm_decrement: Nonnegative
    screening_harm_years: Nonnegative
    diagnostic_harm_decrement: Nonnegative
    diagnostic_harm_years: Nonnegative
    utility_min: float
    utility_max: float
    willingness_to_pay: tuple[Nonnegative, ...]
    confidence_level: Annotated[float, Field(gt=0, lt=1)]


class Execution(Frozen):
    seed: Annotated[int, Field(ge=0)]
    workers: Count
    chunk_size: Count
    cache_root: str
    output_root: str
    use_cache: bool
    progress: bool
    artifacts: Literal["standard", "detailed"] = "standard"


class PSA(Frozen):
    draws: Count
    ceac_points: Annotated[int, Field(ge=2)]
    screening_multiplier_sd: Nonnegative
    prediction_multiplier_sd: Nonnegative


class CombinedSensitivity(Frozen):
    # Low/high settings for the named stress scenarios, relative to this experiment.
    growth_factors: tuple[float, float]
    treatment_factors: tuple[float, float]
    procedure_loss_factors: tuple[float, float]
    cancer_loss_factors: tuple[float, float]
    accuracy_changes: tuple[float, float]


class Sensitivity(Frozen):
    areas: tuple[Literal["disease", "treatment", "quality_of_life", "accuracy"], ...]
    disease_tests: tuple[
        Literal["growth_mean", "growth_variance", "lmp_fraction", "lmp_duration"], ...
    ]
    treatment_tests: tuple[
        Literal["chemotherapy", "hormonal", "trastuzumab", "distant_her2", "all"], ...
    ]
    quality_of_life_tests: tuple[
        Literal["screening", "diagnostic", "cancer_treatment", "no_screening_workup"],
        ...,
    ]
    accuracy_tests: tuple[Literal["individual", "all_selected"], ...]
    disease_factors: tuple[float, ...]
    lmp_duration_factors: tuple[float, ...]
    treatment_factors: tuple[float, ...]
    procedure_loss_factors: tuple[float, ...]
    cancer_loss_factors: tuple[float, ...]
    accuracy_changes: tuple[float, ...]
    targets: tuple[float, ...]  # Optional absolute scalar grid instead of changes.
    models: Literal["all_nonreference"] | tuple[Identifier, ...]
    combined_scenarios: tuple[
        Literal[
            "faster_weaker_higher_weaker",
            "faster_weaker_lower_stronger",
            "slower_stronger_higher_weaker",
            "slower_stronger_lower_stronger",
        ],
        ...,
    ]
    combined: CombinedSensitivity

    @model_validator(mode="after")
    def unique_selections(self) -> Sensitivity:
        for name in (
            "areas",
            "disease_tests",
            "treatment_tests",
            "quality_of_life_tests",
            "accuracy_tests",
            "combined_scenarios",
        ):
            values = getattr(self, name)
            if len(set(values)) != len(values):
                raise ValueError(f"Duplicate sensitivity selection: {name}")
        return self


class Presentation(Frozen):
    score_distribution_bins: Annotated[int, Field(ge=2)]
    title: str
    render: bool
    figure_dpi: Count


class Settings(Frozen):
    study_name: Identifier
    method: StudyMethod
    strategies: tuple[Identifier, ...]
    policies: tuple[ScreeningPolicy, ...] = ()
    strategy_specs: tuple[StrategySpec, ...] = ()
    reference: str
    analyses: tuple[Literal["valuation_psa", "sensitivity"], ...]
    inputs: Inputs
    survival_preparation: SurvivalPreparation
    clinical_calibration: ClinicalCalibration
    detection_calibration: DetectionCalibration
    population: Population
    disease: Disease
    density: Density
    detection: Detection
    treatment: Treatment
    models: Models
    prediction: Prediction
    screening: Screening
    economics: Economics
    execution: Execution
    psa: PSA
    sensitivity: Sensitivity
    presentation: Presentation

    def model_definition(self, model_id: str) -> ModelDefinition:
        return self.models[model_id].definition

    def strategy_model(self, strategy: str) -> str | None:
        if self.strategy_specs:
            for spec in self.strategy_specs:
                if spec.id == strategy:
                    return spec.model_id
            raise ValueError(f"Unknown strategy: {strategy}")
        return None if strategy == "conventional" else strategy

    def strategy_policy(self, strategy: str) -> Screening:
        if not self.strategy_specs:
            return self.screening
        spec = next(s for s in self.strategy_specs if s.id == strategy)
        return next(p.screening for p in self.policies if p.id == spec.policy_id)

    def strategy_label(self, strategy: str) -> str:
        if self.strategy_specs:
            return next(s.label for s in self.strategy_specs if s.id == strategy)
        model = self.strategy_model(strategy)
        return self.model_definition(model).label if model else "Conventional screening"

    def sensitivity_models(self) -> tuple[str, ...]:
        if self.sensitivity.models == "all_nonreference":
            return tuple(
                k
                for k in self.models
                if k != self.strategy_model(self.reference)
                and self.model_definition(k).generator != "empirical_scores"
            )
        return self.sensitivity.models

    @model_validator(mode="before")
    @classmethod
    def resolve_analyses(cls, value: Any) -> Any:
        if isinstance(value, dict) and value.get("analyses") == "all":
            value = {**value, "analyses": ["valuation_psa", "sensitivity"]}
        return value

    @model_validator(mode="after")
    def check_consistency(self) -> Settings:
        if self.strategy_specs:
            ids = [s.id for s in self.strategy_specs]
            policies = [p.id for p in self.policies]
            if len(set(ids)) != len(ids) or set(ids) != set(self.strategies):
                raise ValueError(
                    "Strategy definitions must exactly match selected strategy IDs"
                )
            if len(set(policies)) != len(policies):
                raise ValueError("Policy IDs must be unique")
            if any(s.policy_id not in policies for s in self.strategy_specs):
                raise ValueError("Every strategy must reference a declared policy")
        elif self.policies:
            raise ValueError("Named policies require explicit strategy definitions")
        for policy in self.policies:
            s, p = policy.screening, self.population
            if not p.entry_age <= s.start_age <= s.stop_age < p.maximum_age:
                raise ValueError(
                    f"{policy.id}: screening bounds must be within follow-up"
                )
            if self.density.enabled and not 50 <= s.start_age <= s.stop_age <= 74:
                raise ValueError(
                    f"{policy.id}: density-specific screening requires ages 50–74"
                )
            if any(
                abs(x / self.disease.cycle_years - round(x / self.disease.cycle_years))
                > 1e-9
                for x in (
                    s.start_age,
                    s.stop_age,
                    *s.intervals_years,
                    s.conventional_interval_years,
                )
            ):
                raise ValueError(
                    f"{policy.id}: screening schedules must be on the six-month grid"
                )
        for _, model in self.models.root:
            conditioned = (
                isinstance(model.definition, EmpiricalDefinition)
                and model.definition.sampling == "age_density"
            )
            if model.covariate_effects or conditioned:
                if not self.density.enabled or self.population.entry_age < 40:
                    raise ValueError(
                        "Covariate scoring requires density at entry (age >=40)"
                    )
                if model.residual_draw_group is None:
                    raise ValueError("Covariate scoring requires a residual draw group")
                if self.prediction.age_density_allocation.enabled:
                    raise ValueError(
                        "Choose model covariate scoring or global allocation, not both"
                    )
            if model.covariate_effects and model.definition.generator not in {
                "roc_curve",
                "gaussian_auc",
                "parametric_auc",
                "empirical_scores",
            }:
                raise ValueError(
                    "Outcome-specific coefficients require ROC, AUC or pooled empirical scores"
                )
            if model.covariate_effects and conditioned:
                raise ValueError(
                    "Choose conditional empirical sampling or pooled score reordering, not both"
                )
        dc = self.detection_calibration
        if self.prediction.age_density_allocation.enabled and (
            not self.density.enabled or self.population.entry_age < 40
        ):
            raise ValueError(
                "Age/density allocation requires density available at entry (age >=40)"
            )
        if self.density.enabled:
            if self.population.preparation_age >= 40:
                raise ValueError(
                    "Density histories require natural-history preparation before age 40"
                )
            if self.detection.mechanism != "cisnet_2018_digital":
                raise ValueError(
                    "Density-specific performance requires digital mammography"
                )
            if not 50 <= self.screening.start_age <= self.screening.stop_age <= 74:
                raise ValueError(
                    "Density-specific screening is supported from ages 50 through 74"
                )
            if (
                not dc.preparation_age < 40
                or dc.screening_start_age != 50
                or dc.screening_stop_age != 74
                or dc.maximum_age <= 75
            ):
                raise ValueError(
                    "Density detection reference requires preparation before 40, screening 50-74 and follow-up beyond 75"
                )
        elif (
            not dc.preparation_age
            < dc.screening_start_age
            < 40
            < 65
            < dc.screening_stop_age
            < dc.maximum_age
        ):
            raise ValueError("Detection reference must cover all published age groups")
        if any(
            x * 2 != round(x * 2)
            for x in (
                dc.preparation_age,
                dc.maximum_age,
                dc.screening_start_age,
                dc.screening_stop_age,
            )
        ):
            raise ValueError("Detection reference ages must be on the six-month grid")
        p, d, s, e, t = (
            self.population,
            self.disease,
            self.screening,
            self.economics,
            self.treatment,
        )
        if not p.preparation_age < p.entry_age < p.maximum_age:
            raise ValueError("Require preparation_age < entry_age < maximum_age")
        if not p.entry_age <= s.start_age <= s.stop_age < p.maximum_age:
            raise ValueError("Screening bounds must be within clinical follow-up")
        for value in (
            p.preparation_age,
            p.entry_age,
            p.maximum_age,
            s.start_age,
            s.stop_age,
            *s.intervals_years,
            s.conventional_interval_years,
            self.prediction.horizon_years,
            self.clinical_calibration.reference_years,
            self.disease.lmp_dwell_years,
        ):
            if abs(value / d.cycle_years - round(value / d.cycle_years)) > 1e-9:
                raise ValueError(
                    "Ages, horizons and screening schedules must be on the six-month grid"
                )
        if (
            len(e.utility_ages) < 2
            or any(
                a >= b for a, b in zip(e.utility_ages, e.utility_ages[1:], strict=False)
            )
            or len(e.utility_ages) != len(e.utility_values)
        ):
            raise ValueError(
                "Utility interpolation knots must strictly increase and match values"
            )
        if (
            len(e.true_workup_costs) != len(e.age_bands) + 1
            or len(e.false_biopsy_costs) != len(e.age_bands) + 1
        ):
            raise ValueError("Workup tariffs must match age bands")
        if any(a >= b for a, b in zip(e.age_bands, e.age_bands[1:], strict=False)):
            raise ValueError("Age bands must strictly increase")
        if t.stages != ("in_situ", "localized", "regional", "distant"):
            raise ValueError("Stages must be in the documented order")
        for vector in (
            e.treatment_costs,
            e.terminal_costs,
            e.annual_followup_costs,
            e.stage_utility_decrements,
            e.stage_decrement_durations,
        ):
            if len(vector) != 4:
                raise ValueError("Stage parameters must have four entries")
        if any(v < 0 and v != -1 for v in e.stage_decrement_durations):
            raise ValueError(
                "Treatment harm duration is nonnegative or -1 (until death)"
            )
        if not e.utility_min < e.utility_max or any(
            v < e.utility_min or v > e.utility_max for v in e.utility_values
        ):
            raise ValueError("Invalid utility bounds")
        if d.aggressive_probability + d.highly_aggressive_probability > 1:
            raise ValueError("Aggressiveness probabilities exceed one")
        if not d.initial_diameter_cm < d.lmp_maximum_cm < d.maximum_diameter_cm:
            raise ValueError("Invalid tumor size bounds")
        if d.aggressive_nodes >= d.distant_nodes:
            raise ValueError("Regional nodes must be below distant threshold")
        if self.prediction.coefficient_lower >= self.prediction.coefficient_upper:
            raise ValueError("Invalid coefficient bracket")
        if (
            not self.strategies
            or len(set(self.strategies)) != len(self.strategies)
            or self.reference not in self.strategies
        ):
            raise ValueError("Require unique strategies and a selected reference")
        if len(set(self.analyses)) != len(self.analyses):
            raise ValueError("Duplicate analyses")
        if {self.strategy_model(s) for s in self.strategies} - {None} != set(
            self.models
        ):
            raise ValueError("Selected strategies must match the supplied model cards")
        identities = [self.models[k].noise_identity for k in self.models]
        if len(set(identities)) != len(identities):
            raise ValueError("Selected models require independent noise identities")
        if not e.willingness_to_pay:
            raise ValueError("WTP grid must be nonempty")
        varied = self.sensitivity_models()
        if len(set(varied)) != len(varied) or any(
            k not in self.models or k == self.strategy_model(self.reference)
            for k in varied
        ):
            raise ValueError(
                "Sensitivity models must be selected nonreference risk models"
            )
        for model_id in self.models:
            definition = self.model_definition(model_id)
            method = {
                "empirical_scores": "empirical",
                "roc_curve": "roc",
                "gaussian_auc": "auc",
                "parametric_auc": "auc",
                "gaussian_cindex": "cindex",
            }[definition.generator]
            if self.method not in ("mixed", method):
                raise ValueError(
                    "Every model must use the experiment's selected method"
                )
            if not (
                definition.prediction_horizon_years
                == definition.evaluation_horizon_years
                == self.prediction.horizon_years
            ):
                raise ValueError(
                    f"{model_id}: prediction/evaluation horizons must equal prediction.horizon_years"
                )
            issues = definition.transport_issues(self.prediction.endpoint)
            if issues and not definition.acknowledge_transport:
                raise ValueError(
                    f"{model_id}: unacknowledged transport mismatch: {'; '.join(issues)}"
                )
            if (
                isinstance(definition, ScalarSpecification)
                and self.models[model_id].origin == "published"
                and (
                    definition.source.reported_value is None
                    or definition.source.citation == "unknown"
                )
            ):
                raise ValueError(
                    f"{model_id}: published scalar evidence requires a citation and reported value"
                )
        if not self.study_name or any(
            c not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for c in self.study_name
        ):
            raise ValueError("Study name must be a safe lowercase identifier")
        return self


def _auc_default_overrides(patch: dict[str, Any]) -> dict[str, Any]:
    prediction = patch.get("prediction", {})
    if not isinstance(prediction, dict):
        raise ValueError("Expected table at prediction")
    values = prediction.get("auc_defaults", {})
    if not isinstance(values, dict):
        raise ValueError("Expected table at prediction.auc_defaults")
    return values


def merge_checked(
    base: dict[str, Any],
    patch: dict[str, Any],
    prefix: str = "",
    *,
    auc_defaults: AUCDefaults | None = None,
) -> dict[str, Any]:
    """Only existing paths can be overridden; dictionaries cannot replace leaves."""
    result = copy.deepcopy(base)
    if (
        auc_defaults is None
        and not prefix
        and "prediction" in base
        and "auc_defaults" in base["prediction"]
    ):
        auc_defaults = AUCDefaults.model_validate(
            {**base["prediction"]["auc_defaults"], **_auc_default_overrides(patch)}
        )
    for key, value in patch.items():
        if key not in base:
            raise ValueError(f"Unknown configuration path: {prefix}{key}")
        if (
            auc_defaults is not None
            and key in {"roc_family", "occult_scores"}
            and prefix.startswith("models.")
            and prefix.endswith(".definition.")
            and isinstance(value, dict)
            and value.get("kind", base[key]["kind"]) != base[key]["kind"]
        ):
            result[key] = auc_defaults.block(key, value)
            if key == "roc_family":
                kind = result[key]["kind"]
                generator = auc_generator(kind)
                if patch.get("generator", generator) != generator:
                    raise ValueError("AUC generator must match the selected ROC family")
                result["generator"] = generator
                if "construction" not in patch:
                    result["construction"] = "analytic"
            continue
        if (
            key == "score_scale"
            and prefix.startswith("models.")
            and prefix.endswith(".definition.")
            and isinstance(value, dict)
            and value.get("kind", base[key]["kind"]) != base[key]["kind"]
        ):
            # A different union member is a complete, validated replacement.
            result[key] = TypeAdapter(ScoreScale).validate_python(value).model_dump()
            continue
        if isinstance(base[key], dict):
            if not isinstance(value, dict):
                raise ValueError(f"Expected table at {prefix}{key}")
            result[key] = merge_checked(
                base[key], value, f"{prefix}{key}.", auc_defaults=auc_defaults
            )
        else:
            if isinstance(value, dict):
                raise ValueError(f"Expected value at {prefix}{key}")
            result[key] = value
    return result


def expand_overrides(overrides: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for path, value in overrides.items():
        parts = path.split(".")
        node = result
        for part in parts[:-1]:
            if part in node and not isinstance(node[part], dict):
                raise ValueError(f"Conflicting override: {path}")
            node = node.setdefault(part, {})
        if parts[-1] in node:
            raise ValueError(f"Conflicting override: {path}")
        node[parts[-1]] = value
    return result


def _card_covariates(
    card: ModelCard, directory: Path, method: Method
) -> CovariateEffects | None:
    if not card.covariate_effects_path or (
        method == "empirical"
        and card.empirical is not None
        and card.empirical.sampling == "age_density"
    ):
        return None
    from riskonomix.covariates import load_coefficients

    if not card.covariate_source_model:
        raise ValueError("Coefficient files require a source model name")
    return load_coefficients(
        directory / card.covariate_effects_path, card.covariate_source_model
    )


def load_settings(
    path: str | Path,
    overrides: dict[str, Any] | None = None,
    *,
    document: ExperimentFile | None = None,
    defaults: dict[str, Any] | None = None,
) -> tuple[Settings, dict[str, Any]]:
    path = Path(path).resolve()
    experiment_text = path.read_text()
    experiment = (
        document
        if document is not None
        else ExperimentFile.model_validate(tomllib.loads(experiment_text))
    )
    defaults_path = (path.parent / experiment.defaults).resolve()
    defaults_text = defaults_path.read_text()
    baseline = (
        tomllib.loads(defaults_text) if defaults is None else copy.deepcopy(defaults)
    )
    reserved = {"study_name", "method", "models", "strategies", "reference"}
    if reserved & baseline.keys():
        raise ValueError(
            "Shared defaults cannot declare experiment identity or model selection"
        )
    models, cards, order = {}, {}, []
    selections = experiment.conditions or tuple(
        Condition(id="unresolved", card=relative, method=experiment.method)
        for relative in experiment.model_cards
        if experiment.method is not None
    )
    default_values = baseline["prediction"]["auc_defaults"]
    run_overrides = expand_overrides(overrides or {})
    experiment_defaults = _auc_default_overrides(experiment.overrides)
    run_defaults = _auc_default_overrides(run_overrides)
    if run_defaults:
        # Check the original experiment even when a run changes card-selection defaults.
        load_settings(path, document=document, defaults=defaults)
    auc_defaults = AUCDefaults.model_validate(
        {**default_values, **experiment_defaults, **run_defaults}
    )
    for selection in selections:
        card_path = (path.parent / selection.card).resolve()
        content = card_path.read_text()
        card = ModelCard.model_validate(
            tomllib.loads(content), context={"auc_defaults": auc_defaults}
        )
        model_id = selection.id if experiment.conditions else card.id
        if model_id in models:
            raise ValueError(f"Duplicate model ID: {model_id}")
        definition = card.select(selection.method, card_path.parent)
        if selection.label is not None:
            definition = type(definition).model_validate(
                {**definition.model_dump(), "label": selection.label}
            )
        models[model_id] = ModelSpec(
            noise_identity=f"{card.noise_identity}:{model_id}"
            if experiment.conditions
            else card.noise_identity,
            draw_group=selection.draw_group,
            residual_draw_group=selection.residual_draw_group,
            covariate_effects=_card_covariates(
                card, card_path.parent, selection.method
            ),
            prediction_cost=selection.prediction_cost,
            origin=card.origin,
            definition=definition,
        ).model_dump(mode="json")
        cards[model_id] = {"path": str(card_path), "content": content}
        if card.score_scale_path and selection.method != "empirical":
            scale_path = (card_path.parent / card.score_scale_path).resolve()
            cards[model_id]["score_scale"] = {
                "path": str(scale_path),
                "content": scale_path.read_text(),
            }
        if card.source_metadata_path:
            metadata_path = (card_path.parent / card.source_metadata_path).resolve()
            metadata_text = metadata_path.read_text()
            json.loads(metadata_text)
            cards[model_id]["source_metadata"] = {
                "path": str(metadata_path),
                "content": metadata_text,
            }
        for field, relative in (
            ("covariate_parameters", card.covariate_effects_path),
            ("covariate_diagnostics", card.covariate_diagnostics_path),
        ):
            if relative:
                extra = (card_path.parent / relative).resolve()
                cards[model_id][field] = {
                    "path": str(extra),
                    "content": extra.read_text(),
                }
        order.append(model_id)
    composed = {
        **baseline,
        "study_name": experiment.id,
        "method": "mixed" if experiment.conditions else experiment.method,
        "strategies": [s.id for s in experiment.strategy_specs]
        if experiment.strategy_specs
        else [*order, *experiment.comparators],
        "policies": [p.model_dump(mode="json") for p in experiment.policies],
        "strategy_specs": [
            s.model_dump(mode="json") for s in experiment.strategy_specs
        ],
        "reference": experiment.reference,
        "models": models,
        "presentation": {**baseline["presentation"], "title": experiment.title},
    }
    if (reserved - {"models"}) & experiment.overrides.keys():
        raise ValueError(
            "Experiment identity and model selection belong in experiment fields, not overrides"
        )
    # Check experiment defaults before applying per-run overrides.
    composed = merge_checked(composed, experiment.overrides, auc_defaults=auc_defaults)
    Settings.model_validate(composed)
    resolved = merge_checked(composed, run_overrides, auc_defaults=auc_defaults)
    # Paths supplied by checked overrides still belong to their model card.
    for model_id, item in resolved["models"].items():
        if item["definition"]["generator"] == "roc_curve":
            item["definition"]["curve_path"] = str(
                (
                    Path(cards[model_id]["path"]).parent
                    / item["definition"]["curve_path"]
                ).resolve()
            )
        elif item["definition"]["generator"] == "empirical_scores":
            item["definition"]["scores_path"] = str(
                (
                    Path(cards[model_id]["path"]).parent
                    / item["definition"]["scores_path"]
                ).resolve()
            )
    settings = Settings.model_validate(resolved)
    return settings, {
        "baseline": baseline,
        "experiment_overrides": experiment.overrides,
        "run_overrides": overrides or {},
        "sources": {
            "experiment": {"path": str(path), "content": experiment_text},
            "defaults": {"path": str(defaults_path), "content": defaults_text},
            "models": cards,
        },
    }


def canonical(value: Any) -> str:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
