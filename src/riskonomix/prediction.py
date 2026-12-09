"""Synthetic scalar predictions and explicitly defined discrimination metrics.

The caller supplies already drawn Gaussian noise, keeping scientific random
streams outside these deterministic generators.  In particular, excluded
endpoint statuses must receive the configured excluded-status noise law.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, replace
from importlib.metadata import version
from typing import Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.special import ndtri
from sklearn.metrics import roc_auc_score, roc_curve

from riskonomix.auc import AUCLaw, PopulationInversionError, construct_law
from riskonomix.concordance import comparable_counts, concordance
from riskonomix.config import AUCDefaults, AUCDefinition

EndpointStatus = Literal[
    "incident", "event_free", "competing_death", "incomplete", "occult", "resolved"
]
CINDEX_ELIGIBLE = frozenset({"incident", "event_free", "competing_death", "incomplete"})
AUC_ELIGIBLE = frozenset({"incident", "event_free", "competing_death"})
STATUSES = tuple(sorted(CINDEX_ELIGIBLE | {"occult", "resolved"}))


def metric_specification(generator: str, cindex_tie_tolerance: float) -> dict:
    """Describe the exact metric contract used by fitting and saved results."""
    if generator == "gaussian_cindex":
        return {
            "name": "Harrell's C-index",
            "score_scale": "native",
            "implementation": "riskonomix.concordance (NumPy grouped cumulative sums; Harrell conventions)",
            "libraries": {name: version(name) for name in ("numpy",)},
            "score_tie_tolerance": cindex_tie_tolerance,
            "eligible_statuses": sorted(CINDEX_ELIGIBLE),
            "event_status": "incident",
        }
    if generator in {"gaussian_auc", "parametric_auc", "roc_curve", "empirical_scores"}:
        return {
            "name": "Binary ROC AUC",
            "score_scale": "native",
            "implementation": "sklearn.metrics.roc_auc_score",
            "libraries": {"scikit-learn": version("scikit-learn")},
            "score_tie_tolerance": 0.0,
            "eligible_statuses": sorted(AUC_ELIGIBLE),
            "case_status": "incident",
        }
    raise ValueError(f"Unknown prediction generator: {generator}")


@dataclass(frozen=True, slots=True)
class Endpoint:
    """Assessment-relative event/censoring time and the declared onset signal.

    ``time`` uses a consistent unit within a sample. Incident signal is
    ``(K + 1 - k) / (K + 1)``; nonincident signals are ignored by generators.
    """

    woman_id: str
    status: str
    time: float
    signal: float

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ValueError(f"Unknown endpoint status: {self.status}")
        if not np.isfinite(self.time) or self.time < 0:
            raise ValueError("Endpoint time must be finite and nonnegative")
        if not np.isfinite(self.signal):
            raise ValueError("Endpoint signal must be finite")


@dataclass(frozen=True, slots=True)
class FitResult[Coefficient: float | None = float]:
    model_id: str
    generator: str
    coefficient: Coefficient
    target: float
    achieved: float | None
    success: bool
    reason: str | None
    trace: tuple[tuple[float, float], ...]
    sample_counts: tuple[tuple[str, int], ...]
    n_comparable: int
    iterations: int
    calibration_fingerprint: str
    law: AUCLaw | None = None


type PreparedFit = FitResult[float] | FitResult[None]


@dataclass(frozen=True, slots=True)
class ValidationResult:
    model_id: str
    generator: str
    coefficient: float | None
    target: float | None
    achieved: float | None
    valid: bool
    reason: str | None
    sample_counts: tuple[tuple[str, int], ...]
    n_comparable: int
    confidence_interval: tuple[float, float] | None
    confidence: float
    bootstrap_samples: int
    bootstrap_successes: int
    uncertainty_method: str = "percentile_patient_bootstrap"


def _counts(endpoints: tuple[Endpoint, ...]) -> tuple[tuple[str, int], ...]:
    counts = Counter(e.status for e in endpoints)
    return (("total", len(endpoints)),) + tuple(
        (status, counts[status]) for status in STATUSES
    )


def _scores(values: ArrayLike, length: int) -> NDArray[np.float64]:
    result = np.asarray(values, dtype=np.float64)
    if result.ndim != 1 or len(result) != length:
        raise ValueError(
            "Scores/noise must be one dimensional with one value per woman"
        )
    if not np.all(np.isfinite(result)):
        raise ValueError("Scores/noise must contain only finite values")
    return result


def _tolerance(value: float) -> None:
    if not np.isfinite(value) or value < 0:
        raise ValueError("Score tie tolerance must be finite and nonnegative")


class _HarrellMetric:
    """Map Riskonomix endpoints to scikit-survival's Harrell calculation."""

    def __init__(self, endpoints: tuple[Endpoint, ...], tie_tolerance: float) -> None:
        self.tie_tolerance = tie_tolerance
        self.indices = np.asarray(
            [i for i, e in enumerate(endpoints) if e.status in CINDEX_ELIGIBLE],
            dtype=np.int64,
        )
        self.events = np.asarray(
            [endpoints[i].status == "incident" for i in self.indices], dtype=np.bool_
        )
        self.times = np.asarray([endpoints[i].time for i in self.indices], dtype=float)
        self.n_comparable, self.comparable_events = comparable_counts(
            self.events, self.times
        )

    @staticmethod
    def _calculate(
        events: NDArray[np.bool_],
        times: NDArray[np.float64],
        scores: NDArray[np.float64],
        tolerance: float,
    ) -> tuple[float, int, int] | None:
        return concordance(events, times, scores, tolerance)

    def validate_signals(self, signal: NDArray[np.float64]) -> None:
        # A discordant pure signal would break the monotonic coefficient search.
        summary = self._calculate(self.events, self.times, signal[self.indices], 0.0)
        if summary is not None and summary[2]:
            raise ValueError("Incident signals must be nonincreasing with onset time")

    def evaluate(self, scores: NDArray[np.float64]) -> float:
        summary = self._calculate(
            self.events, self.times, scores[self.indices], self.tie_tolerance
        )
        if summary is None:
            raise ValueError("harrell_c_index is undefined: no comparable pairs")
        return summary[0]

    def bootstrap(
        self, scores: NDArray[np.float64], weights: NDArray[np.int64]
    ) -> float | None:
        summary = concordance(
            self.events,
            self.times,
            scores[self.indices],
            self.tie_tolerance,
            weights[self.indices],
        )
        return None if summary is None else summary[0]


class _BinaryAUCMetric:
    """Map known binary outcomes and patient weights to scikit-learn."""

    def __init__(self, endpoints: tuple[Endpoint, ...]) -> None:
        self.indices = np.asarray(
            [i for i, e in enumerate(endpoints) if e.status in AUC_ELIGIBLE],
            dtype=np.int64,
        )
        self.cases = np.asarray(
            [endpoints[i].status == "incident" for i in self.indices], dtype=np.bool_
        )
        n_cases = int(self.cases.sum())
        self.n_comparable = n_cases * (len(self.indices) - n_cases)

    def bootstrap(
        self, scores: NDArray[np.float64], weights: NDArray[np.int64]
    ) -> float | None:
        selected_weights = weights[self.indices]
        if (
            not selected_weights[self.cases].sum()
            or not selected_weights[~self.cases].sum()
        ):
            return None
        value = float(
            roc_auc_score(
                self.cases, scores[self.indices], sample_weight=selected_weights
            )
        )
        return value if np.isfinite(value) else None

    def evaluate(self, scores: NDArray[np.float64]) -> float:
        value = self.bootstrap(scores, np.ones(len(scores), dtype=np.int64))
        if value is None:
            raise ValueError(
                "binary_auc is undefined: both cases and controls required"
            )
        return value


def harrell_c_index(
    endpoints: tuple[Endpoint, ...] | list[Endpoint],
    scores: ArrayLike,
    tie_tolerance: float = 1e-8,
) -> float:
    """Harrell's C for onset, using scikit-survival's time- and score-tie rules.

    Incomplete, event-free, and competing-death records are right-censored.
    Occult and resolved records are excluded. Higher scores predict earlier onset.
    """
    _tolerance(tie_tolerance)
    return _HarrellMetric(tuple(endpoints), tie_tolerance).evaluate(
        _scores(scores, len(endpoints))
    )


def binary_auc(
    endpoints: tuple[Endpoint, ...] | list[Endpoint],
    scores: ArrayLike,
) -> float:
    """Exact AUC for onset before competing death within the declared horizon.

    Event-free completion and competing death are controls; incomplete,
    occult, and resolved histories are excluded, never converted to controls.
    """
    return _BinaryAUCMetric(tuple(endpoints)).evaluate(_scores(scores, len(endpoints)))


class GaussianCIndexGenerator:
    """Fit a fixed-noise conditional Gaussian score to Harrell's C-index.

    ``noise`` arguments contain final Gaussian values, not standardized values.
    Noise parameters describe the caller's draws and are validated as metadata.
    Excluded statuses, including occult disease, contain noise alone.
    For Gaussian AUC this places occult scores midway between case/control means.
    """

    identifier = "gaussian_cindex"

    def __init__(
        self,
        *,
        model_id: str,
        target: float,
        noise_mean: float = 0,
        noise_sd: float = 1,
        excluded_noise_mean: float = 0,
        excluded_noise_sd: float = 1,
        lower: float = 0,
        upper: float = 128,
        tolerance: float = 0.002,
        max_iterations: int = 64,
        width_tolerance: float = 1e-10,
        tie_tolerance: float = 1e-8,
        bootstrap_samples: int = 100,
        confidence: float = 0.95,
    ) -> None:
        if not np.isfinite(target) or not 0 <= target <= 1:
            raise ValueError("Target discrimination must be between zero and one")
        if not all(np.isfinite(x) for x in (lower, upper)) or not 0 <= lower < upper:
            raise ValueError(
                "Coefficient bracket must be finite, nonnegative, increasing"
            )
        if not np.isfinite(tolerance) or tolerance <= 0:
            raise ValueError("Fitting tolerance must be finite and positive")
        if not np.isfinite(width_tolerance) or width_tolerance <= 0:
            raise ValueError("Coefficient width tolerance must be finite and positive")
        if max_iterations < 1 or bootstrap_samples < 0:
            raise ValueError(
                "Iterations must be positive and bootstrap count nonnegative"
            )
        if not 0 < confidence < 1:
            raise ValueError("Confidence must be strictly between zero and one")
        if (
            not all(
                np.isfinite(x)
                for x in (noise_mean, noise_sd, excluded_noise_mean, excluded_noise_sd)
            )
            or min(noise_sd, excluded_noise_sd) <= 0
        ):
            raise ValueError(
                "Noise means must be finite and standard deviations positive"
            )
        _tolerance(tie_tolerance)
        self.model_id = model_id
        self.target = float(target)
        self.noise_mean = float(noise_mean)
        self.noise_sd = float(noise_sd)
        self.excluded_noise_mean = float(excluded_noise_mean)
        self.excluded_noise_sd = float(excluded_noise_sd)
        self.lower, self.upper = float(lower), float(upper)
        self.tolerance, self.width_tolerance = tolerance, width_tolerance
        self.max_iterations, self.tie_tolerance = max_iterations, tie_tolerance
        self.bootstrap_samples, self.confidence = bootstrap_samples, confidence

    def _signals(self, endpoints: tuple[Endpoint, ...]) -> NDArray[np.float64]:
        return np.asarray(
            [e.signal if e.status == "incident" else 0.0 for e in endpoints]
        )

    def _metric(
        self, endpoints: tuple[Endpoint, ...]
    ) -> _HarrellMetric | _BinaryAUCMetric:
        return _HarrellMetric(endpoints, self.tie_tolerance)

    def fit(
        self,
        endpoints: tuple[Endpoint, ...] | list[Endpoint],
        noise: ArrayLike,
    ) -> FitResult:
        """Bracketed binary search, retaining the closest evaluated coefficient.

        No noise is drawn during search. Successful termination requires the
        requested metric tolerance; small brackets alone never imply success.
        """
        records = tuple(endpoints)
        errors = _scores(noise, len(records))
        signal = self._signals(records)
        metric = self._metric(records)
        trace: list[tuple[float, float]] = []
        fingerprint = hashlib.sha256()
        fingerprint.update(repr(records).encode())
        fingerprint.update(errors.tobytes())
        fingerprint.update(repr((self.identifier, self.model_id)).encode())
        fingerprint.update(
            json.dumps(
                metric_specification(self.identifier, self.tie_tolerance),
                sort_keys=True,
            ).encode()
        )

        def result(reason: str | None, iterations: int) -> FitResult:
            if trace:
                coefficient, achieved = min(
                    trace, key=lambda point: abs(point[1] - self.target)
                )
            else:
                coefficient, achieved = self.lower, None
            success = (
                achieved is not None and abs(achieved - self.target) <= self.tolerance
            )
            return FitResult(
                self.model_id,
                self.identifier,
                coefficient,
                self.target,
                achieved,
                success,
                None if success else reason,
                tuple(trace),
                _counts(records),
                metric.n_comparable,
                iterations,
                fingerprint.hexdigest(),
            )

        if not metric.n_comparable:
            return result("undefined_metric_no_comparable_pairs", 0)
        if isinstance(metric, _HarrellMetric):
            metric.validate_signals(signal)

        def evaluate(coefficient: float) -> float:
            achieved = metric.evaluate(coefficient * signal + errors)
            trace.append((float(coefficient), achieved))
            return achieved

        lower, upper = self.lower, self.upper
        low_metric, high_metric = evaluate(lower), evaluate(upper)
        if min(abs(low_metric - self.target), abs(high_metric - self.target)) <= (
            self.tolerance
        ):
            return result(None, 0)
        if self.target < low_metric:
            return result("target_below_bracket", 0)
        if self.target > high_metric:
            return result("target_above_bracket", 0)
        for iteration in range(1, self.max_iterations + 1):
            if upper - lower <= self.width_tolerance:
                return result(
                    "coefficient_width_exhausted_without_target_tolerance",
                    iteration - 1,
                )
            midpoint = (lower + upper) / 2
            achieved = evaluate(midpoint)
            if abs(achieved - self.target) <= self.tolerance:
                return result(None, iteration)
            if achieved < self.target:
                lower = midpoint
            else:
                upper = midpoint
        return result("max_iterations_without_target_tolerance", self.max_iterations)

    def predict(
        self,
        endpoints: tuple[Endpoint, ...] | list[Endpoint],
        noise: ArrayLike,
        fit: PreparedFit,
    ) -> NDArray[np.float64]:
        if fit.model_id != self.model_id or fit.generator != self.identifier:
            raise ValueError("Fitted model identity does not match this generator")
        if fit.target != self.target:
            raise ValueError("Fitted target does not match this generator")
        if not fit.success:
            raise ValueError(f"Cannot predict using unsuccessful fit: {fit.reason}")
        if fit.coefficient is None:
            raise ValueError("Gaussian prediction requires a coefficient")
        return self._signals(tuple(endpoints)) * fit.coefficient + _scores(
            noise, len(endpoints)
        )

    def validate(
        self,
        endpoints: tuple[Endpoint, ...] | list[Endpoint],
        noise: ArrayLike,
        fit: PreparedFit,
        *,
        rng: np.random.Generator | None = None,
    ) -> ValidationResult:
        """Independent discrimination and patient-bootstrap uncertainty, no refit.

        A deterministic diagnostic-only random stream is used when omitted.
        Bootstrap uncertainty describes sample precision, not target attainment.
        """
        records = tuple(endpoints)
        scores = self.predict(records, noise, fit)
        return validate_scores(
            self.model_id,
            self.identifier,
            records,
            scores,
            coefficient=fit.coefficient,
            target=self.target,
            tie_tolerance=self.tie_tolerance,
            bootstrap_samples=self.bootstrap_samples,
            confidence=self.confidence,
            rng=rng,
        )


DIAGNOSTIC_BOOTSTRAP_NAMESPACE = "diagnostic-bootstrap-v1"


def validate_scores(
    model_id: str,
    generator: str,
    records: tuple[Endpoint, ...],
    scores: NDArray[np.float64],
    *,
    coefficient: float | None,
    target: float | None,
    tie_tolerance: float,
    bootstrap_samples: int,
    confidence: float,
    rng: np.random.Generator | None = None,
) -> ValidationResult:
    """Measure frozen scores with the shared patient-bootstrap contract."""
    metric_specification(generator, tie_tolerance)  # Reject unknown generators.
    metric = (
        _HarrellMetric(records, tie_tolerance)
        if generator == "gaussian_cindex"
        else _BinaryAUCMetric(records)
    )
    achieved = metric.evaluate(scores) if metric.n_comparable else None
    reason = None if achieved is not None else "undefined_metric_no_comparable_pairs"
    samples: list[float] = []
    if achieved is not None and bootstrap_samples:
        if rng is None:
            seed = int.from_bytes(
                hashlib.sha256(
                    f"{DIAGNOSTIC_BOOTSTRAP_NAMESPACE}:{model_id}:{generator}".encode()
                ).digest()[:16],
                "little",
            )
            rng = np.random.default_rng(seed)
        probabilities = np.full(len(records), 1.0 / len(records))
        for _ in range(bootstrap_samples):
            weights = rng.multinomial(len(records), probabilities)
            sampled = metric.bootstrap(scores, weights)
            if sampled is not None:
                samples.append(sampled)
    interval = None
    if len(samples) >= 2:
        alpha = (1 - confidence) / 2
        limits = np.quantile(samples, [alpha, 1 - alpha])
        interval = (float(limits[0]), float(limits[1]))
    return ValidationResult(
        model_id,
        generator,
        coefficient,
        target,
        achieved,
        achieved is not None,
        reason,
        _counts(records),
        metric.n_comparable,
        interval,
        confidence,
        bootstrap_samples,
        len(samples),
    )


class GaussianAUCGenerator(GaussianCIndexGenerator):
    """Binary generator with conditional means +b/2 (case), -b/2 (control)."""

    identifier = "gaussian_auc"

    def __init__(
        self,
        *,
        model_id: str,
        target: float,
        noise_mean: float = 0,
        noise_sd: float = 1,
        excluded_noise_mean: float = 0,
        excluded_noise_sd: float = 1,
        lower: float = 0,
        upper: float = 128,
        tolerance: float = 0.002,
        max_iterations: int = 64,
        width_tolerance: float = 1e-10,
        bootstrap_samples: int = 100,
        confidence: float = 0.95,
        construction: str = "analytic",
        specification: AUCDefinition | None = None,
        defaults: AUCDefaults | None = None,
    ) -> None:
        if construction != "analytic":
            raise ValueError(
                "Supplied AUC uses analytic construction; sample-based fitting is not supported"
            )
        self.construction = construction
        self.specification = specification
        self.defaults = defaults
        super().__init__(
            model_id=model_id,
            target=target,
            noise_mean=noise_mean,
            noise_sd=noise_sd,
            excluded_noise_mean=excluded_noise_mean,
            excluded_noise_sd=excluded_noise_sd,
            lower=lower,
            upper=upper,
            tolerance=tolerance,
            max_iterations=max_iterations,
            width_tolerance=width_tolerance,
            tie_tolerance=0.0,
            bootstrap_samples=bootstrap_samples,
            confidence=confidence,
        )

    def construct(self) -> FitResult:
        return self.fit((), np.empty(0))

    def fit(
        self, endpoints: tuple[Endpoint, ...] | list[Endpoint], noise: ArrayLike
    ) -> FitResult:
        fit = self._fit_equal(endpoints, noise)
        if self.specification is not None and self.defaults is not None and fit.success:
            law = construct_law(self.specification, self.defaults, self.noise_sd)
            return replace(fit, law=law)
        return fit

    def predict(
        self,
        endpoints: tuple[Endpoint, ...] | list[Endpoint],
        noise: ArrayLike,
        fit: PreparedFit,
    ) -> NDArray[np.float64]:
        if self.specification is not None and (
            fit.law is None or not fit.law.matches(self.specification)
        ):
            raise ValueError("Prepared AUC family does not match the selected model")
        scores = super().predict(endpoints, noise, fit)
        if fit.law is not None and fit.law.case_weight not in (None, 0.5):
            occult = np.asarray([e.status == "occult" for e in endpoints], dtype=bool)
            assert fit.law.case_weight is not None and fit.coefficient is not None
            scores[occult] += (fit.law.case_weight - 0.5) * fit.coefficient
        return scores

    def _fit_equal(
        self, endpoints: tuple[Endpoint, ...] | list[Endpoint], noise: ArrayLike
    ) -> FitResult:
        if not 0 < self.target < 1:
            raise ValueError(
                "Analytic Gaussian AUC must be strictly between zero and one"
            )
        records = tuple(endpoints)
        errors = _scores(noise, len(records))
        coefficient = float(np.sqrt(2) * self.noise_sd * ndtri(self.target))
        metric = self._metric(records)
        achieved = (
            metric.evaluate(coefficient * self._signals(records) + errors)
            if metric.n_comparable
            else None
        )
        fingerprint = hashlib.sha256(
            repr(
                (self.identifier, self.model_id, "analytic", self.target, self.noise_sd)
            ).encode()
        ).hexdigest()
        return FitResult(
            self.model_id,
            self.identifier,
            coefficient,
            self.target,
            achieved,
            True,
            None,
            (),
            _counts(records),
            metric.n_comparable,
            0,
            fingerprint,
        )

    def _signals(self, endpoints: tuple[Endpoint, ...]) -> NDArray[np.float64]:
        return np.asarray(
            [
                0.5
                if e.status == "incident"
                else -0.5
                if e.status in {"event_free", "competing_death"}
                else 0.0
                for e in endpoints
            ]
        )

    def _metric(self, endpoints: tuple[Endpoint, ...]) -> _BinaryAUCMetric:
        return _BinaryAUCMetric(endpoints)


class FamilyAUCGenerator:
    """Population construction for an AUC family with fixed shape assumptions."""

    identifier = "parametric_auc"
    construction = "analytic"
    tie_tolerance = 0.0

    def __init__(
        self,
        model_id: str,
        spec: AUCDefinition,
        defaults: AUCDefaults,
        noise_mean: float,
        noise_sd: float,
        bootstrap_samples: int,
        confidence: float,
    ) -> None:
        self.model_id, self.spec, self.defaults = model_id, spec, defaults
        self.noise_mean, self.noise_sd = noise_mean, noise_sd
        self.bootstrap_samples, self.confidence = bootstrap_samples, confidence

    def construct(self) -> FitResult[None]:
        return self.fit((), np.empty(0))

    def fit(self, endpoints: tuple[Endpoint, ...], noise: ArrayLike) -> FitResult[None]:
        metric = _BinaryAUCMetric(endpoints)
        try:
            law = construct_law(self.spec, self.defaults, self.noise_sd)
            reason, iterations = None, law.iterations
        except PopulationInversionError as exc:
            law, reason, iterations = None, str(exc), exc.iterations
        identity = (
            self.model_id,
            self.spec.target,
            self.spec.roc_family,
            self.spec.occult_scores,
            self.noise_sd,
            law,
            reason,
        )
        state = FitResult(
            model_id=self.model_id,
            generator=self.identifier,
            coefficient=None,
            target=self.spec.target,
            achieved=None,
            success=law is not None,
            reason=reason,
            trace=(),
            sample_counts=_counts(endpoints),
            n_comparable=metric.n_comparable,
            iterations=iterations,
            calibration_fingerprint=hashlib.sha256(repr(identity).encode()).hexdigest(),
            law=law,
        )
        if law is None:
            return state
        scores = self.predict(endpoints, noise, state)
        return replace(
            state, achieved=metric.evaluate(scores) if metric.n_comparable else None
        )

    def predict(
        self, endpoints: tuple[Endpoint, ...], noise: ArrayLike, fit: PreparedFit
    ) -> NDArray[np.float64]:
        law = fit.law
        if (
            law is None
            or fit.model_id != self.model_id
            or fit.generator != self.identifier
            or fit.target != self.spec.target
            or not law.matches(self.spec)
        ):
            raise ValueError("Prepared AUC family does not match the selected model")
        errors = _scores(noise, len(endpoints))
        scores = errors.copy()
        statuses = np.asarray([e.status for e in endpoints], dtype=str)
        control = np.isin(statuses, ["event_free", "competing_death"])
        case = statuses == "incident"
        occult = statuses == "occult"
        offset = law.reference_separation / 2
        scores[control] -= offset
        if law.case_weight == 0:
            scores[occult] = errors[occult] - offset
        selected = case | (occult & (law.case_weight not in (None, 0)))
        if selected.any():
            z = (errors[selected] - self.noise_mean) / self.noise_sd
            control_scores = errors[selected] - offset
            case_scores = self.noise_mean - offset + self.noise_sd * law.case_z(z)
            scores[selected] = case_scores
            # A continuous native case law must preserve the ordering of distinct draws.
            _, indices = np.unique(errors[selected], return_index=True)
            if np.any(np.diff(case_scores[indices]) <= 0):
                raise ValueError(f"{law.kind} case scores collapse at native precision")
            if law.case_weight not in (None, 0, 1):
                w = law.case_weight
                assert w is not None
                matched = occult[selected]
                scores[occult] = (1 - w) * control_scores[matched] + w * case_scores[
                    matched
                ]
        return _scores(scores, len(scores))

    def validate(
        self, endpoints: tuple[Endpoint, ...], noise: ArrayLike, fit: PreparedFit
    ) -> ValidationResult:
        return validate_scores(
            self.model_id,
            self.identifier,
            endpoints,
            self.predict(endpoints, noise, fit),
            coefficient=None,
            target=self.spec.target,
            tie_tolerance=0.0,
            bootstrap_samples=self.bootstrap_samples,
            confidence=self.confidence,
        )


def empirical_roc_points(
    model_id: str,
    scores: NDArray[np.float64],
    cases: NDArray[np.bool_],
    controls: NDArray[np.bool_],
) -> list[dict]:
    empirical = []
    if cases.any() and controls.any():
        fprs, tprs, thresholds = roc_curve(
            cases[cases | controls], scores[cases | controls], drop_intermediate=False
        )
        empirical = [
            {
                "model_id": model_id,
                "point_index": j,
                "fpr": float(f),
                "tpr": float(t),
                "threshold": float(s) if np.isfinite(s) else None,
            }
            for j, (f, t, s) in enumerate(zip(fprs, tprs, thresholds, strict=True))
        ]
    return empirical


def family_diagnostics(
    model_id: str,
    law: AUCLaw,
    statuses: list[str],
    scores: NDArray[np.float64],
    noise_mean: float,
    noise_sd: float,
) -> dict:
    """Population and independent rates at shared native thresholds, including both tails."""
    status = np.asarray(statuses)
    cases = status == "incident"
    controls = np.isin(status, ["event_free", "competing_death"])
    grid = np.unique(
        np.r_[np.linspace(0, 1, 101), 0.001, 0.005, 0.025, 0.975, 0.995, 0.999]
    )
    thresholds = noise_mean - law.reference_separation / 2 - noise_sd * ndtri(grid)
    case_scores, control_scores = np.sort(scores[cases]), np.sort(scores[controls])

    def rates(values):
        if len(values):
            return (
                len(values) - np.searchsorted(values, thresholds, side="left")
            ) / len(values)
        return [None] * len(grid)

    points = [
        {
            "model_id": model_id,
            "roc_family": law.kind,
            "point_index": i,
            "fpr": fpr,
            "tpr": tpr,
            "threshold": threshold if np.isfinite(threshold) else None,
            "observed_fpr": ofpr,
            "observed_tpr": otpr,
            "n_cases": len(case_scores),
            "n_controls": len(control_scores),
        }
        for i, (fpr, tpr, threshold, ofpr, otpr) in enumerate(
            zip(
                grid,
                law.tpr(grid),
                thresholds,
                rates(control_scores),
                rates(case_scores),
                strict=True,
            )
        )
    ]
    return {
        "operating_points": points,
        "empirical": empirical_roc_points(model_id, scores, cases, controls),
    }
