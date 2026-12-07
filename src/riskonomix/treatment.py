"""Independent clinical cure preparation using an unscreened reference population.

Reference tumor biology is sampled; onset ages, clinical detection and survival
are integrated with probability weights. These are calibration references, not
retained study women. This numerical implementation is a documented adaptation
of the historical Model W ten-year, all-cause-survival mixture procedure.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from riskonomix import _progress as progress
from riskonomix.clinical import (
    birth_cohort,
    calendar_year,
    make_episode,
    onset_probability,
)
from riskonomix.config import Settings
from riskonomix.density import DENSITIES, DENSITY_AGES
from riskonomix.inputs import (
    AGE_GROUPS,
    SIZE_GROUPS,
    SUBTYPES,
    InputData,
    age_group,
    size_group,
    survival,
)


def regimen_for(
    stage: str, subtype: str, age: float, settings: Settings
) -> tuple[str, float]:
    """Full adherence, age-invariant component effects; names record assignment."""
    treatment = settings.treatment
    er, her2 = subtype.startswith("ER+"), subtype.endswith("HER2+")
    hormone = "tamoxifen" if age < 50 else "aromatase_inhibitor"
    if stage == "distant":
        return (
            ("trastuzumab", treatment.distant_her2_effect)
            if her2
            else ("baseline_distant", 1.0)
        )
    if stage == "in_situ":
        return (
            (f"baseline_local+{hormone}", treatment.hormonal_effect)
            if er
            else ("baseline_local", 1.0)
        )
    if stage not in ("localized", "regional") or subtype not in SUBTYPES:
        raise ValueError("Unknown treatment stage or subtype")
    names, effect = ["baseline_local", "chemotherapy"], treatment.chemotherapy_effect
    if er:
        names.append(hormone)
        effect *= treatment.hormonal_effect
    if her2:
        names.append("trastuzumab")
        effect *= treatment.trastuzumab_effect
    return "+".join(names), effect


def treatment_survival(
    survival_probability: float, effect: float, years: float
) -> float:
    """Historical annual mortality-odds conversion, not a hazard-ratio transform."""
    if not 0 <= survival_probability <= 1 or not 0 <= effect <= 1 or years <= 0:
        raise ValueError("Invalid survival, effect or horizon")
    annual_survival = survival_probability ** (1 / years)
    denominator = annual_survival + effect * (1 - annual_survival)
    if denominator == 0:
        raise ValueError("Undefined mortality-odds conversion")
    return (annual_survival / denominator) ** years


def solve_mixture(
    cured: float, uncured: float, target: float, minimum: float
) -> tuple[float | None, str, float | None]:
    if not all(math.isfinite(x) and 0 <= x <= 1 for x in (cured, uncured, target)):
        return None, "invalid_survival", None
    if cured - uncured <= minimum:
        return None, "unidentified_mixture", None
    raw = (target - uncured) / (cured - uncured)
    fitted = min(1.0, max(0.0, raw))
    status = (
        "lower_boundary" if raw < 0 else "upper_boundary" if raw > 1 else "interior"
    )
    residual = fitted * cured + (1 - fitted) * uncured - target
    return fitted, status, residual


@dataclass(frozen=True)
class CureCell:
    stage: str
    age_group: str
    size_group: str
    subtype: str
    reference_tumors: int
    contributing_tumors: int
    effective_tumors: float
    diagnosis_weight: float
    fully_cured_survival: float | None
    uncured_survival: float | None
    baseline_target: float | None
    treated_target: float | None
    effect: float
    baseline_cure: float | None
    cure: float | None
    baseline_status: str
    status: str
    baseline_residual: float | None
    residual: float | None
    success: bool
    reason: str | None
    terminal_diagnosis_weight: float
    raw_cure: float | None
    baseline_raw_cure: float | None
    achieved_survival: float | None
    baseline_achieved_survival: float | None
    residual_pp: float | None
    calculation_defined: bool
    boundary_solution: bool
    target_matched: bool
    baseline_target_matched: bool
    previous_status: str
    previous_residual: float | None


@dataclass(frozen=True)
class CureModel:
    cells: tuple[CureCell, ...]

    def probability(self, stage: str, age: float, size: float, subtype: str) -> float:
        key = (
            stage,
            AGE_GROUPS[age_group(age)],
            SIZE_GROUPS[0 if stage == "in_situ" else size_group(size)],
            subtype,
        )
        for cell in self.cells:
            if (cell.stage, cell.age_group, cell.size_group, cell.subtype) == key:
                if not cell.success or cell.cure is None:
                    raise ValueError(
                        f"Undefined clinical cure fit: {key}: {cell.reason}"
                    )
                return cell.cure
        raise ValueError(f"Missing clinical cure fit: {key}")

    def records(self) -> list[dict[str, Any]]:
        return [asdict(cell) for cell in self.cells]

    @classmethod
    def from_records(cls, records: list[dict[str, Any]]) -> CureModel:
        return cls(tuple(CureCell(**row) for row in records))

    @property
    def success(self) -> bool:
        return bool(self.cells) and all(cell.success for cell in self.cells)


def validate_coverage(settings: Settings, inputs: InputData) -> None:
    # Ten-year cure reference follow-up continues beyond administrative study censoring.
    last_age = (
        settings.population.maximum_age
        + settings.clinical_calibration.horizon_years
        - 0.5
    )
    for age in (settings.population.preparation_age, last_age):
        inputs.other_probability(age, birth_cohort(settings))


def fit_cures(settings: Settings, inputs: InputData) -> CureModel:
    """Integrate unscreened diagnoses over onset age for sampled tumor trajectories.

    Each independent tumor contributes a weighted vector, so effective sample
    sizes count independent biology draws, not duplicated age-grid entries.
    Terminal diagnoses are counted separately and are never treatment-eligible.
    They have zero survival/benefit in every clinical counterfactual. No screen targets,
    prediction scores, evaluation women or prediction randomness enter this fit.
    """
    validate_coverage(settings, inputs)
    c, p, d = settings.clinical_calibration, settings.population, settings.disease
    cycle, horizon = d.cycle_years, c.horizon_years
    # Onsets are activated at the ending boundary of their exposure interval.
    ages = np.arange(p.preparation_age + cycle, p.maximum_age, c.age_step_years)
    cohort = birth_cohort(settings)
    # Table q is constant at attained integer age, including both half-year intervals.
    grid = np.arange(p.preparation_age, p.maximum_age + horizon, cycle)
    annual_q = np.array([inputs.other_probability(float(age), cohort) for age in grid])
    background = np.concatenate(([1.0], np.cumprod(np.sqrt(1 - annual_q))))
    age_index = np.rint((ages - p.preparation_age) / cycle).astype(int)
    onset_weights = np.array(
        [
            sum(
                weight
                * onset_probability(
                    float(a - cycle),
                    calendar_year(float(a - cycle), settings),
                    settings,
                    inputs,
                    density,
                )
                for density, weight in (
                    zip(
                        DENSITIES,
                        inputs.density_prevalence[
                            int(np.searchsorted(DENSITY_AGES, a - cycle, side="right"))
                            - 1
                        ],
                        strict=True,
                    )
                    if settings.density.enabled and a - cycle >= 40
                    else ((None, 1.0),)
                )
            )
            for a in ages
        ]
    )
    # Incidence supplies the reference age mixture. Prior onset exclusion is an
    # explicit reference-population approximation; LMP has a separate nonlethal rule.
    onset_weights *= background[age_index]
    stages = settings.treatment.stages
    # Full rectangular storage simplifies deterministic reduction; in-situ uses size bin 0.
    shape = (4, 5, 3, 4)
    weight = np.zeros(shape)
    terminal_weight_sum, terminal_background_sum, terminal_target_sum = (
        np.zeros(shape) for _ in range(3)
    )
    cured_sum, uncured_sum, target_sum = (np.zeros(shape) for _ in range(3))
    square_sum, contributing = np.zeros(shape), np.zeros(shape, dtype=int)
    distant_curves = [
        [inputs.curve(s, "distant", a, 0) for a in (40, 60)] for s in SUBTYPES
    ]
    # All source distant curves have two distinct age profiles. This is verified
    # by the input loader, rather than inferred from the sheet's row ordering.
    steps = round(c.reference_years / cycle)
    for number in progress.track(
        range(c.reference_tumors),
        "Generate treatment-cure references",
        c.reference_tumors,
        "reference tumors",
    ):
        episode = make_episode(
            settings,
            ("clinical_calibration", number),
            0,
            0.0,
            c.reference_years + horizon,
            non_lmp=True,
        )
        undetected = np.ones(len(ages))
        individual = np.zeros(shape)
        distant = episode.distant_age
        distant_tumor = episode.tumor_at(distant) if distant is not None else None
        for step, tumor in enumerate(episode.trajectory[: steps + 1]):
            elapsed = step * cycle
            diagnosis_ages = ages + elapsed
            valid = (diagnosis_ages < p.maximum_age) & (
                undetected > c.probability_cutoff
            )
            if not valid.any():
                break
            year = np.array([calendar_year(float(a), settings) for a in diagnosis_ages])
            early = inputs.symptom_probability(tumor.diameter, 1990)
            late = inputs.symptom_probability(tumor.diameter, 2000)
            annual_detection = early + np.clip((year - 1990) / 10, 0, 1) * (
                late - early
            )
            detection = 1 - np.sqrt(1 - annual_detection)
            index = np.minimum(
                age_index + step, round((p.maximum_age - p.preparation_age) / cycle) - 1
            )
            # Weight survival to diagnosis and conditional ten-year background survival.
            bg_at_diagnosis = background[index]
            bg_at_onset = background[age_index]
            base_weight = (
                np.divide(
                    onset_weights * bg_at_diagnosis,
                    bg_at_onset,
                    out=np.zeros(len(ages)),
                    where=bg_at_onset > 0,
                )
                * undetected
                * valid
            )
            bg_survival = np.divide(
                background[index + round(horizon / cycle)],
                bg_at_diagnosis,
                out=np.zeros(len(ages)),
                where=bg_at_diagnosis > 0,
            )
            groups = np.searchsorted((40, 50, 60, 70), diagnosis_ages, side="right")
            stage_index, size_index = (
                stages.index(tumor.stage),
                size_group(tumor.diameter),
            )
            subtype_tumor = (
                distant_tumor if distant is not None and distant < elapsed else tumor
            )
            assert subtype_tumor is not None
            probs = inputs.subtype_probabilities(
                subtype_tumor.diameter, subtype_tumor.nodes, subtype_tumor.stage, False
            )
            for sub_index, subtype in enumerate(SUBTYPES):
                alive, prior_alive, future = (
                    np.ones(len(ages)),
                    np.ones(len(ages)),
                    np.ones(len(ages)),
                )
                if distant is not None:
                    distant_age_groups = (ages + distant >= 50).astype(int)
                    for age_flag, curve in enumerate(distant_curves[sub_index]):
                        mask = distant_age_groups == age_flag
                        alive[mask] = survival(curve, elapsed - distant)
                        prior_alive[mask] = survival(curve, elapsed - cycle - distant)
                        future[mask] = survival(curve, elapsed + horizon - distant)
                # Death is tested before symptomatic detection; forced terminal diagnoses
                # have no remaining cancer survival. Death at onset is impossible.
                clinical_weight = base_weight * probs[sub_index] * alive * detection
                terminal_weight = base_weight * probs[sub_index] * (prior_alive - alive)
                conditional = np.divide(
                    future, alive, out=np.zeros(len(ages)), where=alive > 0
                )
                conditional = np.clip(conditional, 0, 1)
                for group in range(5):
                    mask = groups == group
                    key = (stage_index, group, size_index, sub_index)
                    w = float(clinical_weight[mask].sum())
                    terminal_weight_sum[key] += float(terminal_weight[mask].sum())
                    terminal_bg = float(
                        (terminal_weight[mask] * bg_survival[mask]).sum()
                    )
                    terminal_background_sum[key] += terminal_bg
                    individual[key] += w
                    weight[key] += w
                    fully_cured = float(
                        (clinical_weight[mask] * bg_survival[mask]).sum()
                    )
                    uncured = float(
                        (
                            clinical_weight[mask]
                            * bg_survival[mask]
                            * conditional[mask]
                        ).sum()
                    )
                    cured_sum[key] += fully_cured
                    uncured_sum[key] += uncured
                    if tumor.stage == "in_situ":
                        baseline = settings.treatment.in_situ_baseline_cure
                        target_sum[key] += (
                            baseline * fully_cured + (1 - baseline) * uncured
                        )
                    else:
                        curve = inputs.curve(
                            subtype,
                            tumor.stage,
                            (30, 45, 55, 65, 75)[group],
                            tumor.diameter,
                        )
                        target_sum[key] += fully_cured * survival(curve, horizon)
                        terminal_target_sum[key] += terminal_bg * survival(
                            curve, horizon
                        )
            undetected *= 1 - detection
        square_sum += individual**2
        contributing += individual > 0
    cells = []
    for st, stage in enumerate(stages):
        for a, group in enumerate(AGE_GROUPS):
            for z in (0,) if stage == "in_situ" else range(3):
                for s, subtype in enumerate(SUBTYPES):
                    key = (st, a, z, s)
                    w = float(weight[key])
                    effect = regimen_for(
                        stage, subtype, (30, 45, 55, 65, 75)[a], settings
                    )[1]
                    cured = uncured = baseline_target = treated_target = None
                    baseline_fit = fit = baseline_residual = residual = None
                    baseline_status = status = "failed"
                    reason = "no_reference_diagnoses"
                    previous_status, previous_residual = "failed", None
                    if w > 0:
                        cured, uncured, baseline_target = (
                            float(array[key] / w)
                            for array in (cured_sum, uncured_sum, target_sum)
                        )
                        treated_target = treatment_survival(
                            baseline_target, effect, horizon
                        )
                        baseline_fit, baseline_status, baseline_residual = (
                            solve_mixture(
                                cured, uncured, baseline_target, c.minimum_denominator
                            )
                        )
                        fit, status, residual = solve_mixture(
                            cured, uncured, treated_target, c.minimum_denominator
                        )
                        reason = (
                            None
                            if fit is not None and baseline_fit is not None
                            else status
                        )
                        # Audit the former terminal-as-curable reference using identical
                        # biology and weights. This is evidence, never a runtime fallback.
                        old_weight = w + float(terminal_weight_sum[key])
                        old_cured = float(
                            (cured_sum[key] + terminal_background_sum[key]) / old_weight
                        )
                        old_uncured = float(uncured_sum[key] / old_weight)
                        old_target = float(
                            (target_sum[key] + terminal_target_sum[key]) / old_weight
                        )
                        _, previous_status, previous_residual = solve_mixture(
                            old_cured,
                            old_uncured,
                            treatment_survival(old_target, effect, horizon),
                            c.minimum_denominator,
                        )
                    cells.append(
                        CureCell(
                            stage,
                            group,
                            SIZE_GROUPS[z],
                            subtype,
                            c.reference_tumors,
                            int(contributing[key]),
                            w * w / float(square_sum[key])
                            if square_sum[key] > 0
                            else 0.0,
                            w,
                            cured,
                            uncured,
                            baseline_target,
                            treated_target,
                            effect,
                            baseline_fit,
                            fit,
                            baseline_status,
                            status,
                            baseline_residual,
                            residual,
                            reason is None,
                            reason,
                            float(terminal_weight_sum[key]),
                            (treated_target - uncured) / (cured - uncured)
                            if fit is not None
                            and treated_target is not None
                            and uncured is not None
                            and cured is not None
                            else None,
                            (baseline_target - uncured) / (cured - uncured)
                            if baseline_fit is not None
                            and baseline_target is not None
                            and uncured is not None
                            and cured is not None
                            else None,
                            treated_target + residual
                            if residual is not None and treated_target is not None
                            else None,
                            baseline_target + baseline_residual
                            if baseline_residual is not None
                            and baseline_target is not None
                            else None,
                            residual * 100 if residual is not None else None,
                            reason is None,
                            fit in (0.0, 1.0),
                            residual is not None and abs(residual) <= c.match_tolerance,
                            baseline_residual is not None
                            and abs(baseline_residual) <= c.match_tolerance,
                            previous_status,
                            previous_residual,
                        )
                    )
    return CureModel(tuple(cells))
