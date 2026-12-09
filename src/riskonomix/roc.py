"""A supplied ROC path defines continuous conditional ranking-score laws.

No source prevalence, original thresholds, fitting search, or cohort reranking
enters this construction. Patient random percentiles are supplied by the caller.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from dataclasses import asdict, dataclass
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray

from riskonomix.config import ROCDefinition
from riskonomix.prediction import (
    AUC_ELIGIBLE,
    Endpoint,
    ValidationResult,
    _BinaryAUCMetric,
    _counts,
    _scores,
    empirical_roc_points,
    harrell_c_index,
    validate_scores,
)


@dataclass(frozen=True)
class ROCCurve:
    vertices: tuple[tuple[float, float], ...]

    def __post_init__(self) -> None:
        if any(len(row) != 2 for row in self.vertices):
            raise ValueError("ROC vertices require exactly FPR and TPR")
        object.__setattr__(
            self, "vertices", tuple((float(x), float(y)) for x, y in self.vertices)
        )
        if (
            len(self.vertices) < 2
            or self.vertices[0] != (0.0, 0.0)
            or self.vertices[-1] != (1.0, 1.0)
        ):
            raise ValueError(
                "ROC requires a complete path from (0,0) to (1,1); supply the missing endpoints explicitly"
            )
        if any(
            not np.isfinite(v) or not 0 <= v <= 1 for row in self.vertices for v in row
        ):
            raise ValueError(
                "ROC coordinates must be finite proportions in [0,1], not percentages; no clipping is performed"
            )
        for left, right in zip(self.vertices, self.vertices[1:], strict=False):
            if right[0] < left[0] or right[1] < left[1] or right == left:
                raise ValueError(
                    "ROC path must be ordered and nondecreasing in both coordinates with distinct adjacent vertices"
                )
            if 1 - sum(left) / 2 <= 1 - sum(right) / 2:
                raise ValueError(
                    "ROC segment is too small to represent its score interval in float64"
                )

    @property
    def boundaries(self) -> tuple[float, ...]:
        return tuple(1 - (x + y) / 2 for x, y in self.vertices)

    @property
    def auc(self) -> float:
        return float(
            sum(
                (x1 - x0) * (y0 + y1) / 2
                for (x0, y0), (x1, y1) in zip(
                    self.vertices, self.vertices[1:], strict=False
                )
            )
        )

    def intervals(self) -> tuple[tuple[float, float, float, float], ...]:
        bounds = self.boundaries
        return tuple(
            (bounds[j + 1], bounds[j], b[0] - a[0], b[1] - a[1])
            for j, (a, b) in enumerate(
                zip(self.vertices, self.vertices[1:], strict=False)
            )
        )

    def quantile(self, percentiles: ArrayLike, *, case: bool) -> NDArray[np.float64]:
        u = np.asarray(percentiles, dtype=float)
        if not np.all(np.isfinite(u)) or np.any((u < 0) | (u > 1)):
            raise ValueError("ROC percentiles must be finite and within [0,1]")
        intervals = np.asarray(
            [row for row in reversed(self.intervals()) if row[3 if case else 2] > 0]
        )
        masses = intervals[:, 3 if case else 2]
        cumulative = np.cumsum(masses)
        cumulative[-1] = 1.0  # Masses telescope to one; contain accumulation roundoff.
        prior = np.concatenate(([0.0], cumulative[:-1]))
        index = np.searchsorted(cumulative, u, side="left")
        fraction = np.clip((u - prior[index]) / masses[index], 0.0, 1.0)
        scores = intervals[index, 0] + fraction * (
            intervals[index, 1] - intervals[index, 0]
        )
        return np.asarray(np.where(u == 1, intervals[-1, 1], scores), dtype=float)

    @cached_property
    def _rate_knots(self) -> tuple[NDArray, NDArray, NDArray]:
        values = np.asarray(self.vertices[::-1], dtype=float)
        thresholds = np.asarray(self.boundaries[::-1], dtype=float)
        values.flags.writeable = thresholds.flags.writeable = False
        return thresholds, values[:, 0], values[:, 1]

    def rates(
        self, thresholds: ArrayLike
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """Exact P(score > threshold) using the piecewise-linear native path."""
        values = np.asarray(thresholds, dtype=float)
        knots, fpr, tpr = self._rate_knots
        return np.interp(values, knots, fpr, left=1, right=0), np.interp(
            values, knots, tpr, left=1, right=0
        )


@dataclass(frozen=True, slots=True)
class ROCInput:
    curve: ROCCurve
    source_sha256: str
    original_bytes: bytes
    removed_rows: tuple[int, ...]
    warnings: tuple[str, ...]
    fingerprint: str
    transformation: ROCTransformation | None = None


@dataclass(frozen=True, slots=True)
class ROCTransformation:
    original_vertices: tuple[tuple[float, float], ...]
    original_auc: float
    requested_auc: float
    achieved_auc: float
    exponent: float
    source_sha256: str
    method: str = "segment_midpoints_then_fpr_power_tpr_complement_power"
    interpretation: str = "hypothetical scenario; source-reported evidence unchanged"


def derive_roc(curve: ROCCurve, target: float) -> tuple[ROCCurve, float]:
    """Deterministic log-scale bisection; never clip, smooth or round vertices."""
    if not math.isfinite(target) or not 0 <= target <= 1:
        raise ValueError("Requested ROC AUC is outside [0,1]")
    if target == curve.auc:
        return curve, 1.0
    points = [curve.vertices[0]]
    for a, b in zip(curve.vertices, curve.vertices[1:], strict=False):
        points.extend([((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), b])

    def transformed(p: float) -> tuple[tuple[float, float], ...]:
        return tuple(
            (x**p, -math.expm1(p * math.log1p(-y)) if y < 1 else 1.0) for x, y in points
        )

    def area(vertices: tuple[tuple[float, float], ...]) -> float:
        return sum(
            (b[0] - a[0]) * (a[1] + b[1]) / 2
            for a, b in zip(vertices, vertices[1:], strict=False)
        )

    lower, upper = -math.log(64), math.log(64)
    if not area(transformed(1 / 64)) <= target <= area(transformed(64)):
        raise ValueError("Requested ROC AUC is unreachable over p in [1/64,64]")
    for _ in range(80):
        middle = (lower + upper) / 2
        p = math.exp(middle)
        vertices = transformed(p)
        achieved = area(vertices)
        if abs(achieved - target) <= 1e-8:
            # Includes step paths and representability checks of the existing generator.
            return ROCCurve(vertices), p
        if achieved < target:
            lower = middle
        else:
            upper = middle
    raise ValueError("Requested ROC AUC is unreachable within 1e-8")


def curve_csv(curve: ROCCurve) -> str:
    return "fpr,tpr\n" + "".join(f"{x!r},{y!r}\n" for x, y in curve.vertices)


def load_roc(
    spec: ROCDefinition, endpoint: str, content: bytes | None = None
) -> ROCInput:
    """Read/validate a selected input, preserving original bytes and row order."""
    if content is None:
        content = Path(spec.curve_path).read_bytes()
    return _load_roc_bytes(spec, endpoint, content)


@lru_cache(maxsize=16)
def _load_roc_bytes(spec: ROCDefinition, endpoint: str, content: bytes) -> ROCInput:
    # Cache parsed immutable content, never filesystem freshness.
    reader = csv.reader(io.StringIO(content.decode("utf-8-sig")), strict=True)
    if [cell.strip() for cell in next(reader, None) or []] != ["fpr", "tpr"]:
        raise ValueError(
            "ROC CSV requires exactly the header fpr,tpr (proportions; convert specificity explicitly)"
        )
    points: list[tuple[float, float]] = []
    removed = []
    for line, row in enumerate(reader, 2):
        if len(row) != 2:
            raise ValueError(f"ROC CSV row {line}: expected exactly two coordinates")
        try:
            point = (float(row[0]), float(row[1]))
        except ValueError as exc:
            raise ValueError(
                f"ROC CSV row {line}: coordinates must be numeric proportions"
            ) from exc
        if not all(np.isfinite(v) and 0 <= v <= 1 for v in point):
            raise ValueError(
                f"ROC CSV row {line}: finite proportions in [0,1] required; correct roundoff/units explicitly"
            )
        if points and point == points[-1]:
            removed.append(line)
        else:
            points.append(point)
    curve = ROCCurve(tuple(points))
    warnings = []
    if len(points) <= spec.sparse_warning_vertices:
        warnings.append(
            f"Sparse ROC: {len(points)} vertices; linear interpolation is a coarse modelling assumption."
        )
    if curve.auc < 0.5:
        warnings.append("Below-chance ROC retained without flipping or smoothing.")
    for key, value in spec.source.model_dump().items():
        if value == "unknown":
            warnings.append(
                f"Unknown source {key}; applying Riskonomix's convention is an unverified transport assumption."
            )
    issues = spec.transport_issues(endpoint)
    if issues:
        if not spec.acknowledge_transport:
            raise ValueError(
                f"Unacknowledged ROC transport mismatch: {'; '.join(issues)}"
            )
        warnings.append(
            f"Acknowledged transport: {'; '.join(issues)}. {spec.transport_rationale}"
        )
    published = spec.source.published_auc
    if (
        published is not None
        and abs(published - curve.auc) > spec.published_auc_tolerance
    ):
        explanation = f"Published AUC {published:g} differs from path AUC {curve.auc:g} by more than {spec.published_auc_tolerance:g}"
        if not spec.acknowledge_auc_discrepancy:
            raise ValueError(
                explanation
                + "; acknowledge the discrepancy with a rationale to use the unchanged curve"
            )
        warnings.append(
            explanation + f"; acknowledged: {spec.auc_discrepancy_rationale}"
        )
    sha = hashlib.sha256(content).hexdigest()
    transformation = None
    if spec.variant is not None:
        if spec.variant.source_sha256 != sha:
            raise ValueError("Derived ROC original source hash changed")
        original = curve
        curve, exponent = derive_roc(curve, spec.variant.requested_auc)
        if curve != original:
            transformation = ROCTransformation(
                original.vertices,
                original.auc,
                spec.variant.requested_auc,
                curve.auc,
                exponent,
                sha,
            )
            warnings.append(
                "Hypothetical ROC scenario; source-reported evidence is unchanged."
            )
    meaning = spec.model_dump(
        mode="json", exclude={"curve_path", "label", "score_scale"}
    )
    fingerprint = hashlib.sha256(
        json.dumps(
            [sha, curve.vertices, meaning, endpoint], sort_keys=True, allow_nan=False
        ).encode()
    ).hexdigest()
    return ROCInput(
        curve,
        sha,
        content,
        tuple(removed),
        tuple(warnings),
        fingerprint,
        transformation,
    )


@dataclass(frozen=True, slots=True)
class ROCConstruction:
    model_id: str
    generator: str
    curve: ROCCurve
    input_fingerprint: str
    theoretical_auc: float


class ROCCurveGenerator:
    identifier = "roc_curve"

    def __init__(
        self,
        *,
        model_id: str,
        bootstrap_samples: int,
        confidence: float,
        tie_tolerance: float,
    ) -> None:
        if (
            not model_id
            or bootstrap_samples < 0
            or not 0 < confidence < 1
            or not np.isfinite(tie_tolerance)
            or tie_tolerance < 0
        ):
            raise ValueError("Invalid ROC model identity or diagnostic settings")
        self.model_id = model_id
        self.bootstrap_samples = bootstrap_samples
        self.confidence = confidence
        self.tie_tolerance = tie_tolerance

    def construct(self, source: ROCInput) -> ROCConstruction:
        return ROCConstruction(
            self.model_id,
            self.identifier,
            source.curve,
            source.fingerprint,
            source.curve.auc,
        )

    def predict(
        self,
        endpoints: tuple[Endpoint, ...],
        percentiles: ArrayLike,
        construction: ROCConstruction,
    ) -> NDArray[np.float64]:
        if (
            construction.model_id != self.model_id
            or construction.generator != self.identifier
        ):
            raise ValueError("ROC construction identity does not match this generator")
        u = _scores(percentiles, len(endpoints))
        if np.any((u < 0) | (u > 1)):
            raise ValueError("ROC percentiles must be within [0,1]")
        scores = u.copy()  # Uniform scores for occult/incomplete/resolved statuses.
        for case in (False, True):
            indices = [
                i
                for i, e in enumerate(endpoints)
                if e.status in AUC_ELIGIBLE and (e.status == "incident") == case
            ]
            scores[indices] = construction.curve.quantile(u[indices], case=case)
        return scores

    def validate(
        self,
        endpoints: tuple[Endpoint, ...],
        percentiles: ArrayLike,
        construction: ROCConstruction,
    ) -> ValidationResult:
        scores = self.predict(endpoints, percentiles, construction)
        return validate_scores(
            self.model_id,
            self.identifier,
            endpoints,
            scores,
            coefficient=None,
            target=None,
            tie_tolerance=self.tie_tolerance,
            bootstrap_samples=self.bootstrap_samples,
            confidence=self.confidence,
        )


def calibration_record(
    construction: ROCConstruction,
    endpoints: tuple[Endpoint, ...],
    scores: NDArray[np.float64],
) -> dict[str, Any]:
    metric = _BinaryAUCMetric(endpoints)
    return {
        "model_id": construction.model_id,
        "generator": "roc_curve",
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


def diagnostics(
    construction: ROCConstruction,
    endpoints: tuple[Endpoint, ...],
    scores: NDArray[np.float64],
    tie_tolerance: float,
) -> dict[str, Any]:
    """Saved independent diagnostics; undefined rates remain null with support."""
    curve = construction.curve
    cases = np.asarray([e.status == "incident" for e in endpoints], dtype=bool)
    controls = np.asarray(
        [e.status in {"event_free", "competing_death"} for e in endpoints], dtype=bool
    )
    n_cases, n_controls = int(cases.sum()), int(controls.sum())
    points = [("vertex", j, threshold) for j, threshold in enumerate(curve.boundaries)]
    points += [
        ("midpoint", j, (low + high) / 2)
        for j, (low, high, _, _) in enumerate(curve.intervals())
    ]
    operating = []
    for kind, index, threshold in points:
        fpr, tpr = curve.rates(threshold)
        operating.append(
            {
                "model_id": construction.model_id,
                "point_kind": kind,
                "point_index": index,
                "threshold": threshold,
                "target_fpr": float(fpr),
                "target_tpr": float(tpr),
                "achieved_fpr": float(np.mean(scores[controls] > threshold))
                if n_controls
                else None,
                "achieved_tpr": float(np.mean(scores[cases] > threshold))
                if n_cases
                else None,
                "n_cases": n_cases,
                "n_controls": n_controls,
                "reason": None if n_cases and n_controls else "undefined_missing_class",
            }
        )
    empirical = empirical_roc_points(construction.model_id, scores, cases, controls)
    try:
        cindex, cindex_reason = harrell_c_index(endpoints, scores, tie_tolerance), None
    except ValueError:
        cindex, cindex_reason = None, "undefined_no_comparable_pairs"
    return {
        "operating_points": operating,
        "empirical": empirical,
        "secondary_cindex": cindex,
        "secondary_cindex_reason": cindex_reason,
        "secondary_cindex_role": "not_targeted",
        "sample_counts": dict(_counts(endpoints)),
    }


def construction_from_dict(raw: dict[str, Any]) -> ROCConstruction:
    return ROCConstruction(
        raw["model_id"],
        raw["generator"],
        ROCCurve(tuple(tuple(p) for p in raw["curve"]["vertices"])),
        raw["input_fingerprint"],
        raw["theoretical_auc"],
    )


def input_metadata(source: ROCInput, spec: ROCDefinition) -> dict[str, Any]:
    return {
        "source_sha256": source.source_sha256,
        "fingerprint": source.fingerprint,
        "removed_identical_consecutive_rows": source.removed_rows,
        "warnings": source.warnings,
        "normalized_coordinates": source.curve.vertices,
        "boundaries": source.curve.boundaries,
        "intervals": source.curve.intervals(),
        "theoretical_auc": source.curve.auc,
        "definition": spec.model_dump(mode="json"),
        "higher_scores_mean": "higher_risk",
        "within_class_assumption": "Scores independent of exact event time and covariates within case/control class",
        "construction": asdict(source.curve),
        "transformation": asdict(source.transformation)
        if source.transformation
        else None,
    }
