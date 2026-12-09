"""Prepared uncured survival, distinct from published diagnosis-survival targets."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import lru_cache

import numpy as np
from scipy.optimize import least_squares

from riskonomix.config import Settings, SurvivalPreparation
from riskonomix.inputs import SUBTYPES, InputData


@dataclass(frozen=True)
class SurvivalComponent:
    subtype: str
    age_group: str
    cure_fraction: float
    scale: float
    shape: float
    maximum_error_pp: float
    annual_uncured: tuple[float, ...]


@dataclass(frozen=True)
class UncuredSurvivalModel:
    components: tuple[SurvivalComponent, ...]

    def curve(self, subtype: str, age: float) -> tuple[float, ...]:
        return self.components[
            SUBTYPES.index(subtype) * 2 + int(age >= 50)
        ].annual_uncured

    def records(self) -> list[dict]:
        return [asdict(component) for component in self.components]


@lru_cache(maxsize=32)
def _prepare(
    curves: tuple[tuple[float, ...], ...], options: SurvivalPreparation
) -> UncuredSurvivalModel:
    years = np.arange(1, 21, dtype=float)
    components = []
    for index, curve in enumerate(curves):
        observed = np.asarray(curve)
        maximum_cure = observed[-1]

        def residual(
            parameters: np.ndarray, maximum_cure=maximum_cure, observed=observed
        ) -> np.ndarray:
            fraction, scale, shape = parameters
            cure = fraction * maximum_cure
            return cure + (1 - cure) * np.exp(-((years / scale) ** shape)) - observed

        lower = np.array((0, options.scale_bounds[0], options.shape_bounds[0]))
        upper = np.array((1, options.scale_bounds[1], options.shape_bounds[1]))
        initial = np.clip((0.5, 2.0, 1.0), lower, upper)
        fit = least_squares(
            residual,
            initial,
            bounds=(lower, upper),
            ftol=options.optimizer_tolerance,
            xtol=options.optimizer_tolerance,
            gtol=options.optimizer_tolerance,
            max_nfev=options.max_evaluations,
        )
        if not fit.success or not np.isfinite(fit.fun).all():
            raise ValueError(f"Undefined uncured-survival preparation: {fit.message}")

        # The zero-cure boundary is an exact member of the same mixture family.
        # Solve it explicitly so a truly exponential source is not perturbed by
        # the bounded three-parameter solver's strictly interior iterates.
        def zero_residual(x, observed=observed):
            return np.exp(-((years / x[0]) ** x[1])) - observed

        boundary = least_squares(
            zero_residual,
            initial[1:],
            bounds=(lower[1:], upper[1:]),
            ftol=options.optimizer_tolerance,
            xtol=options.optimizer_tolerance,
            gtol=options.optimizer_tolerance,
            max_nfev=options.max_evaluations,
        )
        fraction, scale, shape = map(float, fit.x)
        errors = fit.fun
        if boundary.success and np.square(boundary.fun).sum() < np.square(errors).sum():
            fraction = 0.0
            scale, shape = map(float, boundary.x)
            errors = boundary.fun
        annual_uncured = np.exp(-((years / scale) ** shape))
        if fraction == 0 and np.max(np.abs(errors)) <= 32 * np.finfo(float).eps:
            # Preserve exact source boundary probabilities for an exact zero-cure
            # law; optimizer roundoff must not move a death to the next cycle.
            annual_uncured = observed
        components.append(
            SurvivalComponent(
                SUBTYPES[index // 2],
                "under50" if index % 2 == 0 else "50+",
                fraction * float(maximum_cure),
                scale,
                shape,
                float(np.max(np.abs(errors)) * 100),
                tuple(map(float, annual_uncured)),
            )
        )
    return UncuredSurvivalModel(tuple(components))


def prepare_survival(settings: Settings, inputs: InputData) -> UncuredSurvivalModel:
    """Fit once per source/settings in each process; reading inputs never fits."""
    curves = tuple(
        inputs.curve(subtype, "distant", age, 0)
        for subtype in SUBTYPES
        for age in (40, 60)
    )
    return _prepare(curves, settings.survival_preparation)
