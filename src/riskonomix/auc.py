"""Population ROC laws on a common normal control-quantile coordinate."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from math import exp, expm1, hypot, sqrt
from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.optimize import brentq
from scipy.special import (
    betainc,
    betaincinv,
    betaln,
    expit,
    log_ndtr,
    ndtr,
    ndtri,
    ndtri_exp,
    owens_t,
)
from scipy.stats import ncx2

from riskonomix.config import (
    AUCDefaults,
    AUCSpecification,
    BetaROC,
    ProperBinormal,
    UnequalBinormal,
)


def _bilogistic_area(delta: float) -> float:
    magnitude = abs(delta)
    if magnitude < 0.03:
        return 0.5 + delta * (1 / 6 + delta**2 * (-1 / 180 + delta**2 / 5040))
    tail = exp(-magnitude)
    denominator = -expm1(-magnitude)
    lower = tail * (magnitude - denominator) / denominator**2
    return lower if delta < 0 else 1 - lower


def _proper_area(log_ratio: float, theta: float) -> float:
    if log_ratio == 0:
        return 0.5
    # Normal difference and sum have correlation (lambda-1)/(lambda+1).
    # Their quadrant probability simplifies to a single Owen T function.
    ratio = exp(log_ratio)
    distance = abs(expm1(log_ratio))
    h = sqrt(theta) * (distance / sqrt(1 + ratio))
    return float(1 - 2 * owens_t(h, 2 * sqrt(ratio) / distance))


class PopulationInversionError(ValueError):
    def __init__(self, reason: str, iterations: int):
        super().__init__(reason)
        self.iterations = iterations


def _solve(
    area: Callable[[float], float], target: float, limit: int, tolerance: float
) -> tuple[float, int, float]:
    if target == 0.5:
        return 0.0, 0, 0.5
    upper = 1.0
    direction = 1 if target > 0.5 else -1
    while direction * (area(upper) - target) < 0 and upper < 1024:
        upper *= 2
    if direction * (area(upper) - target) < 0:
        raise PopulationInversionError(
            "AUC population parameter is outside representable bounds", 0
        )
    root, info = brentq(
        lambda x: area(x) - target,
        0.0,
        upper,
        xtol=1e-14,
        rtol=1e-15,
        maxiter=limit,
        full_output=True,
        disp=False,
    )
    achieved = area(root)
    if not info.converged or abs(achieved - target) > tolerance:
        raise PopulationInversionError(
            f"AUC population inversion failed at target {target:g} (area {achieved:g}, tolerance {tolerance:g})",
            int(info.iterations),
        )
    return root, int(info.iterations) if root != upper else 0, achieved


def _normal_from_log_tails(log_p, log_q):
    return np.where(log_p < log_q, ndtri_exp(log_p), -ndtri_exp(log_q))


def _log_beta_quantile(a: float, b: float, log_probability):
    x = betaincinv(a, b, np.exp(log_probability))
    # Below floating-point support the leading term of I_x(a,b) is
    # x**a / (a B(a,b)). Carry its inverse in log units to the normal coordinate.
    asymptote = (log_probability + np.log(a) + betaln(a, b)) / a
    return np.where(x <= np.finfo(float).tiny, asymptote, np.log(x))


@dataclass(frozen=True, slots=True)
class AUCLaw:
    kind: str
    reference_separation: float  # Native Gaussian midpoint coordinate, in score units.
    theoretical_auc: float
    parameters: tuple[tuple[str, float | str], ...]
    calculation: str
    iterations: int
    residual: float
    tolerance: float | None
    occult_policy: str
    case_weight: float | None

    @classmethod
    def from_dict(cls, raw: dict) -> AUCLaw:
        values: dict[str, Any] = dict(raw)
        values["parameters"] = tuple(tuple(pair) for pair in raw["parameters"])
        return cls(**values)

    def matches(self, specification: AUCSpecification) -> bool:
        shape = specification.roc_family
        resolved = dict(self.parameters)
        return (
            self.kind == shape.kind
            and self.occult_policy == specification.occult_scores.kind
            and self.case_weight
            == getattr(specification.occult_scores, "case_weight", None)
            and all(
                resolved.get(key) == value
                for key, value in shape.model_dump(exclude={"kind"}).items()
            )
        )

    def tpr(self, fpr: ArrayLike) -> NDArray[np.float64]:
        u = np.asarray(fpr, dtype=float)
        if not np.all((u >= 0) & (u <= 1)):
            raise ValueError("False-positive rates must be between zero and one")
        rates = u.copy()
        mask = (u > 0) & (u < 1)
        x = u[mask]
        p = dict(self.parameters)
        if self.kind in {"binormal_equal", "binormal_unequal"}:
            rates[mask] = ndtr(
                (float(p["separation"]) + ndtri(x)) / float(p["sd_ratio"])
            )
        elif self.kind == "lehmann":
            rates[mask] = np.exp(float(p["theta"]) * np.log(x))
        elif self.kind == "lehmann_reverse":
            rates[mask] = -np.expm1(float(p["gamma"]) * np.log1p(-x))
        elif self.kind == "bilogistic":
            rates[mask] = expit(np.log(x) - np.log1p(-x) + float(p["delta"]))
        elif self.kind == "beta":
            rates[mask] = betainc(float(p["alpha"]), float(p["beta"]), x)
        else:
            ratio, theta = float(p["variance_ratio"]), float(p["noncentrality"])
            if ratio != 1:
                if p["branch"] == "case_wider":
                    threshold = ncx2.isf(x, 1, theta)
                    rates[mask] = ncx2.sf(threshold / ratio, 1, ratio * theta)
                else:
                    threshold = ncx2.ppf(x, 1, theta)
                    rates[mask] = ncx2.cdf(threshold / ratio, 1, ratio * theta)
        if not np.isfinite(rates).all():
            raise ValueError(f"{self.kind} ROC probabilities are not representable")
        return rates

    def case_z(self, quantile_z: NDArray[np.float64]) -> NDArray[np.float64]:
        """Case quantiles expressed in control SDs, using both probability tails."""
        z = np.asarray(quantile_z, dtype=float)
        p = dict(self.parameters)
        if self.kind in {"binormal_equal", "binormal_unequal"}:
            return float(p["separation"]) + float(p["sd_ratio"]) * z
        lower, upper = log_ndtr(z), log_ndtr(-z)
        with np.errstate(divide="ignore", under="ignore", invalid="ignore"):
            if self.kind == "lehmann":
                log_q = upper / float(p["theta"])
                log_p = np.where(
                    log_q == 0,
                    lower - np.log(float(p["theta"])),
                    np.log(-np.expm1(log_q)),
                )
            elif self.kind == "lehmann_reverse":
                log_p = lower / float(p["gamma"])
                log_q = np.where(
                    log_p == 0,
                    upper - np.log(float(p["gamma"])),
                    np.log(-np.expm1(log_p)),
                )
            elif self.kind == "bilogistic":
                odds = lower - upper + float(p["delta"])
                log_p, log_q = -np.logaddexp(0, -odds), -np.logaddexp(0, odds)
            elif self.kind == "beta":
                a, b = float(p["alpha"]), float(p["beta"])
                log_p = _log_beta_quantile(b, a, lower)
                log_q = _log_beta_quantile(a, b, upper)
            else:
                ratio, theta = float(p["variance_ratio"]), float(p["noncentrality"])
                if ratio == 1:
                    return z.copy()
                wider = p["branch"] == "case_wider"
                latent_z = z if wider else -z
                left = latent_z <= 0
                x = np.empty_like(z)
                x[left] = ncx2.ppf(ndtr(latent_z[left]), 1, ratio * theta)
                x[~left] = ncx2.isf(ndtr(-latent_z[~left]), 1, ratio * theta)
                log_p = ncx2.logcdf(ratio * x, 1, theta)
                radius = np.sqrt(ratio * x)
                log_q = np.logaddexp(
                    log_ndtr(sqrt(theta) - radius), log_ndtr(-sqrt(theta) - radius)
                )
                if not wider:
                    log_p, log_q = log_q, log_p
            result = _normal_from_log_tails(log_p, log_q)
        if not np.isfinite(result).all():
            raise ValueError(f"{self.kind} generated an unrepresentable case quantile")
        return np.asarray(result)


def construct_law(
    spec: AUCSpecification,
    defaults: AUCDefaults,
    noise_sd: float,
    coefficient: float | None = None,
) -> AUCLaw:
    family, target = spec.roc_family, spec.target
    reference = float(np.sqrt(2) * noise_sd * ndtri(target))
    if coefficient is not None:
        reference = coefficient
    params: dict[str, float | str]
    iterations, area, calculation, tolerance = 0, target, "closed_form", None
    if isinstance(family, UnequalBinormal):
        params = {
            "sd_ratio": family.sd_ratio,
            "separation": hypot(1, family.sd_ratio) * ndtri(target),
        }
    elif isinstance(family, BetaROC):
        params = {
            "concentration": family.concentration,
            "alpha": (1 - target) * family.concentration,
            "beta": target * family.concentration,
        }
    elif isinstance(family, ProperBinormal):
        direction = 1 if family.branch == "case_wider" else -1
        tolerance = defaults.population_auc_tolerance
        root, iterations, area = _solve(
            lambda x: _proper_area(direction * x, family.noncentrality),
            target,
            defaults.solver_iterations,
            tolerance,
        )
        params = {
            "variance_ratio": exp(direction * root),
            "noncentrality": family.noncentrality,
            "branch": family.branch,
        }
        calculation = "population_inversion"
    elif family.kind == "lehmann":
        params = {"theta": (1 - target) / target}
    elif family.kind == "lehmann_reverse":
        params = {"gamma": target / (1 - target)}
    elif family.kind == "bilogistic":
        tolerance = defaults.population_auc_tolerance
        direction = 1 if target >= 0.5 else -1
        root, iterations, area = _solve(
            lambda x: _bilogistic_area(direction * x),
            target,
            defaults.solver_iterations,
            tolerance,
        )
        delta = direction * root
        params = {"delta": delta}
        calculation = "population_inversion"
    else:
        params = {"sd_ratio": 1.0, "separation": reference / noise_sd}
        if spec.construction == "fit":
            if coefficient is None:
                raise ValueError(
                    "Fitted binormal ROC requires the calibration coefficient"
                )
            area, calculation = (
                float(ndtr(reference / (np.sqrt(2) * noise_sd))),
                "calibration_fit",
            )
    if not np.isfinite(reference) or any(
        not isinstance(value, str) and not np.isfinite(value)
        for value in params.values()
    ):
        raise ValueError(f"{family.kind} population parameters are not representable")
    return AUCLaw(
        family.kind,
        reference,
        area,
        tuple(params.items()),
        calculation,
        iterations,
        area - target,
        tolerance,
        spec.occult_scores.kind,
        getattr(spec.occult_scores, "case_weight", None),
    )
