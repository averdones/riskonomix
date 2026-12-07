"""Deterministic score representations; no fitting, sampling, or reranking.

The selected law describes generator-level event-free/competing-death controls.
All statuses receive the same nondecreasing transformation. ROC control-free
intervals may become intentional atoms; other numerical collapses are rejected.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from math import fsum

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.special import expit, log_ndtr, logit, logsumexp, ndtr, ndtri

from riskonomix.config import (
    LogitNormalMixtureScoreScale,
    ScoreScale,
    Screening,
    Settings,
)
from riskonomix.empirical import EmpiricalConstruction
from riskonomix.prediction import PreparedFit
from riskonomix.roc import ROCConstruction, ROCCurve


@dataclass(frozen=True)
class _LogitNormalMixture:
    """A continuous control law, evaluated without component sampling."""

    scale: LogitNormalMixtureScoreScale
    model_id: str

    @cached_property
    def weight_total(self) -> float:
        return fsum(component.weight for component in self.scale.components)

    @cached_property
    def parameters(self) -> tuple[NDArray, NDArray, NDArray]:
        values = np.array(
            [
                (c.weight / self.weight_total, c.logit_mean, c.logit_sd)
                for c in self.scale.components
            ]
        )
        values.flags.writeable = False
        return values[:, 0], values[:, 1], values[:, 2]

    @cached_property
    def log_weights(self) -> NDArray[np.float64]:
        values = np.log(self.parameters[0])
        values.flags.writeable = False
        return values

    def probability(self, value: float, upper: bool) -> float:
        if value <= 0:
            return float(upper)
        if value >= 1:
            return float(not upper)
        weights, means, sds = self.parameters
        # Bound probability summation roundoff, never the generated scores.
        return float(
            np.clip(
                np.sum(
                    weights
                    * ndtr(((-1 if upper else 1) * (logit(value) - means)) / sds)
                ),
                0,
                1,
            )
        )

    def density(self, values: NDArray[np.float64]) -> NDArray[np.float64]:
        _, means, sds = self.parameters
        result = np.zeros_like(values)
        interior = (values > 0) & (values < 1)
        scores = values[interior]
        z = (logit(scores)[..., None] - means) / sds
        log_density = logsumexp(
            self.log_weights - np.log(sds) - z * z / 2 - np.log(2 * np.pi) / 2,
            axis=-1,
        )
        result[interior] = np.exp(log_density - np.log(scores) - np.log1p(-scores))
        return result

    def _residual_sign(self, logits: NDArray, coordinates: NDArray) -> NDArray:
        """Sign of F(logits) - Phi(coordinates), preserving both small tails.

        Subtract the target from the mass of components above their medians
        first, then combine signed tail terms in log space. This also resolves
        quantiles between separated modes where a rounded CDF is constant.
        """
        weights, means, sds = self.parameters
        direction = np.where(coordinates > 0, -1.0, 1.0)
        target_log = log_ndtr(-np.abs(coordinates))
        z = direction[:, None] * ((logits[:, None] - means) / sds)
        above = z > 0
        mass = np.sum(np.where(above, weights, 0.0), axis=-1)
        constant = mass - np.exp(target_log)
        constant_log = np.where(mass == 0, target_log, np.log(np.abs(constant)))
        constant_sign = np.where(mass == 0, -1.0, np.sign(constant))
        terms = np.column_stack((constant_log, self.log_weights + log_ndtr(-np.abs(z))))
        signs = np.column_stack((constant_sign, np.where(above, -1.0, 1.0)))
        _, sign = logsumexp(terms, b=signs, axis=-1, return_sign=True)
        return direction * sign

    def quantile_from_normal(self, coordinates: NDArray) -> NDArray[np.float64]:
        """Map normal coordinates directly, retaining representable tail scores."""
        _, means, sds = self.parameters
        if len(means) == 1:
            return expit(means[0] + sds[0] * coordinates)
        z = coordinates.ravel()
        if np.isnan(z).any():
            raise ValueError(f"{self.model_id}: mixture quantile is undefined")
        logits = z.copy()  # Infinite coordinates are the exact support endpoints.
        pending = np.flatnonzero(np.isfinite(z))
        component_quantiles = means + sds * z[pending, None]
        if not np.isfinite(component_quantiles).all():
            raise ValueError(
                f"{self.model_id}: mixture quantile bounds are not representable; "
                "scores are not clipped, jittered, or resampled"
            )
        lower = component_quantiles.min(axis=-1)
        upper = component_quantiles.max(axis=-1)
        # Every component CDF brackets the same probability at these bounds.
        # Each element stops independently, including in singleton inspection.
        for _ in range(128):
            if not len(pending):
                break
            middle = lower / 2 + upper / 2
            sign = self._residual_sign(middle, z[pending])
            done = (middle == lower) | (middle == upper) | (sign == 0)
            logits[pending[done]] = middle[done]
            lower = np.where(sign < 0, middle, lower)[~done]
            upper = np.where(sign > 0, middle, upper)[~done]
            pending = pending[~done]
        if len(pending):
            raise ValueError(
                f"{self.model_id}: mixture inverse CDF did not converge at floating-point "
                "precision; scores are not clipped, jittered, or resampled"
            )
        return expit(logits.reshape(coordinates.shape))


@dataclass(frozen=True)
class ScoreTransform:
    model_id: str
    scale: ScoreScale
    control_mean: float = 0.0
    control_sd: float = 1.0
    curve: ROCCurve | None = None
    empirical: EmpiricalConstruction | None = None

    @cached_property
    def _mixture(self) -> _LogitNormalMixture:
        assert isinstance(self.scale, LogitNormalMixtureScoreScale)
        return _LogitNormalMixture(self.scale, self.model_id)

    def __post_init__(self) -> None:
        if self.scale.kind != "native" and self.plateaus:
            midpoints = [(low + high) / 2 for low, high, _ in self.plateaus]
            if not np.isfinite(self.apply(midpoints, limits=True)).all():
                raise ValueError(
                    f"{self.model_id}: vertical ROC segment requires an infinite "
                    "score atom on this scale; choose a scale with finite endpoint "
                    "values. Scores are not clipped, jittered, or resampled."
                )

    @cached_property
    def plateaus(self) -> tuple[tuple[float, float, float], ...]:
        """Maximal native intervals with exactly zero control probability."""
        intervals: list[tuple[float, float, float]] = []
        if self.curve is not None:
            for low, high, control, case in reversed(self.curve.intervals()):
                if control != 0:
                    continue
                if intervals and intervals[-1][1] == low:
                    previous = intervals.pop()
                    intervals.append((previous[0], high, previous[2] + case))
                else:
                    intervals.append((low, high, case))
        return tuple(intervals)

    @cached_property
    def _plateau_bounds(self) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        bounds = np.asarray(self.plateaus, dtype=float).reshape(-1, 3)
        bounds.flags.writeable = False
        return bounds[:, 0], bounds[:, 1]

    def _intentional_ties(
        self, left: NDArray[np.float64], right: NDArray[np.float64]
    ) -> NDArray[np.bool_]:
        lower, upper = self._plateau_bounds
        if not len(lower):
            return np.zeros(left.shape, dtype=bool)
        index = np.searchsorted(lower, left, side="right") - 1
        return (index >= 0) & (right <= upper[np.maximum(index, 0)])

    def _boundary_atom(self, values: NDArray[np.float64], probability: float):
        if self.plateaus:
            low, high, _ = self.plateaus[0 if probability == 0 else -1]
            if float(self.control_cdf((low + high) / 2)) == probability:
                return (values >= low) & (values <= high)
        return np.zeros(values.shape, dtype=bool)

    @cached_property
    def _control_knots(self) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        assert self.curve is not None
        bounds = np.asarray(self.curve.boundaries[::-1])
        probabilities = 1 - np.asarray(self.curve.vertices[::-1])[:, 0]
        bounds.flags.writeable = probabilities.flags.writeable = False
        return bounds, probabilities

    @cached_property
    def _selected_vertices(self) -> NDArray[np.float64]:
        assert self.curve is not None
        native = np.asarray(self.curve.boundaries[::-1])
        scores = self.apply(native, limits=True)
        differences = np.diff(scores)
        if not np.all(
            (differences > 0)
            | ((differences == 0) & self._intentional_ties(native[:-1], native[1:]))
        ):
            raise ValueError(
                f"{self.model_id}: ROC vertex scores collapse outside a control-CDF plateau"
            )
        vertices = np.column_stack((scores, np.asarray(self.curve.vertices[::-1])))
        vertices.flags.writeable = False
        return vertices

    def _normal_coordinate(self, values: NDArray[np.float64]) -> NDArray[np.float64]:
        if self.curve is None:
            return (values - self.control_mean) / self.control_sd
        return ndtri(self.control_cdf(values))

    def control_cdf(self, values: ArrayLike) -> NDArray[np.float64]:
        z = np.asarray(values, dtype=float)
        if self.curve is None:
            return ndtr((z - self.control_mean) / self.control_sd)
        # Interpolate the control CDF directly, avoiding cancellation in 1-FPR.
        return np.interp(z, *self._control_knots)

    def apply(self, values: ArrayLike, *, limits: bool = False) -> NDArray[np.float64]:
        z = np.asarray(values, dtype=float)
        scale = self.scale
        with np.errstate(
            over="ignore", under="ignore", invalid="ignore", divide="ignore"
        ):
            if scale.kind == "native":
                scores = z.copy()
            elif scale.kind == "uniform":
                scores = scale.lower + (scale.upper - scale.lower) * self.control_cdf(z)
            elif scale.kind == "normal":
                scores = scale.mean + scale.sd * self._normal_coordinate(z)
            elif scale.kind == "lognormal":
                scores = np.exp(
                    scale.log_mean + scale.log_sd * self._normal_coordinate(z)
                )
            elif scale.kind == "logitnormal":
                scores = expit(
                    scale.logit_mean + scale.logit_sd * self._normal_coordinate(z)
                )
            else:
                scores = self._mixture.quantile_from_normal(self._normal_coordinate(z))
        scores = np.asarray(scores, dtype=float)
        if limits:
            return scores
        valid = np.isfinite(z).all() and np.isfinite(scores).all()
        if self.curve is not None:
            valid = valid and bool(np.all((z >= 0) & (z <= 1)))
        if scale.kind == "lognormal":
            valid = valid and bool(
                np.all((scores > 0) | ((scores == 0) & self._boundary_atom(z, 0)))
            )
        if scale.kind in {"logitnormal", "logitnormal_mixture"}:
            valid = valid and bool(
                np.all(
                    ((scores > 0) & (scores < 1))
                    | ((scores == 0) & self._boundary_atom(z, 0))
                    | ((scores == 1) & self._boundary_atom(z, 1))
                )
            )
        # Only a true ROC control-CDF plateau may collapse distinct native scores.
        if scale.kind != "native" and valid:
            unique, indices = np.unique(z, return_index=True)
            if len(unique) > 1:
                differences = np.diff(scores.ravel()[indices])
                valid = valid and bool(
                    np.all(
                        (differences > 0)
                        | (
                            (differences == 0)
                            & self._intentional_ties(unique[:-1], unique[1:])
                        )
                    )
                )
        if not valid:
            raise ValueError(
                f"{self.model_id}: score scale {scale.model_dump()} produces nonfinite, "
                "out-of-support, or collapsed scores; choose representable parameters. "
                "Scores are not clipped, jittered, or resampled."
            )
        return scores

    def control_quantile(self, probabilities: ArrayLike) -> NDArray[np.float64]:
        q = np.asarray(probabilities, dtype=float)
        if not np.isfinite(q).all() or np.any((q < 0) | (q > 1)):
            raise ValueError("Score probabilities must be finite and within [0,1]")
        if self.empirical is not None:
            scores, counts = np.asarray(self.empirical.controls, dtype=float).T
            cumulative = np.cumsum(counts) / np.sum(counts)
            cumulative[-1] = 1.0
            return scores[np.searchsorted(cumulative, q, side="left")]
        if self.curve is None:
            native = self.control_mean + self.control_sd * ndtri(q)
        else:
            native = self.curve.quantile(q, case=False)
        return self.apply(native, limits=True)

    def control_density(self, values: ArrayLike) -> NDArray[np.float64]:
        s = np.asarray(values, dtype=float)
        scale = self.scale
        with np.errstate(
            over="ignore", under="ignore", invalid="ignore", divide="ignore"
        ):
            if scale.kind == "uniform":
                return np.where(
                    (s >= scale.lower) & (s <= scale.upper),
                    1 / (scale.upper - scale.lower),
                    0,
                )
            if scale.kind == "logitnormal_mixture":
                density = self._mixture.density(s)
                if not np.isfinite(density).all():
                    raise ValueError(
                        f"{self.model_id}: mixture density is not representable"
                    )
                return density
            if scale.kind == "normal":
                z, jacobian = (s - scale.mean) / scale.sd, np.full_like(s, scale.sd)
            elif scale.kind == "lognormal":
                z, jacobian = (
                    (np.log(s) - scale.log_mean) / scale.log_sd,
                    scale.log_sd * s,
                )
            elif scale.kind == "logitnormal":
                z = (logit(s) - scale.logit_mean) / scale.logit_sd
                jacobian = scale.logit_sd * s * (1 - s)
            else:
                raise ValueError("Selected-scale density requires a non-native family")
            density = np.exp(-z * z / 2) / (np.sqrt(2 * np.pi) * jacobian)
        if np.isinf(density).any():
            raise ValueError(
                f"{self.model_id}: score density is not representable for {scale.model_dump()}"
            )
        return np.where(np.isfinite(density), density, 0.0)

    def selected_control_cdf(self, value: float) -> float:
        return self._selected_control_probability(value, upper=False)

    def selected_control_fpr(self, value: float) -> float:
        """Upper tail of the continuous control law at a selected-score cutoff."""
        return self._selected_control_probability(value, upper=True)

    def _selected_control_probability(self, value: float, *, upper: bool) -> float:
        scale = self.scale
        if scale.kind == "uniform":
            distance = scale.upper - value if upper else value - scale.lower
            return float(np.clip(distance / (scale.upper - scale.lower), 0, 1))
        if scale.kind == "logitnormal_mixture":
            return self._mixture.probability(value, upper)
        if scale.kind == "native":
            if self.curve is not None or self.empirical is not None:
                raise ValueError("A normal native control law is required")
            z = (value - self.control_mean) / self.control_sd
        elif scale.kind == "normal":
            z = (value - scale.mean) / scale.sd
        elif scale.kind == "lognormal":
            if value <= 0:
                return float(upper)
            z = (np.log(value) - scale.log_mean) / scale.log_sd
        else:
            if value <= 0:
                return float(upper)
            if value >= 1:
                return float(not upper)
            z = (logit(value) - scale.logit_mean) / scale.logit_sd
        return float(ndtr(-z if upper else z))

    def roc_rates(self, threshold: float) -> dict[str, float]:
        """Population rates on each side of a selected-scale threshold/atom."""
        if self.curve is None:
            raise ValueError("ROC operating rates require a supplied curve")
        if self.scale.kind == "native":
            fpr, tpr = self.curve.rates(threshold)
            return {
                f"selected_{name}_{op}": float(rate)
                for name, rate in (("fpr", fpr), ("tpr", tpr))
                for op in ("gt", "ge")
            }
        vertices = self._selected_vertices
        left = int(np.searchsorted(vertices[:, 0], threshold, side="left"))
        right = int(np.searchsorted(vertices[:, 0], threshold, side="right"))
        if left != right:
            # Native vertices on the same plateau map to one score. The two
            # sides remain distinct deterministic policies; no tie randomization.
            fpr_gt, tpr_gt = vertices[right - 1, 1:]
            fpr_ge, tpr_ge = vertices[left, 1:]
        elif left == 0:
            fpr_gt = fpr_ge = tpr_gt = tpr_ge = 1.0
        elif left == len(vertices):
            fpr_gt = fpr_ge = tpr_gt = tpr_ge = 0.0
        else:
            probability = self.selected_control_cdf(threshold)
            a, b = vertices[left - 1, 1:], vertices[left, 1:]
            fraction = float(np.clip((probability - (1 - a[0])) / (a[0] - b[0]), 0, 1))
            fpr_gt, tpr_gt = a + fraction * (b - a)
            fpr_ge, tpr_ge = fpr_gt, tpr_gt
        return {
            "selected_fpr_gt": float(fpr_gt),
            "selected_fpr_ge": float(fpr_ge),
            "selected_tpr_gt": float(tpr_gt),
            "selected_tpr_ge": float(tpr_ge),
        }

    def operating_points(self, rows: list[dict]) -> list[dict]:
        values = self.apply([row["threshold"] for row in rows], limits=True)
        return [
            self.operating_point(row, score=float(value))
            for row, value in zip(rows, values, strict=True)
        ]

    def operating_point(self, row: dict, *, score: float | None = None) -> dict:
        value = (
            float(self.apply([row["threshold"]], limits=True)[0])
            if score is None
            else score
        )
        limit = encode_limit(value)
        return {
            **{
                key: row[key]
                for key in (
                    "model_id",
                    "point_kind",
                    "point_index",
                    "target_fpr",
                    "target_tpr",
                )
            },
            "native_threshold": row["threshold"],
            "score_threshold": limit["value"],
            "threshold_kind": limit["kind"],
            **self.roc_rates(value),
        }

    def metadata(self, screening: Screening | None = None) -> dict:
        support = self.control_quantile([0, 1])
        atoms = self.plateaus if self.scale.kind != "native" else ()
        atom_scores = (
            self.apply([(low + high) / 2 for low, high, _ in atoms], limits=True)
            if atoms
            else []
        )
        return {
            "model_id": self.model_id,
            "score_scale": self.scale.model_dump(mode="json"),
            **(
                {
                    "mixture_weights": {
                        "supplied_total": self._mixture.weight_total,
                        "effective": self._mixture.parameters[0].tolist(),
                    }
                }
                if self.scale.kind == "logitnormal_mixture"
                else {}
            ),
            "control_mean": self.control_mean
            if self.curve is None and self.empirical is None
            else None,
            "control_sd": self.control_sd
            if self.curve is None and self.empirical is None
            else None,
            "control_law": "observed_score_frequencies"
            if self.empirical
            else "roc_interval_control_cdf"
            if self.curve
            else "normal",
            "metric_score_scale": "native",
            "allocation_score_scale": "native",
            "roc_geometry_score_scale": "native" if self.curve else None,
            "cutoff_rule": "hard_final_score"
            if screening and screening.cutoff_mode == "hard"
            else "transform_native_calibration_quantiles",
            "screening_policy": screening.cutoff_specification if screening else None,
            "cutoff_equality": "more_intensive_interval; equal scores stay together",
            "roc_atoms": [
                {
                    "native_lower": low,
                    "native_upper": high,
                    "score": float(score),
                    "case_mass": case,
                    "control_mass": 0.0,
                    "excluded_uniform_mass": high - low,
                }
                for (low, high, case), score in zip(atoms, atom_scores, strict=True)
            ],
            "distribution_population": "generator-level event_free and competing_death",
            "excluded_statuses": "equal_case_control_mixture"
            if self.empirical
            else "common transformation of existing native laws",
            "support": [encode_limit(float(value)) for value in support],
        }


@dataclass(frozen=True)
class ScreeningCutoffs:
    selected: tuple[float, float]
    native: tuple[float, float] | None


def resolve_cutoffs(
    screening: Screening, transform: ScoreTransform, calibration_scores: ArrayLike
) -> ScreeningCutoffs:
    """Resolve a policy without fitting, refitting or inventing an inverse scale."""
    if screening.cutoff_mode == "hard":
        return ScreeningCutoffs(screening.hard_cutoffs, None)
    scores = np.asarray(calibration_scores, dtype=float)
    native = np.quantile(scores, screening.percentiles)
    selected = transform.apply(np.concatenate((scores, native)))[-2:]
    return ScreeningCutoffs(
        (float(selected[0]), float(selected[1])),
        (float(native[0]), float(native[1])),
    )


def encode_limit(value: float) -> dict:
    if np.isnan(value):
        raise ValueError("Undefined score support limit")
    return {
        "value": value if np.isfinite(value) else None,
        "kind": "finite"
        if np.isfinite(value)
        else "negative_infinity"
        if value < 0
        else "positive_infinity",
    }


def transform_for(
    settings: Settings,
    model_id: str,
    state: PreparedFit | ROCConstruction | EmpiricalConstruction,
) -> ScoreTransform:
    definition = settings.model_definition(model_id)
    if isinstance(state, EmpiricalConstruction):
        return ScoreTransform(
            model_id,
            definition.score_scale,
            settings.prediction.noise_mean,
            settings.prediction.noise_sd,
            empirical=state,
        )
    if isinstance(state, ROCConstruction):
        return ScoreTransform(model_id, definition.score_scale, curve=state.curve)
    p = settings.prediction
    mean = p.noise_mean
    if state.law is not None:
        mean -= state.law.reference_separation / 2
    elif state.generator == "gaussian_auc" and state.coefficient is not None:
        mean -= state.coefficient / 2
    return ScoreTransform(model_id, definition.score_scale, mean, p.noise_sd)


def distribution_rows(
    model_id: str,
    transform: ScoreTransform,
    statuses: list[str],
    original: NDArray[np.float64],
    final: NDArray[np.float64],
    bins: int,
) -> list[dict]:
    """Save independent-sample histogram data before presentation, without randomness."""
    if transform.scale.kind == "native" or not len(original):
        return []
    edges = np.histogram_bin_edges(np.concatenate((original, final)), bins=bins)
    if not np.isfinite(edges).all() or np.any(np.diff(edges) <= 0):
        raise ValueError(f"{model_id}: score histogram bounds are not representable")
    centers = edges[:-1] + np.diff(edges) / 2
    theoretical = transform.control_density(centers)
    if not np.isfinite(theoretical).all():
        raise ValueError(f"{model_id}: non-case density is not representable")
    rows = []
    status = np.asarray(statuses)
    for kind, scores in (("original", original), ("final", final)):
        for group, mask in (
            ("control", np.isin(status, ["event_free", "competing_death"])),
            ("case", status == "incident"),
            ("excluded", np.isin(status, ["occult", "incomplete", "resolved"])),
        ):
            count = int(mask.sum())
            if not count:
                continue
            counts, _ = np.histogram(scores[mask], bins=edges)
            densities = counts / count / np.diff(edges)
            if not np.isfinite(densities).all():
                raise ValueError(
                    f"{model_id}: score histogram density is not representable"
                )
            for j, n in enumerate(counts):
                rows.append(
                    {
                        "model_id": model_id,
                        "score_kind": kind,
                        "group": group,
                        "bin_index": j,
                        "n": int(n),
                        "n_group": count,
                        "lower": float(edges[j]),
                        "upper": float(edges[j + 1]),
                        "density": float(densities[j]),
                        "theoretical_control_density": float(theoretical[j])
                        if group == "control" and kind == "original"
                        else None,
                    }
                )
    return rows
