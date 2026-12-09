"""Outcome-conditional sampling from observed score-frequency distributions."""

from __future__ import annotations

import csv
import hashlib
import io
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray

from riskonomix.config import EmpiricalDefinition
from riskonomix.prediction import (
    AUC_ELIGIBLE,
    Endpoint,
    ValidationResult,
    _BinaryAUCMetric,
    _counts,
    _scores,
    validate_scores,
)


@dataclass(frozen=True)
class EmpiricalInput:
    cases: tuple[tuple[float, int], ...]
    controls: tuple[tuple[float, int], ...]
    source_sha256: str
    theoretical_auc: float
    covariates: tuple[tuple[str, float, float, str, int], ...] = ()

    @property
    def fingerprint(self) -> str:
        return self.source_sha256


def validate_empirical_file(content: bytes) -> EmpiricalInput:
    """Validate the supplied CSV independently of a chosen sampling policy."""
    return _load_empirical_bytes(content)


def load_empirical(
    definition: EmpiricalDefinition, content: bytes | None = None
) -> EmpiricalInput:
    content = Path(definition.scores_path).read_bytes() if content is None else content
    result = _load_empirical_bytes(content)
    if bool(result.covariates) != (definition.sampling == "age_density"):
        raise ValueError(
            "Empirical input columns do not match the configured sampling method"
        )
    return result


@lru_cache(maxsize=16)
def _load_empirical_bytes(content: bytes) -> EmpiricalInput:
    # Reading bytes on every call detects edits even when timestamps are preserved.
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
    fieldnames = [name.strip() for name in reader.fieldnames or []]
    conditioned = fieldnames == ["outcome", "score", "age", "density", "count"]
    if not conditioned and fieldnames != ["outcome", "score", "count"]:
        raise ValueError(
            "Empirical scores require the header outcome,score,count "
            "(or outcome,score,age,density,count for age/density sampling), "
            "in that order"
        )
    reader.fieldnames = fieldnames
    groups: dict[str, dict[float, int]] = {"case": {}, "control": {}}
    covariates = []
    seen = set()
    for line, row in enumerate(reader, 2):
        if None in row or any(value is None for value in row.values()):
            raise ValueError(
                f"Empirical scores row {line}: expected exactly "
                f"{len(fieldnames)} columns ({','.join(fieldnames)})"
            )
        if row["outcome"] not in groups:
            raise ValueError(
                f"Empirical scores row {line}: outcome must be case or control"
            )
        try:
            score, count = float(row["score"]), int(row["count"])
        except ValueError as exc:
            raise ValueError(
                f"Empirical scores row {line}: score must be a number and "
                "count a whole number"
            ) from exc
        if not np.isfinite(score) or not 0 <= score <= 1 or count <= 0:
            raise ValueError(
                f"Empirical scores row {line}: scores must be in [0,1] "
                "with positive integer counts"
            )
        group = groups[row["outcome"]]
        if conditioned:
            try:
                age = float(row["age"])
            except ValueError as exc:
                raise ValueError(
                    f"Empirical scores row {line}: age must be a number"
                ) from exc
            density = row["density"]
            if (
                not np.isfinite(age)
                or age < 18
                or density not in "ABCD"
                or len(density) != 1
            ):
                raise ValueError(
                    f"Empirical scores row {line}: covariates require finite "
                    "adult ages and density A–D"
                )
            identity = (row["outcome"], score, age, density)
            if identity in seen:
                raise ValueError(
                    f"Empirical scores row {line}: duplicate covariate row; "
                    "aggregate counts"
                )
            seen.add(identity)
            covariates.append((*identity, count))
        if not conditioned and score in group:
            raise ValueError(
                f"Empirical scores row {line}: duplicate outcome/score row; "
                "aggregate its counts"
            )
        group[score] = group.get(score, 0) + count
    if not all(groups.values()):
        raise ValueError("Empirical scores require cases and controls")
    cases, controls = (
        tuple(sorted(groups["case"].items())),
        tuple(sorted(groups["control"].items())),
    )
    n_cases, n_controls = sum(n for _, n in cases), sum(n for _, n in controls)
    below = 0
    numerator = 0.0
    for score in sorted(groups["case"].keys() | groups["control"].keys()):
        case_count, control_count = (
            groups["case"].get(score, 0),
            groups["control"].get(score, 0),
        )
        numerator += case_count * (below + control_count / 2)
        below += control_count
    return EmpiricalInput(
        cases,
        controls,
        hashlib.sha256(content).hexdigest(),
        numerator / (n_cases * n_controls),
        tuple(sorted(covariates)),
    )


@dataclass(frozen=True)
class EmpiricalConstruction:
    model_id: str
    generator: str
    cases: tuple[tuple[float, int], ...]
    controls: tuple[tuple[float, int], ...]
    input_fingerprint: str
    theoretical_auc: float

    covariates: tuple[tuple[str, float, float, str, int], ...] = ()
    age_bandwidth_years: float | None = None

    def rates(self, threshold: float) -> tuple[float, float]:
        """Return P(score >= threshold) for controls and cases."""
        rates = [
            sum(n for score, n in group if score >= threshold)
            / sum(n for _, n in group)
            for group in (self.controls, self.cases)
        ]
        return rates[0], rates[1]


def construction_from_dict(value: dict[str, Any]) -> EmpiricalConstruction:
    return EmpiricalConstruction(
        model_id=value["model_id"],
        generator=value["generator"],
        cases=tuple((float(score), int(count)) for score, count in value["cases"]),
        controls=tuple(
            (float(score), int(count)) for score, count in value["controls"]
        ),
        input_fingerprint=value["input_fingerprint"],
        theoretical_auc=float(value["theoretical_auc"]),
        covariates=tuple(
            (str(o), float(s), float(a), str(d), int(n))
            for o, s, a, d, n in value.get("covariates", ())
        ),
        age_bandwidth_years=value.get("age_bandwidth_years"),
    )


def _quantile(support: tuple[tuple[float, int], ...], u: NDArray) -> NDArray:
    values, counts = np.asarray(support, dtype=float).T
    cumulative = np.cumsum(counts) / np.sum(counts)
    cumulative[-1] = 1.0
    return values[np.searchsorted(cumulative, u, side="left")]


def conditional_distribution(construction, outcome: str, age: float, density: str):
    """Exact exam-frequency weighted distribution, stabilized in log space.

    ESS counts individual source exams, not compressed CSV rows. Subtracting the
    largest log weight prevents underflow during extrapolation without changing
    the normalized Gaussian-kernel probabilities.
    """
    rows = [r for r in construction.covariates if r[0] == outcome and r[3] == density]
    if not rows:
        raise ValueError(f"Empty required empirical group: {outcome}/{density}")
    bandwidth = construction.age_bandwidth_years
    if bandwidth is None or not np.isfinite(age):
        raise ValueError("Conditional sampling requires a finite age and bandwidth")
    scores, ages, counts = np.asarray([(r[1], r[2], r[4]) for r in rows]).T
    log_weights = -0.5 * ((ages - age) / bandwidth) ** 2
    weights = np.exp(log_weights - np.max(log_weights))
    total = np.sum(counts * weights)
    probabilities = counts * weights / total
    order = np.argsort(scores, kind="stable")
    return (
        scores[order],
        probabilities[order],
        {
            "outcome": outcome,
            "age": float(age),
            "density": density,
            "source_count": int(counts.sum()),
            "source_records": len(rows),
            "age_min": float(ages.min()),
            "age_max": float(ages.max()),
            "weighted_age": float(np.sum(probabilities * ages)),
            "effective_sample_size": float(total**2 / np.sum(counts * weights**2)),
            "extrapolation": bool(age < ages.min() or age > ages.max()),
        },
    )


def conditional_predict(endpoints, u, construction, ages, densities):
    n = len(endpoints)
    if ages is None or densities is None:
        raise ValueError("Conditional empirical prediction requires ages and densities")
    age = _scores(ages, n)
    density = np.asarray(densities)
    if density.shape != (n,) or not np.isin(density, list("ABCD")).all():
        raise ValueError("Conditional empirical prediction requires density A–D")
    groups = {}
    for i, endpoint in enumerate(endpoints):
        outcome = (
            ("case" if endpoint.status == "incident" else "control")
            if endpoint.status in AUC_ELIGIBLE
            else "mixture"
        )
        groups.setdefault((outcome, float(age[i]), str(density[i])), []).append(i)
    scores = np.empty(n)
    for (outcome, a, d), indices in groups.items():
        classes = ("case", "control") if outcome == "mixture" else (outcome,)
        distributions = [
            conditional_distribution(construction, c, a, d) for c in classes
        ]
        values = np.concatenate([item[0] for item in distributions])
        probability = np.concatenate([item[1] / len(classes) for item in distributions])
        order = np.argsort(values, kind="stable")
        cumulative = np.cumsum(probability[order])
        cumulative[-1] = 1.0
        scores[indices] = values[order][
            np.searchsorted(cumulative, u[indices], side="left")
        ]
    return scores


def sampling_support(construction, endpoints, ages, densities):
    groups = {}
    for e, age, density in zip(endpoints, ages, densities, strict=True):
        classes = (
            (("case",) if e.status == "incident" else ("control",))
            if e.status in AUC_ELIGIBLE
            else ("case", "control")
        )
        for outcome in classes:
            key = (outcome, float(age), str(density))
            groups[key] = groups.get(key, 0) + 1
    return [
        dict(conditional_distribution(construction, *key)[2], sampled_women=count)
        for key, count in sorted(groups.items())
    ]


def conditional_rates(construction, threshold, predictions):
    rates = []
    for outcome, statuses in (
        ("control", ["event_free", "competing_death"]),
        ("case", ["incident"]),
    ):
        import polars as pl

        selected = predictions.filter(pl.col("endpoint_status").is_in(statuses))
        numerator = 0.0
        for (age, density), group in selected.group_by(
            "scoring_age", "scoring_density"
        ):
            scores, probabilities, _ = conditional_distribution(
                construction, outcome, age, density
            )
            numerator += len(group) * float(probabilities[scores >= threshold].sum())
        rates.append(numerator / len(selected) if len(selected) else None)
    return tuple(rates)


class EmpiricalGenerator:
    identifier = "empirical_scores"

    def __init__(
        self,
        *,
        model_id: str,
        bootstrap_samples: int,
        confidence: float,
        tie_tolerance: float,
        age_bandwidth_years: float | None = None,
    ) -> None:
        self.age_bandwidth_years = age_bandwidth_years
        self.model_id = model_id
        self.bootstrap_samples = bootstrap_samples
        self.confidence = confidence
        self.tie_tolerance = tie_tolerance

    def construct(self, source: EmpiricalInput) -> EmpiricalConstruction:
        return EmpiricalConstruction(
            self.model_id,
            self.identifier,
            source.cases,
            source.controls,
            source.fingerprint,
            source.theoretical_auc,
            source.covariates,
            self.age_bandwidth_years,
        )

    def predict(
        self,
        endpoints: tuple[Endpoint, ...],
        percentiles: ArrayLike,
        construction: EmpiricalConstruction,
        *,
        ages: ArrayLike | None = None,
        densities: ArrayLike | None = None,
    ) -> NDArray[np.float64]:
        if (
            construction.model_id != self.model_id
            or construction.generator != self.identifier
        ):
            raise ValueError("Empirical construction identity does not match generator")
        u = _scores(percentiles, len(endpoints))
        if np.any((u < 0) | (u > 1)):
            raise ValueError("Empirical percentiles must be within [0,1]")
        if construction.covariates:
            return conditional_predict(endpoints, u, construction, ages, densities)
        scores = np.empty(len(endpoints))
        for case, support in (
            (False, construction.controls),
            (True, construction.cases),
        ):
            indices = [
                i
                for i, e in enumerate(endpoints)
                if e.status in AUC_ELIGIBLE and (e.status == "incident") == case
            ]
            scores[indices] = _quantile(support, u[indices])
        excluded = [i for i, e in enumerate(endpoints) if e.status not in AUC_ELIGIBLE]
        # The quantile of the equal class mixture preserves score order under coupling.
        mixture: dict[float, float] = {}
        for support in (construction.controls, construction.cases):
            total = sum(n for _, n in support)
            for value, count in support:
                mixture[value] = mixture.get(value, 0.0) + count / (2 * total)
        support = np.asarray(sorted(mixture.items()))
        cumulative = np.cumsum(support[:, 1])
        cumulative[-1] = 1.0
        scores[excluded] = support[
            np.searchsorted(cumulative, u[excluded], side="left"), 0
        ]
        return scores

    def validate(
        self,
        endpoints: tuple[Endpoint, ...],
        percentiles: ArrayLike,
        construction: EmpiricalConstruction,
        *,
        ages: ArrayLike | None = None,
        densities: ArrayLike | None = None,
    ) -> ValidationResult:
        return validate_scores(
            self.model_id,
            self.identifier,
            endpoints,
            self.predict(
                endpoints, percentiles, construction, ages=ages, densities=densities
            ),
            coefficient=None,
            target=None,
            tie_tolerance=self.tie_tolerance,
            bootstrap_samples=self.bootstrap_samples,
            confidence=self.confidence,
        )


def calibration_record(
    construction: EmpiricalConstruction,
    endpoints: tuple[Endpoint, ...],
    scores: NDArray,
) -> dict[str, Any]:
    metric = _BinaryAUCMetric(endpoints)
    return {
        "model_id": construction.model_id,
        "generator": construction.generator,
        "preparation_kind": "construction",
        "coefficient": None,
        "target": None,
        "achieved": metric.evaluate(scores) if metric.n_comparable else None,
        "theoretical_auc": construction.theoretical_auc,
        "success": True,
        "reason": None,
        "trace": [],
        "iterations": 0,
        "sample_counts": dict(_counts(endpoints)),
        "n_comparable": metric.n_comparable,
        "calibration_fingerprint": construction.input_fingerprint,
    }


def input_metadata(
    source: EmpiricalInput, definition: EmpiricalDefinition
) -> dict[str, Any]:
    return {
        "source_sha256": source.source_sha256,
        "fingerprint": source.fingerprint,
        "theoretical_auc": source.theoretical_auc,
        "case_count": sum(n for _, n in source.cases),
        "control_count": sum(n for _, n in source.controls),
        "excluded_status_law": "equal_case_control_mixture",
        "definition": definition.model_dump(mode="json"),
        "discrimination_interpretation": "pooled source AUC; covariate-conditioned achieved AUC is measured separately"
        if source.covariates
        else "pooled source AUC",
        "support": {"cases": len(source.cases), "controls": len(source.controls)},
    }
