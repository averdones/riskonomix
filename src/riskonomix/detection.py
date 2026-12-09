"""Independent digital-screen calibration against exam-level BCSC outcomes.

Case-enriched potential histories use importance weights for first onset. Detection
is integrated rather than sampled, making the objective smooth while preserving
prior-screen selection, LMP renewal, fixed death clocks and within-boundary order.
No prediction or evaluation women enter either reference sample.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace
from typing import Any

import numpy as np
from scipy.optimize import least_squares
from scipy.special import expit

from riskonomix import _progress as progress
from riskonomix.clinical import (
    annual_to_cycle,
    assign_subtype,
    birth_cohort,
    calendar_year,
    cancer_death_age,
    make_episode,
    onset_probability,
)
from riskonomix.config import Settings
from riskonomix.density import DENSITIES, density_at, density_paths
from riskonomix.inputs import InputData, screen_interval
from riskonomix.randomness import rng_for, uniform
from riskonomix.survival_model import prepare_survival

KNOTS = (0.5, 0.75, 1.5, 2.0, 5.0, 8.0)
AGE_LABELS = ("25-39", "40-49", "50-64", "65+")
INTERVALS = ("first", "annual", "biennial", "triennial")


def target_spec(
    settings: Settings, inputs: InputData
) -> tuple[list[tuple[str, str, str, str]], np.ndarray]:
    groups = (
        [(age, density) for age in AGE_LABELS[2:] for density in DENSITIES]
        if settings.density.enabled
        else [(age, "all") for age in AGE_LABELS]
    )
    keys = [
        (age, density, interval, kind)
        for age, density in groups
        for interval in INTERVALS
        for kind in ("invasive", "in_situ")
    ]
    values = (
        inputs.density_performance
        if settings.density.enabled
        else inputs.performance[16:]
    )
    return keys, np.array(values)[:, :2].ravel()


@dataclass(frozen=True)
class DetectionModel:
    mechanism: str
    curves: tuple[tuple[float, ...], ...]
    density_specific: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "curves", tuple(tuple(r) for r in self.curves))
        if self.mechanism == "registry_2013_film":
            if self.curves or self.density_specific:
                raise ValueError("Historical film uses the source curves")
        elif (
            self.mechanism != "cisnet_2018_digital"
            or len(self.curves) != (32 if self.density_specific else 16)
            or any(
                len(r) != 6
                or not all(math.isfinite(v) and 0 <= v <= 1 for v in r)
                or r[-2:] != (0.99, 1.0)
                or any(b < a - 1e-10 for a, b in zip(r, r[1:], strict=False))
                for r in self.curves
            )
        ):
            raise ValueError("Invalid prepared digital detection curves")

    def probability(
        self,
        size: float,
        age: float,
        year: float,
        inputs: InputData,
        *,
        density: str | None = None,
        gap: float | None = None,
        first_gap: float = 4.0,
    ) -> float:
        if self.mechanism == "registry_2013_film":
            return inputs.screen_probability(size, age, year)
        if self.density_specific and (age < 50 or density not in DENSITIES):
            raise ValueError(
                "Density-specific detection requires age 50+ and a density category"
            )
        if size <= 0.2:
            return 0.0
        band = int(np.searchsorted((40, 50, 65), age, side="right"))
        if self.density_specific:
            assert density is not None
            band = int(age >= 65) * 4 + DENSITIES.index(density)
        return float(
            np.interp(
                size, KNOTS, self.curves[band * 4 + screen_interval(gap, first_gap)]
            )
        )

    def records(self) -> list[dict[str, Any]]:
        if self.mechanism == "registry_2013_film":
            return []
        groups = (
            [(age, density) for age in AGE_LABELS[2:] for density in DENSITIES]
            if self.density_specific
            else [(age, "all") for age in AGE_LABELS]
        )
        return [
            dict(
                age_group=age,
                density=density,
                interval=interval,
                diameter_cm=size,
                probability=value,
            )
            for group, (age, density) in enumerate(groups)
            for index, interval in enumerate(INTERVALS)
            for size, value in zip(
                (0.2, *KNOTS), (0.0, *self.curves[group * 4 + index]), strict=True
            )
        ]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Reference:
    ages: np.ndarray
    sizes: np.ndarray
    in_situ: np.ndarray
    diagnosis: np.ndarray
    alive: np.ndarray
    weights: np.ndarray
    episodes: int
    lmp_episodes: int
    role: str
    densities: np.ndarray | None = None


def reference_histories(
    settings: Settings, inputs: InputData, role: str, count: int
) -> Reference:
    c, d = settings.detection_calibration, settings.disease
    population = settings.population.model_copy(
        update={"preparation_age": c.preparation_age, "maximum_age": c.maximum_age}
    )
    ref_settings = settings.model_copy(update={"population": population})
    ages = np.arange(c.preparation_age, c.maximum_age + d.cycle_years, d.cycle_years)
    cycle = d.cycle_years
    q = np.array(
        [
            annual_to_cycle(inputs.other_probability(float(a), birth_cohort(settings)))
            for a in ages[:-1]
        ]
    )
    paths = density_paths(inputs) if settings.density.enabled else (((), 1.0),)
    onset_by_path = np.array(
        [
            [
                onset_probability(
                    float(a),
                    calendar_year(float(a), ref_settings),
                    ref_settings,
                    inputs,
                    density_at(path, float(a)),
                )
                for a in ages[:-1]
            ]
            for path, _ in paths
        ]
    )
    # Uniform first-onset proposals, weighted by their actual first-onset mass and
    # survival through that ending boundary. Women with no onset contribute no cancers.
    mass_by_path = (
        onset_by_path
        * np.column_stack(
            (np.ones(len(paths)), np.cumprod(1 - onset_by_path, axis=1)[:, :-1])
        )
        * np.cumprod(1 - q)
    )
    proposals = np.arange(1, len(ages) - 1)
    sizes = np.zeros((len(ages), count))
    in_situ = np.zeros_like(sizes, dtype=bool)
    diagnosis = np.zeros_like(sizes)
    alive = np.ones_like(sizes, dtype=bool)
    weights = np.zeros(count)
    densities = np.full((len(ages), count), -1, dtype=np.int8)
    episode_count = lmp_count = 0
    for n in progress.track(
        range(count),
        f"Generate mammography {role} references",
        count,
        "histories",
    ):
        key = ("detection", role, n)
        path_index = n % len(paths)
        path, path_weight = paths[path_index]
        onset = onset_by_path[path_index]
        if settings.density.enabled:
            allocation = count // len(paths) + int(path_index < count % len(paths))
            # Stratified uniform first-onset proposals within each path. Every
            # onset age has positive proposal probability even in small fixtures.
            u = (
                n // len(paths) + uniform(settings.execution.seed, *key, "first_onset")
            ) / allocation
            first = int(proposals[min(int(u * len(proposals)), len(proposals) - 1)])
            weights[n] = (
                path_weight
                * mass_by_path[path_index, first - 1]
                * len(proposals)
                * count
                / allocation
            )
            densities[:, n] = [
                DENSITIES.index(value)
                if (value := density_at(path, float(a))) is not None
                else -1
                for a in ages
            ]
        else:
            first = int(proposals[n % len(proposals)])
            allocation = count // len(proposals) + int(
                n % len(proposals) < count % len(proposals)
            )
            weights[n] = mass_by_path[0, first - 1] * count / allocation
        random = rng_for(settings.execution.seed, *key, "reference")
        mortality_draws, onset_draws = (
            random.random(len(ages)),
            random.random(len(ages)),
        )
        death = next(
            (k + 1 for k in range(first, len(q)) if mortality_draws[k] < q[k]),
            len(ages) - 1,
        )
        alive[death:, n] = False
        episodes = [
            make_episode(ref_settings, key, 0, float(ages[first]), c.maximum_age)
        ]
        for k in range(first, death - 1):
            last = episodes[-1]
            if (
                last.regression_age is not None
                and ages[k] >= last.regression_age
                and onset_draws[k] < onset[k]
            ):
                episodes.append(
                    make_episode(
                        ref_settings,
                        key,
                        len(episodes),
                        float(ages[k + 1]),
                        c.maximum_age,
                    )
                )
        for episode in episodes:
            episode_count += 1
            lmp_count += int(episode.lmp)
            cancer_death = None
            if episode.distant_age is not None:
                distant = episode.tumor_at(episode.distant_age)
                assert distant is not None
                cancer_death = cancer_death_age(
                    episode,
                    assign_subtype(episode, distant, False, inputs),
                    prepare_survival(settings, inputs),
                    cycle,
                )
            for tumor in episode.trajectory:
                k = round((tumor.age - c.preparation_age) / cycle)
                if k >= death or tumor.resolved:
                    break
                sizes[k, n] = tumor.diameter
                in_situ[k, n] = tumor.stage == "in_situ"
                diagnosis[k, n] = (
                    1.0
                    if cancer_death is not None and tumor.age >= cancer_death
                    else annual_to_cycle(
                        inputs.symptom_probability(
                            tumor.diameter, calendar_year(tumor.age, ref_settings)
                        )
                    )
                )
    for array in (ages, sizes, in_situ, diagnosis, alive, weights, densities):
        array.setflags(write=False)
    return Reference(
        ages,
        sizes,
        in_situ,
        diagnosis,
        alive,
        weights,
        episode_count,
        lmp_count,
        role,
        densities,
    )


def window_diagnoses(ref: Reference) -> np.ndarray:
    """No intervening screen: diagnosis at index or +6 months, before the +12-month boundary.

    First-screen scenarios need this window; repeated exams instead update the
    owning exam before same-boundary clinical detection, avoiding double counts.
    The final array axis separates invasive and in-situ diagnosis, not index size.
    """
    out = np.zeros((*ref.sizes.shape, 2))
    for t in range(len(ref.ages)):
        survivor = np.ones(len(ref.weights))
        for future in range(t, min(t + 2, len(ref.ages))):
            probability = survivor * ref.diagnosis[future] * ref.alive[future]
            out[t, :, 0] += probability * ~ref.in_situ[future]
            out[t, :, 1] += probability * ref.in_situ[future]
            survivor *= (1 - ref.diagnosis[future]) * ref.alive[future]
    return out


class Performance:
    def __init__(self, ref: Reference, settings: Settings, inputs: InputData):
        self.ref, self.settings, self.inputs = ref, settings, inputs
        self.window = window_diagnoses(ref)
        self.keys, self.targets = target_spec(settings, inputs)
        self.strata = len(self.keys)
        shape = ref.sizes.shape
        if settings.density.enabled:
            if ref.densities is None or ref.densities.shape != shape:
                raise ValueError(
                    "Density reference requires a category at each boundary"
                )
            screening = (
                ref.ages >= settings.detection_calibration.screening_start_age
            ) & (ref.ages <= settings.detection_calibration.screening_stop_age)
            if np.any((ref.densities[screening] < 0) | (ref.densities[screening] > 3)):
                raise ValueError("Missing density at a reference examination")
            self.groups = (ref.ages[:, None] >= 65).astype(int) * 4 + np.maximum(
                ref.densities, 0
            )
            self.curve_bands = self.groups
            values = inputs.density_performance
        else:
            self.groups = np.broadcast_to(
                np.searchsorted((40, 50, 65), ref.ages, side="right")[:, None], shape
            )
            self.curve_bands = np.broadcast_to(
                np.searchsorted((40, 50, 65), ref.ages, side="right")[:, None], shape
            )
            values = inputs.performance[16:]
        upper = np.searchsorted(KNOTS, ref.sizes, side="right")
        self.left = np.clip(upper - 1, 0, 4)
        self.right = np.clip(upper, 0, 5)
        knots = np.array(KNOTS)
        width = knots[self.right] - knots[self.left]
        self.fraction = np.clip(
            np.divide(
                ref.sizes - knots[self.left],
                width,
                out=np.zeros_like(ref.sizes),
                where=width > 0,
            ),
            0,
            1,
        )
        self.fp = 1 - np.array(values)[:, 2].reshape(-1, 4)

    def evaluate(
        self,
        curves: np.ndarray,
        *,
        details: bool = False,
        only_interval: int | None = None,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        ref, c = self.ref, self.settings.detection_calibration
        n = len(ref.weights)

        def probabilities(interval: int) -> np.ndarray:
            selected = curves.reshape(-1, 4, 6)[:, interval]
            return (
                (1 - self.fraction) * selected[self.curve_bands, self.left]
                + self.fraction * selected[self.curve_bands, self.right]
            ) * (ref.sizes > 0.2)

        p_first = probabilities(0)
        p = p_first
        numerator, denominator = np.zeros(self.strata), np.zeros(self.strata)
        contributions = np.zeros((self.strata, n)) if details else np.empty((0, n))
        columns = np.arange(n)

        def add(index: np.ndarray, positive: np.ndarray, total: np.ndarray) -> None:
            numerator[:] += np.bincount(index, weights=positive, minlength=self.strata)
            denominator[:] += np.bincount(index, weights=total, minlength=self.strata)
            if details:
                # One owning stratum per woman per contribution, including when
                # the woman's density changes between examination and diagnosis.
                contributions[index, columns] += total

        # Counterfactual first screens, equally exposed half-year index ages.
        remaining = ref.weights.copy()
        for t, age in enumerate(ref.ages if only_interval in (None, 0) else ()):
            remaining *= ref.alive[t]
            if c.screening_start_age <= age <= c.screening_stop_age:
                hit, residual = remaining * p[t], remaining * (1 - p[t])
                false_positive = self.fp[self.groups[t], 0] * (ref.sizes[t] == 0)
                for disease in range(2):
                    index = self.groups[t] * 8 + disease
                    found = hit * (ref.in_situ[t] if disease else ~ref.in_situ[t])
                    later = residual * self.window[t, :, disease]
                    add(index, found + later * false_positive, found + later)
            remaining *= 1 - ref.diagnosis[t]

        # The owning exam freezes BOTH its age band and density for 12 months,
        # or until the next attended exam, before same-boundary clinical diagnosis.
        for interval in (
            (1, 2, 3)
            if only_interval is None
            else (() if only_interval == 0 else (only_interval,))
        ):
            p_repeat = probabilities(interval)
            remaining = ref.weights.copy()
            owner, owner_time, owner_group = np.zeros(n, dtype=int), -math.inf, 0
            owner_positive = np.zeros(n)
            for t, age in enumerate(ref.ages):
                remaining *= ref.alive[t]
                screen = (
                    c.screening_start_age <= age <= c.screening_stop_age
                    and abs(
                        (age - c.screening_start_age) / interval
                        - round((age - c.screening_start_age) / interval)
                    )
                    < 1e-9
                )
                if screen:
                    p = p_first if age == c.screening_start_age else p_repeat
                    owner_group = 0 if age == c.screening_start_age else interval
                    owner = self.groups[t] * 8 + owner_group * 2
                    owner_time = age
                    hit = remaining * p[t]
                    if owner_group:
                        for disease in range(2):
                            value = hit * (
                                ref.in_situ[t] if disease else ~ref.in_situ[t]
                            )
                            add(owner + disease, value, value)
                    remaining *= 1 - p[t]
                    owner_positive = self.fp[self.groups[t], owner_group] * (
                        ref.sizes[t] == 0
                    )
                clinical = remaining * ref.diagnosis[t]
                if owner_group and age - owner_time < 1:
                    for disease in range(2):
                        value = clinical * (
                            ref.in_situ[t] if disease else ~ref.in_situ[t]
                        )
                        add(owner + disease, value * owner_positive, value)
                remaining -= clinical
        sensitivity = np.divide(
            numerator,
            denominator,
            out=np.full(self.strata, np.nan),
            where=denominator > 0,
        )
        return sensitivity, denominator, contributions


def size_curves(parameters: np.ndarray) -> np.ndarray:
    """Increasing size probabilities, sharing one curve across invasive/DCIS targets."""
    values = parameters.reshape(-1, 2)
    free = np.minimum(expit(values[:, :1] + values[:, 1:] * np.log(KNOTS[:4])), 0.99)
    return np.column_stack((free, np.full(len(values), 0.99), np.ones(len(values))))


def performance_records(
    ref: Reference,
    performance: Performance,
    curves: np.ndarray,
    inputs: InputData,
    tolerance: float,
) -> list[dict[str, Any]]:
    achieved, weight, contributions = performance.evaluate(curves, details=True)
    targets = performance.targets
    records = []
    for i, (age, density, interval, kind) in enumerate(performance.keys):
        defined = bool(np.isfinite(achieved[i]) and weight[i] > 0)
        square = float(np.square(contributions[i]).sum())
        residual = float(achieved[i] - targets[i]) if defined else None
        records.append(
            dict(
                age_group=age,
                density=density,
                interval=interval,
                cancer_type=kind,
                target=float(targets[i]),
                achieved=float(achieved[i]) if defined else None,
                difference_pp=residual * 100 if residual is not None else None,
                reference_histories=len(ref.weights),
                contributing_histories=int(np.count_nonzero(contributions[i])),
                effective_histories=float(weight[i] ** 2 / square)
                if square > 0
                else 0.0,
                cancer_weight=float(weight[i]),
                calculation_defined=defined,
                target_matched=residual is not None and abs(residual) <= tolerance,
                reason=None if defined else "no_reference_cancers",
                reference_role=ref.role,
            )
        )
    return records


def fit_detection(
    settings: Settings, inputs: InputData
) -> tuple[DetectionModel, list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    c = settings.detection_calibration
    metadata: dict[str, Any] = dict(
        mechanism=settings.detection.mechanism,
        density_specific=settings.density.enabled,
        retained_study_women=0,
        reference_histories=0,
        validation_histories=0,
        optimizer_success=True,
        reason=None,
    )
    if settings.detection.mechanism == "registry_2013_film":
        return DetectionModel(settings.detection.mechanism, ()), [], [], metadata
    ref = reference_histories(settings, inputs, "calibration", c.reference_histories)
    performance = Performance(ref, settings, inputs)
    bands = 8 if settings.density.enabled else 4
    parameters = np.tile([0.0, 1.0], (bands, 4, 1))
    trace: list[dict[str, Any]] = []
    target = performance.targets
    with progress.task(
        "Calibrate mammography detection", bands * 4, "curves"
    ) as active:
        for group in range(bands):
            selected = ref
            if settings.density.enabled:
                at = int(np.searchsorted(ref.ages, 50 if group < 4 else 65))
                assert ref.densities is not None
                mask = ref.densities[at] == group % 4
                selected = replace(
                    ref,
                    weights=ref.weights[mask],
                    **{
                        name: getattr(ref, name)[:, mask]
                        for name in (
                            "sizes",
                            "in_situ",
                            "diagnosis",
                            "alive",
                            "densities",
                        )
                    },
                )
            local = Performance(selected, settings, inputs)
            for interval in range(4):
                indices = np.arange(
                    group * 8 + interval * 2, group * 8 + interval * 2 + 2
                )

                def residual(
                    x, group=group, interval=interval, indices=indices, local=local
                ):
                    parameters[group, interval] = x
                    return (
                        local.evaluate(size_curves(parameters), only_interval=interval)[
                            0
                        ][indices]
                        - target[indices]
                    )

                initial = parameters[group, interval].copy()
                if np.isfinite(residual(initial)).all():
                    fitted = least_squares(
                        residual,
                        initial,
                        bounds=(
                            [c.intercept_bounds[0], c.slope_bounds[0]],
                            [c.intercept_bounds[1], c.slope_bounds[1]],
                        ),
                        ftol=c.optimizer_tolerance,
                        gtol=c.optimizer_tolerance,
                        xtol=c.optimizer_tolerance,
                        max_nfev=c.max_iterations,
                    )
                    parameters[group, interval] = fitted.x
                    trace.append(
                        dict(
                            group=group,
                            interval=INTERVALS[interval],
                            success=bool(fitted.success),
                            evaluations=int(fitted.nfev),
                            reason=None if fitted.success else str(fitted.message),
                        )
                    )
                else:
                    trace.append(
                        dict(
                            group=group,
                            interval=INTERVALS[interval],
                            success=False,
                            evaluations=0,
                            reason="no_reference_cancers",
                        )
                    )
                active.update(1)
    curves = size_curves(parameters)
    optimizer_success = all(row["success"] for row in trace)
    model = DetectionModel(
        settings.detection.mechanism,
        tuple(tuple(float(v) for v in row) for row in curves),
        settings.density.enabled,
    )
    calibration = performance_records(
        ref, performance, curves, inputs, c.match_tolerance
    )
    progress.start_step("mammography_validation")
    validation_ref = reference_histories(
        settings, inputs, "validation", c.validation_histories
    )
    progress.detail("Measure sensitivity on independent mammography histories")
    validation = performance_records(
        validation_ref,
        Performance(validation_ref, settings, inputs),
        curves,
        inputs,
        c.match_tolerance,
    )
    success = bool(
        optimizer_success
        and all(r["calculation_defined"] for r in calibration + validation)
    )
    metadata.update(
        reference_histories=c.reference_histories,
        validation_histories=c.validation_histories,
        optimizer_success=optimizer_success,
        calculation_defined=success,
        reason=None
        if success
        else (
            "; ".join(str(r["reason"]) for r in trace if not r["success"])
            or "no_reference_cancers"
        ),
        iterations=sum(r["evaluations"] for r in trace),
        parameters=parameters.tolist(),
        objective=float(np.nansum(np.square(performance.evaluate(curves)[0] - target))),
        trace=trace,
        matched_calibration_targets=sum(r["target_matched"] for r in calibration),
        matched_validation_targets=sum(r["target_matched"] for r in validation),
        target_count=len(target),
        density_trajectory_count=len(density_paths(inputs))
        if settings.density.enabled
        else 0,
        calibration_episodes=ref.episodes,
        calibration_lmp_episodes=ref.lmp_episodes,
        validation_episodes=validation_ref.episodes,
        validation_lmp_episodes=validation_ref.lmp_episodes,
        birth_cohort=birth_cohort(settings),
        settings=c.model_dump(mode="json"),
        method="Importance-weighted first onset; conditional background mortality; integrated screen/symptom detection; half-open 12-month exam attribution; interval-specific monotone size curves; independent validation",
        age_weighting="Equal half-year index ages for first screens; repeat schedules start at configured age; study-cohort APC/background weights",
        attendance="Full attendance in the test-performance reference; study attendance is applied separately",
    )
    return model, calibration, validation, metadata
