"""Numerical allocation diagnostics saved before presentation."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

import numpy as np

from riskonomix.allocation import AllocationResult
from riskonomix.config import Settings
from riskonomix.prediction import (
    Endpoint,
    _HarrellMetric,
    binary_auc,
    harrell_c_index,
    validate_scores,
)
from riskonomix.randomness import rng_for


def metrics(endpoints, scores, tolerance) -> dict[str, float | None]:
    values = {}
    for name, function in (
        ("auc", lambda: binary_auc(endpoints, scores)),
        ("cindex", lambda: harrell_c_index(endpoints, scores, tolerance)),
    ):
        try:
            values[name] = function()
        except ValueError:
            values[name] = None
    return values


def diagnostic_rows(
    settings: Settings,
    model_id: str,
    role: str,
    replication: int,
    endpoints: tuple[Endpoint, ...],
    original: np.ndarray,
    result: AllocationResult,
    ages: np.ndarray,
    densities: np.ndarray,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    config = settings.prediction.age_density_allocation
    effects = settings.models[model_id].covariate_effects
    definition = settings.model_definition(model_id)
    generator = definition.generator
    target = getattr(definition, "target", None)
    tolerance = settings.prediction.cindex_score_tie_tolerance
    identity = {"model_id": model_id, "role": role, "replication": replication}
    original_metrics = metrics(endpoints, original, tolerance)
    final_metrics = metrics(endpoints, result.scores, tolerance)
    counts = Counter(e.status for e in endpoints)
    check = None
    if role == "validation":
        check = validate_scores(
            model_id,
            generator,
            endpoints,
            result.scores,
            coefficient=result.coefficient,
            target=target,
            tie_tolerance=tolerance,
            bootstrap_samples=settings.prediction.bootstrap_samples,
            confidence=settings.prediction.confidence_level,
            rng=rng_for(
                settings.execution.seed, "allocation_validation", model_id, replication
            ),
        )
    row = {
        **identity,
        "generator": generator,
        "target": target,
        "configuration_json": json.dumps(
            effects.model_dump(
                mode="json",
                exclude={
                    "source_sha256": True,
                    "case": {"intercept"},
                    "control": {"intercept"},
                },
            )
            if effects
            else config.model_dump(mode="json"),
            sort_keys=True,
        ),
        "execution_seed": str(settings.execution.seed),
        "noise_identity": settings.models[model_id].noise_identity,
        "n_total": len(endpoints),
        "n_eligible": result.n_eligible,
        "n_excluded": len(endpoints) - result.n_eligible,
        "n_cases": counts["incident"],
        "n_controls": counts["event_free"] + counts["competing_death"],
        "n_incomplete": counts["incomplete"],
        "n_occult": counts["occult"],
        "n_resolved": counts["resolved"],
        "n_comparable": result.n_comparable,
        "coefficient": result.coefficient,
        "tuned": generator == "gaussian_cindex" and role != "validation",
        "target_matched": result.success if generator == "gaussian_cindex" else None,
        "reason": result.reason,
        "evaluations": len(result.trace),
        "residual": result.achieved - target
        if result.achieved is not None and target is not None
        else None,
        **{f"original_{k}": v for k, v in original_metrics.items()},
        **{f"final_{k}": v for k, v in final_metrics.items()},
        "confidence_interval": check.confidence_interval if check else None,
        "confidence": settings.prediction.confidence_level,
        "bootstrap_samples": check.bootstrap_samples if check else 0,
        "bootstrap_successes": check.bootstrap_successes if check else 0,
        "constant_scoring_age": len(np.unique(ages)) <= 1,
    }
    trace = [
        {**identity, "evaluation": j, "coefficient": b, "achieved": c, "target": target}
        for j, (b, c) in enumerate(result.trace)
    ]
    subgroups = []
    groups = [("all", None, None, np.ones(len(endpoints), dtype=bool))]
    groups += [("age", float(age), None, ages == age) for age in np.unique(ages)]
    groups += [
        ("density", None, density, densities == density)
        for density in ("A", "B", "C", "D")
    ]
    groups += [
        ("age_density", float(age), density, (ages == age) & (densities == density))
        for age in np.unique(ages)
        for density in ("A", "B", "C", "D")
    ]
    status = np.asarray([e.status for e in endpoints])
    outcomes = [("all", np.ones(len(endpoints), dtype=bool))]
    if generator != "gaussian_cindex":
        outcomes += [
            ("case", status == "incident"),
            ("control", np.isin(status, ["event_free", "competing_death"])),
            ("excluded", np.isin(status, ["occult", "resolved", "incomplete"])),
        ]
    for group, age, density, mask in groups:
        for outcome, outcome_mask in outcomes:
            indices = np.flatnonzero(mask & outcome_mask)
            records = tuple(endpoints[i] for i in indices)
            support = Counter(e.status for e in records)
            n_cases = support["incident"]
            n_controls = support["event_free"] + support["competing_death"]
            metric = _HarrellMetric(records, tolerance)
            supported = (
                metric.n_comparable > 0
                and metric.comparable_events >= config.minimum_subgroup_events
                if generator == "gaussian_cindex"
                else n_cases >= config.minimum_subgroup_cases
                and n_controls >= config.minimum_subgroup_controls
            )
            for kind, values in (("original", original), ("final", result.scores)):
                selected = values[indices]
                measured = None
                if supported and outcome == "all":
                    measured = validate_scores(
                        model_id,
                        generator,
                        records,
                        selected,
                        coefficient=None,
                        target=target,
                        tie_tolerance=tolerance,
                        bootstrap_samples=settings.prediction.bootstrap_samples
                        if role == "validation"
                        else 0,
                        confidence=settings.prediction.confidence_level,
                        rng=rng_for(
                            settings.execution.seed,
                            "allocation_subgroups",
                            model_id,
                            role,
                            replication,
                            group,
                            age,
                            density,
                        ),
                    )
                subgroups.append(
                    {
                        **identity,
                        "group": group,
                        "age": age,
                        "density": density,
                        "outcome_group": outcome,
                        "score_kind": kind,
                        "n": len(indices),
                        "n_cases": n_cases,
                        "n_controls": n_controls,
                        "n_comparable": metric.n_comparable
                        if generator == "gaussian_cindex"
                        else n_cases * n_controls,
                        "mean": float(selected.mean()) if len(selected) else None,
                        "sd": float(selected.std()) if len(selected) else None,
                        "minimum": float(selected.min()) if len(selected) else None,
                        "maximum": float(selected.max()) if len(selected) else None,
                        "quantiles": np.quantile(
                            selected, [0.05, 0.25, 0.5, 0.75, 0.95]
                        ).tolist()
                        if len(selected)
                        else None,
                        "metric": "harrell_cindex"
                        if generator == "gaussian_cindex"
                        else "binary_auc",
                        "achieved": measured.achieved if measured else None,
                        "confidence_interval": measured.confidence_interval
                        if measured
                        else None,
                        "confidence": settings.prediction.confidence_level,
                        "bootstrap_samples": measured.bootstrap_samples
                        if measured
                        else 0,
                        "bootstrap_successes": measured.bootstrap_successes
                        if measured
                        else 0,
                        "reason": measured.reason
                        if measured
                        else "insufficient_subgroup_support"
                        if outcome == "all"
                        else "score_summary_only",
                    }
                )
    return row, trace, subgroups
